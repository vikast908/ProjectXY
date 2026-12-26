"""ProjectXY core service — entry point.

Owns the asyncio event loop, the state machine, the WebSocket server that talks
to the Electron overlay, the agent turn orchestration, the streamed-TTS queue,
and the safety round-trips (confirm / preview) the tool layer awaits.

Run:  python -m core.main
"""
from __future__ import annotations

import asyncio
import json
import os
import re

import websockets

from core import config, preferences, trace
from core.gateway import Gateway
from core.audio import mic, stt, tts
from core.memory.store import Store
from core.state import State, StateMachine

PREVIEW_SECONDS = 3
MAX_HISTORY = 60
_SENTENCE_END = re.compile(r"[^.!?\n]*[.!?\n]")
_HAS_LETTERS = re.compile(r"[A-Za-z]")
# Spoken yes/no for action confirms (§9) — conservative; anything ambiguous is ignored
# (the visual buttons remain) and "no"-words win over "yes"-words.
_CONFIRM_NO = {"no", "nope", "cancel", "stop", "dont", "don't", "deny", "abort", "negative", "nahi"}
_CONFIRM_YES = {"yes", "yeah", "yep", "yup", "sure", "confirm", "approve", "proceed", "ok", "okay", "haan"}
_CONFIRM_NO_PHRASES = ("hold on", "wait", "go back", "not now")
_CONFIRM_YES_PHRASES = ("go ahead", "do it", "go for it")
# Voice pause intent (FR-5: pause "via voice") — handled locally, before the brain.
# Conservative exact-phrase match: a mishear must not pause the assistant.
_PAUSE_PHRASES = {"pause listening", "stop listening", "pause the mic", "mute the mic",
                  "stop the mic", "go to sleep", "pause yourself"}
# Said mid-turn, these abort the RUNNING turn (config.VOICE_STOP). Single words matched as
# whole tokens (so "please stop" works but "nonstop" doesn't); phrases matched as substrings.
_STOP_WORDS = {"stop", "cancel", "abort", "quit", "halt"}
_STOP_PHRASES = {"stop it", "cancel that", "never mind", "nevermind", "drop it",
                 "forget it", "that's enough", "thats enough"}


class App:
    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.clients: set = set()
        self.gateway = Gateway()
        self.ready = False
        self.mic_lost = False
        self.decision = None
        self.partial_answer = ""
        self.turn_id = None
        self.action_seq = 0
        self.sm = StateMachine(on_change=self._on_state_change)

        self.memory = Store()
        self._load_stt_terms()            # bias STT toward learned mishear corrections (item 15)
        self.brain = None                 # lazy — created in run() if key present (local loop)
        self.hermes = None                # Hermes ACP brain (prototype); created in run()
        self.recorder = mic.Recorder()

        # conversation session (ChatGPT-style). None => a fresh session is created
        # lazily on the next spoken/typed turn; "Clear"/New chat resets it to None.
        self.session_id: int | None = None
        _ui = self._load_ui()
        self.orb_design = _ui.get("orb", "plasma")                      # persisted overlay orb style
        self.orb_color = _ui.get("orb_color", "auto")                   # "auto" (state-reactive) or a hue 0-360
        self.memory_on = bool(_ui.get("memory", config.MEMORY_ENABLED))  # recall + auto-learn toggle
        self.hermes_mode = bool(_ui.get("hermes", config.HERMES_MODE))   # route turns to Hermes (ACP) vs local Brain
        # Preserve explicitly selected policies. New profiles ask first.
        self.permission_mode = _ui.get("permissions", config.PERMISSION_MODE)
        if _ui.get("tts_voice"): config.TTS_VOICE = _ui["tts_voice"]      # persisted voice / speed / effect
        if tts.current_engine() == "openrouter" and tts.is_kokoro_voice(config.TTS_VOICE):
            config.TTS_VOICE = "default"     # clear legacy Kokoro voice when running OpenRouter TTS
        if _ui.get("tts_effect"): config.TTS_EFFECT = _ui["tts_effect"]
        if _ui.get("ocr_device"): config.OCR_DEVICE = _ui["ocr_device"]   # persisted OCR compute device
        if _ui.get("stt_backend"): config.STT_BACKEND = _ui["stt_backend"] # persisted STT backend
        if _ui.get("stt_device"): config.STT_DEVICE = _ui["stt_device"]   # persisted STT compute device
        if _ui.get("barge_in") is not None: config.BARGE_IN = bool(_ui["barge_in"])  # talk-over toggle
        try:
            if _ui.get("tts_speed"): config.TTS_SPEED = float(_ui["tts_speed"])
        except (TypeError, ValueError):
            pass

        # agent context
        self.history: list[dict] = []     # OpenAI-format messages (system added separately)
        self.active_skills: list = []     # skill how-tos matched for the current turn
        self.active_memory_block = ""     # recalled facts/lessons injected this turn (§12)
        self._turn_outcomes: list = []    # per-turn tool outcomes → the learning loop
        self._turn_tools: list = []       # per-turn tool sequence → skill proposal
        self.last_elements: dict = {}
        self.last_ocr_boxes: list = []    # OCR text boxes (screen coords) for click-by-text
        self._browser_active_turn = False  # once a browser tool runs, lock the turn to browser context
        self._last_turn_used_browser = False  # previous turn drove the browser (continuation lock, item 12)
        self._barge_pending = False        # a barge-in just fired → let its utterance through the turn guard
        # Attention (open mic): only answer speech ADDRESSED to us — wake phrase or an active
        # conversation window — so videos/calls/other people in the room aren't answered.
        self.attention_mode = _ui.get("attention", config.ATTENTION_MODE)   # smart | always
        self._attention_until = 0.0        # monotonic deadline of the conversation window
        self._wake_re = re.compile(
            r"^\W*(?:" + "|".join(sorted((re.escape(p) for p in config.WAKE_PHRASES),
                                         key=len, reverse=True)) + r")\b[\s,.!:;-]*", re.I)
        self._awaiting_voice_confirm = False  # a confirm prompt is open → route the next utterance to it
        self._audio_epoch = 0
        self._pending_audio = None         # semantic endpointing: held audio that trailed off mid-thought
        self._pending_text = ""            # its transcript (finalized if no continuation arrives)
        self._pending_timer = None         # loop timer that finalizes a held utterance
        self.enable_actions = _ui.get("actions", False) is True
        self.cloud_consent = _ui.get("cloud_consent")
        config.TTS_BACKEND = _ui.get("tts_backend", config.TTS_BACKEND)
        self.shadow_mode = _ui.get("shadow", True) is not False
        self.saved_preferences = preferences.snapshot(self)
        # deepseek-v4-flash has no image input (confirmed via the P0.1 smoke test),
        # so screenshots are NOT sent to the model — perception uses the UIA tree +
        # OCR text (design §5). Set PROJECTXY_VISION=1 only with a vision-capable model.
        self.vision_enabled = os.environ.get("PROJECTXY_VISION", "0") == "1"

        # runtime
        self.kill_event: asyncio.Event | None = None
        self._pending_confirms: dict[str, asyncio.Future] = {}
        self._confirm_seq = 0
        self._cancel_action: asyncio.Event | None = None
        self._sentence_buf = ""
        self._speaking = False
        self._ptt_active = False
        self._turn_task: asyncio.Task | None = None
        # continuous ("open mic") listening
        self.open_mic = False
        self.listener = None
        self._bg_tasks: set = set()        # strong refs to fire-and-forget tasks (avoid GC drop)

    # --- server ---------------------------------------------------------
    async def run(self):
        self.loop = asyncio.get_running_loop()
        self.kill_event = asyncio.Event()

        if config.missing_key():
            print("WARNING: OPENROUTER_API_KEY not set - the brain is disabled. "
                  "Overlay/state still work; set the key in .env to enable answers.")
        else:
            try:
                from core.brain.loop import Brain
                self.brain = Brain(self)
            except Exception as e:
                print(f"WARNING: brain init failed ({e}). Set up deps / key.")

        try:                                  # Hermes ACP brain (prototype) — independent of the local key
            from core.brain.hermes_acp import HermesBrain
            self.hermes = HermesBrain(self)
            if self.hermes_mode:
                self._spawn(self._warm_hermes_and_report())   # warm the ACP session at boot + pill
        except Exception as e:
            print(f"WARNING: Hermes brain init failed ({e}).")

        self._spawn(self._speaking_monitor())
        self._spawn(self._warm_all())        # parallel warmups — avoid a slow first turn
        if config.MEM_DREAM_MINUTES > 0:
            self._spawn(self._dream_loop())   # periodic memory consolidation (§12)
        self.sm.to(State.LISTENING)

        # Bind the WS server FIRST — the capability probes (below, in _warm_all) import
        # heavy modules (Kokoro/torch, Whisper) and must NOT gate the port bind.
        try:
            if config.WS_HOST not in ("127.0.0.1", "localhost"):
                raise ValueError("ProjectXY currently requires a loopback address")
            async with websockets.serve(self._serve_client, "127.0.0.1", config.WS_PORT,
                                        origins=[None], max_size=131072) as server:
                self.gateway.publish(server)
                print(f"[core] listening on ws://{config.WS_HOST}:{config.WS_PORT}")
                await asyncio.Future()  # run forever
        except OSError as e:
            # Single-instance guard: a second core (double-clicked launcher, autostart race)
            # must exit loudly, not crash half-started while fighting for the mic/hotkeys.
            print(f"[core] ws://{config.WS_HOST}:{config.WS_PORT} is already in use — another "
                  f"ProjectXY core is likely running. Exiting this duplicate. ({e})")
            config.dlog(f"[core] port bind failed (duplicate instance?): {e}")
            return

    async def _serve_client(self, ws, *_):
        try:
            if not await self.gateway.authenticate(ws):
                return
        except websockets.ConnectionClosed:
            return
        self.clients.add(ws)
        config.dlog(f"[ws] client connected (total={len(self.clients)})")
        await self._send(ws, {"type": "state", "state": self.sm.state.value})
        await self._send(ws, await asyncio.to_thread(self._caps_msg))
        await self._send(ws, await asyncio.to_thread(self._config_msg))
        await self._send(ws, self._history_msg())
        await self._send(ws, {"type": "recording", "on": self.open_mic and not self.mic_lost})
        await self._send(ws, {"type": "speaking", "on": self._speaking})
        if self.ready:
            await self._send(ws, {"type": "ready"})
        if self.decision:
            await self._send(ws, self.decision)
        await self._send(ws, self._sessions_msg())
        await self._send(ws, {"type": "orb", "value": self.orb_design})
        await self._send(ws, {"type": "orb_color", "value": self.orb_color})
        await self._send(ws, {"type": "memory_state", "on": self.memory_on})
        try:
            async for raw in ws:
                try:
                    await self.gateway.dispatch(self, ws, json.loads(raw))
                except Exception as e:
                    print(f"[core] bad message: {type(e).__name__}")
        except websockets.ConnectionClosed:
            pass
        finally:
            self.clients.discard(ws)
            if not self.clients:
                self._deny_pending()
            config.dlog(f"[ws] client disconnected (total={len(self.clients)})")

    # --- messaging out --------------------------------------------------
    async def _send(self, ws, obj):
        try:
            await ws.send(json.dumps(obj))
        except Exception:
            self.clients.discard(ws)

    async def emit(self, obj):
        if not self.clients:
            return
        msg = json.dumps(obj)
        targets = list(self.clients)
        results = await asyncio.gather(*[c.send(msg) for c in targets],
                                       return_exceptions=True)
        for c, r in zip(targets, results):   # drop clients whose send failed
            if isinstance(r, Exception):
                self.clients.discard(c)

    def _spawn(self, coro):
        """Fire-and-forget a coroutine while holding a strong ref — otherwise the
        event loop can GC the task mid-flight and silently drop the work."""
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    def next_action_id(self) -> str | None:
        if not self.turn_id:
            return None
        self.action_seq += 1
        return f"{self.turn_id}-{self.action_seq}"

    async def emit_action(self, tool, status, desc, action_id=None):
        if action_id is None and tool != "-" and self.turn_id:
            action_id = f"{self.turn_id}-{self.action_seq}"
        await self.emit({"type": "action", "tool": tool, "status": status, "desc": desc,
                         "turnId": self.turn_id, "actionId": action_id})

    def _load_stt_terms(self) -> None:
        try:
            terms = self.memory.kv_get("stt_terms")
            if terms:
                from core.audio import stt
                stt.append_terms(terms)
        except Exception:
            pass

    def _load_ui(self) -> dict:
        try:
            return json.loads((config.DATA_DIR / "ui_prefs.json").read_text())
        except Exception:
            return {}

    def _save_ui(self):
        preferences.save(self)

    def _active_brain(self):
        """Which brain handles a turn: Hermes (ACP) when hermes_mode is on, else local."""
        if self.hermes_mode and self.hermes is not None:
            return self.hermes
        return self.brain

    def _caps_msg(self) -> dict:
        caps = {"type": "capabilities",
                "mic": mic.available(), "stt": stt.available(),
                "tts": tts.available(), "brain": self.brain is not None,
                "vision_helper": bool(config.VISION_MODEL),
                "actions": self.enable_actions, "shadow": self.shadow_mode}
        if self.hermes_mode:                       # live ACP session status (pill in the panel)
            caps["hermes"] = bool(self.hermes is not None and self.hermes.available())
        return caps

    async def _warm_hermes_and_report(self):
        """Warm the Hermes ACP session off-loop, then refresh the capability pills."""
        try:
            await asyncio.to_thread(self.hermes.start)
        finally:
            await self.emit(self._caps_msg())

    async def _rebuild_ocr_bg(self):
        """Rebuild the OCR engine for a new device off the event loop, then refresh config so
        the panel shows the effective device. Harmless if OCR isn't installed."""
        from core.perception import ocr
        try:
            await asyncio.to_thread(ocr._get_engine)
        except Exception as e:
            config.dlog(f"[ocr] engine rebuild failed: {e}")
        await self.emit_config()

    async def _reload_stt_bg(self):
        """Reload the STT model for a new device off the event loop (a GPU model's first use can
        download several GB), then refresh config so the panel shows the effective device."""
        if not stt.is_cloud():
            try:
                await asyncio.to_thread(stt._get_model)
            except Exception as e:
                config.dlog(f"[stt] model reload failed: {e}")
        await self.emit_config()

    def _config_msg(self) -> dict:
        from core.audio import effects
        from core.perception import ocr
        tts_eng = tts.current_engine()
        return {"type": "config", "model": config.MODEL,
                "effort": config.REASONING_EFFORT, "vision_model": config.VISION_MODEL,
                "shadow": self.shadow_mode, "actions": self.enable_actions,
                "hermes": self.hermes_mode,
                "tts_preference": config.TTS_BACKEND, "tts_backend": tts_eng, "tts_model": config.TTS_MODEL,
                "voice": config.TTS_VOICE, "speed": config.TTS_SPEED, "effect": config.TTS_EFFECT,
                "voices": config.voice_catalog(tts_eng), "effects": effects.CATALOG,
                "ocr_device": config.OCR_DEVICE,          # user preference (auto/gpu/cpu)
                "ocr_gpu": ocr.gpu_available(),           # is a GPU onnxruntime provider present?
                "ocr_effective": ocr.resolve_device(config.OCR_DEVICE),   # what OCR actually runs on
                "stt_backend": config.STT_BACKEND, "stt_model": config.STT_MODEL,
                "stt_device": config.STT_DEVICE,          # speech-recognition device preference
                "stt_gpu": stt.gpu_available(),           # is a CUDA device present for STT?
                "stt_effective": stt.current_device(),    # what STT is actually using
                "barge_in": config.BARGE_IN,              # talk-over-the-assistant enabled?
                "attention": self.attention_mode,         # smart (say "Jarvis") | always (answer everything)
                "permissions": self.permission_mode}      # allow (no confirm prompts) | ask (design §9)

    def _preview_voice(self) -> None:
        """Speak a short line in the newly-chosen voice/speed/effect (skip mid-turn)."""
        if self._turn_busy():
            return
        try:
            tts.stop()
            tts.speak("This is how I sound now.")
        except Exception:
            pass

    def _history_msg(self) -> dict:
        return {"type": "history", "sessionId": self.session_id, "partial": self.partial_answer,
                "turns": self.memory.recent_turns(self.session_id, 40)}

    def _sessions_msg(self) -> dict:
        return {"type": "sessions", "list": self.memory.list_sessions(),
                "active": self.session_id}

    def _memory_msg(self) -> dict:
        from core.brain import skills
        return {"type": "memory", "on": self.memory_on,
                "profile": self.memory.kv_get("profile"),
                "facts": self.memory.get_facts(200),
                "lessons": self.memory.get_lessons(200),
                "skills": [{"name": s["name"], "triggers": ", ".join(s["triggers"])} for s in skills.load()],
                "counts": self.memory.mem_counts()}

    async def _learn_bg(self, user_text, answer, outcomes, tools, session_id, prior=None):
        """Background learning loop (M2/M3): extract facts + lessons (from EVERY non-trivial
        turn, including failed/canceled/empty ones), and propose/refine a reusable skill.
        Snapshots are passed in so an overlapping next turn can't clobber the state.
        Never blocks the turn."""
        from core.memory import mind
        try:
            await asyncio.to_thread(mind.reflect, self.memory, session_id,
                                    user_text, answer, outcomes, prior)
            # Propose a skill after a multi-step task whose LAST action succeeded (a task
            # that struggled then recovered is worth memorizing; propose_skill's own LLM
            # gate + critic decide save/no-save — item 14).
            if len(tools) >= 2 and outcomes and outcomes[-1].get("ok"):
                await asyncio.to_thread(mind.propose_skill, self.memory,
                                        user_text, tools, answer, outcomes)
        except Exception as e:
            trace.error("learn_bg", e)

    def _prior_exchange(self):
        """The previous turn's (user, answer) from history — for correction detection.
        Called at turn start, before the current user message is appended to history."""
        u = a = None
        for m in reversed(self.history):
            c = m.get("content")
            if not isinstance(c, str):
                continue
            if m.get("role") == "assistant" and a is None and c.strip():
                a = c
            elif m.get("role") == "user" and u is None:
                u = c
                break
        return {"user": u, "answer": a or ""} if u else None

    async def _summarize_bg(self, session_id: int):
        from core.memory import mind
        try:
            await asyncio.to_thread(mind.summarize_session, self.memory, session_id)
        except Exception as e:
            trace.error("summarize_bg", e)

    async def _dream_loop(self):
        """Periodic 'sleep-time' consolidation: summarize idle/unsummarized sessions and
        re-synthesize the user profile. Off the loop; skipped while a turn is active or
        memory is off. This is what keeps live sessions summarized (item 3's idle half)."""
        from core.memory import mind
        while True:
            await asyncio.sleep(config.MEM_DREAM_MINUTES * 60)
            if not self.memory_on or self._turn_busy() or self._speaking:
                continue
            try:
                await asyncio.to_thread(mind.dream, self.memory)
                trace.event("memory_dream")
            except Exception as e:
                trace.error("dream_loop", e)

    async def emit_sessions(self):
        await self.emit(self._sessions_msg())

    async def emit_config(self):
        await self.emit(self._config_msg())

    def _on_state_change(self, state: State):
        config.dlog(f"[state] -> {state.value}")
        if self.loop and self.loop.is_running():
            self._spawn(self.emit({"type": "state", "state": state.value}))

    # --- messaging in ---------------------------------------------------
    def _deny_pending(self):
        for cid in list(self._pending_confirms):
            self._resolve_confirm(cid, False)
        if self._cancel_action:
            self._cancel_action.set()
            self._preview_visible.set()

    async def _handle_msg(self, m: dict, ws=None):
        t = m.get("type")
        preferences.validate(m)
        async def reply(message):
            if ws is None:
                await self.emit(message)
            else:
                await self._send(ws, message)
        if t in {"set_actions", "set_barge", "set_memory", "set_shadow", "set_hermes"} and type(m.get("on")) is not bool:
            raise ValueError("Expected an on/off value")
        if t in {"set_hermes", "resume_session", "clear_history", "set_stt_device", "set_shadow", "set_permissions",
                 "set_tts_backend", "set_model", "set_vision_model"} and self._turn_busy():
            raise ValueError("Stop the current task first.")
        if t in {"delete_session", "resume_session", "get_session"} and (
                type(m.get("id")) is not int or not self.memory.has_session(m["id"])):
            raise ValueError("This conversation is no longer available.")
        if t == "delete_session" and self._turn_busy() and int(m["id"]) == self.session_id:
            raise ValueError("Stop the current task before deleting this chat.")
        config.dlog(f"[ws] recv {t}")
        if t == "ptt":
            await self.on_ptt(bool(m.get("down")))
        elif t == "listen_toggle":
            await self.on_listen_toggle()
        elif t == "text":                      # typed input (useful w/o mic)
            if not isinstance(m.get("text"), str) or not m["text"].strip():
                raise ValueError("Enter a message.")
            if m.get("sessionId", self.session_id) != self.session_id:
                raise ValueError("The live chat changed. Review it before sending.")
            if self._active_brain() is None:
                raise ValueError("Brain offline. Check model settings.")
            await self.on_text(m["text"])
        elif t == "pause":
            await self.on_pause()
        elif t == "resume":
            await self.on_resume()
        elif t == "kill":
            await self.on_kill()
        elif t == "shutdown":
            await self._shutdown()
        elif t == "confirm_response":
            self._resolve_confirm(m.get("id"), m.get("allow") is True)
        elif t == "cancel_action":
            if self._cancel_action and self.decision and m.get("id") == self.decision["id"]:
                self._cancel_action.set()
                self._preview_visible.set()
        elif t == "preview_visible":
            if self.decision and m.get("id") == self.decision["id"] and self._cancel_action:
                self._preview_visible.set()
        elif t == "set_shadow":
            self.shadow_mode = m["on"]
            self._save_ui()
            if self.hermes:
                self.hermes.stop()
            await self.emit_config()
        elif t == "set_actions":
            self.enable_actions = m["on"]
            self._save_ui()
            if not self.enable_actions:
                self._deny_pending()
                if self.hermes:
                    self.hermes.stop()
            await self.emit_config()
        elif t == "set_hermes":                 # toggle Hermes (ACP) brain vs local loop
            self.hermes_mode = bool(m.get("on"))
            self._save_ui()
            if self.hermes_mode and self.hermes is not None:
                self._spawn(self._warm_hermes_and_report())         # warm on enable + refresh pill
            await self.emit_config()
            await self.emit(self._caps_msg())
        elif t == "set_model":
            if m.get("value"):
                config.MODEL = m["value"]
            await self.emit_config()
        elif t == "set_vision_model":
            config.VISION_MODEL = m.get("value", "")
            await self.emit_config()
        elif t == "set_effort":
            if m.get("value"):
                config.REASONING_EFFORT = m["value"]
            await self.emit_config()
        elif t == "set_voice":
            if m.get("value"):
                config.TTS_VOICE = m["value"]
            self._save_ui(); await self.emit_config(); self._preview_voice()
        elif t == "set_speed":
            try:
                config.TTS_SPEED = max(0.5, min(2.0, float(m.get("value", 1.0))))
            except (TypeError, ValueError):
                pass
            self._save_ui(); await self.emit_config(); self._preview_voice()
        elif t == "set_effect":
            config.TTS_EFFECT = m.get("value", "none") or "none"
            self._save_ui(); await self.emit_config(); self._preview_voice()
        elif t == "set_ocr_device":              # GPU / CPU / auto for screen-text OCR
            from core.perception import ocr
            ocr.set_device(m.get("value", "auto"))
            self._save_ui()
            self._spawn(self._rebuild_ocr_bg())  # rebuild the engine off-loop (RapidOCR init ~1-2s)
            await self.emit_config()
        elif t == "consent_cloud":
            if m.get("model") != config.STT_MODEL or not stt.is_cloud():
                raise ValueError("Speech route changed. Try Listen again.")
            self.cloud_consent = config.STT_MODEL
            self._save_ui()
            await self.on_listen_toggle()
        elif t == "set_tts_backend":
            if m.get("value") not in ("openrouter", "kokoro", "sapi", "auto"):
                raise ValueError("Unknown speech output.")
            config.TTS_BACKEND = m["value"]
            self._save_ui()
            self.stop_speaking()
            tts.set_backend(m["value"])
            await self.emit_config()
        elif t == "set_stt_device":              # cloud (OpenRouter) | auto | gpu | cpu
            if m.get("value") not in ("auto", "cloud", "cpu", "gpu"):
                raise ValueError("Unknown speech input.")
            if m["value"] == "cloud":
                config.STT_BACKEND = "openrouter"
            else:
                config.STT_BACKEND = "local"
                config.STT_DEVICE = m["value"]
            self._save_ui()
            if self.open_mic:
                await self._stop_listening()
            stt.set_device(m["value"])
            if stt.is_cloud():
                await self.emit_config()
            else:
                self._spawn(self._reload_stt_bg())   # reload local model off-loop
                await self.emit_config()
        elif t == "set_barge":                   # let the user talk over the assistant
            config.BARGE_IN = bool(m.get("on"))
            self._save_ui(); await self.emit_config()
        elif t == "set_attention":               # smart (wake word / window) | always
            v = (m.get("value") or "smart").lower()
            self.attention_mode = v if v in ("smart", "always") else "smart"
            if self.attention_mode == "smart":
                self._bump_attention()           # switching on shouldn't require "Jarvis" mid-chat
            self._save_ui(); await self.emit_config()
        elif t == "set_permissions":             # allow (no confirm prompts) | ask (confirm destructive)
            v = (m.get("value") or "").lower()
            self.permission_mode = v if v in ("allow", "ask") else "ask"
            self._save_ui()
            if self.hermes:
                self.hermes.stop()
            trace.event("permission_mode", mode=self.permission_mode)
            await self.emit_config()
        elif t == "get_history":
            await reply(self._history_msg())
        elif t == "get_config":
            await reply(self._config_msg())
        elif t == "clear_history":          # "New chat" — detach; next turn opens a fresh session
            if self.memory_on and self.session_id is not None:
                self._spawn(self._summarize_bg(self.session_id))   # summarize the chat being left
            if self.hermes:
                self.hermes.stop()
            self._discard_audio()
            self.history = []
            self.session_id = None
            await self.emit({"type": "history", "sessionId": None, "turns": []})
            await self.emit_sessions()
        elif t == "set_orb":
            self.orb_design = m.get("value", "plasma")
            self._save_ui()
            await self.emit({"type": "orb", "value": self.orb_design})
        elif t == "set_orb_color":              # "auto" or a hue 0-360 for the orb
            v = m.get("value", "auto")
            self.orb_color = "auto" if v in ("auto", None, "") else v
            self._save_ui()
            await self.emit({"type": "orb_color", "value": self.orb_color})
        elif t == "set_memory":                 # Memory on/off toggle (recall + auto-learn)
            self.memory_on = bool(m.get("on"))
            self._save_ui()
            await self.emit({"type": "memory_state", "on": self.memory_on})
        elif t == "get_memory":                 # Memory panel snapshot
            await reply(self._memory_msg())
        elif t == "set_profile":                # user-edited profile (design §12: editable memory)
            self.memory.kv_set("profile", str(m.get("value", ""))[:600])
            await self.emit(self._memory_msg())
        elif t == "delete_fact":
            if m.get("id") is not None:
                self.memory.delete_fact(int(m["id"]))
                await self.emit(self._memory_msg())
        elif t == "delete_lesson":
            if m.get("id") is not None:
                self.memory.delete_lesson(int(m["id"]))
                await self.emit(self._memory_msg())
        elif t == "list_sessions":
            await reply(self._sessions_msg())
        elif t == "search_sessions":        # sidebar content search (FTS5 over all turns)
            q = str(m.get("q", "")).strip()
            ids, seen, matches = [], set(), {}
            if q:
                for r in self.memory.search_turns(q, limit=40):
                    sid = r.get("session_id")
                    if sid is not None and sid not in seen:
                        seen.add(sid); ids.append(sid)
                        index = max(0, r["text"].lower().find(q.lower()) - 24)
                        matches[sid] = {"turn": r["id"], "snippet": r["text"][index:index + 100]}
            await reply({"type": "search_results", "q": q, "ids": ids, "matches": matches})
        elif t == "get_session":            # view a past session (read-only)
            sid = m.get("id")
            if sid is not None:
                await reply({"type": "session_detail", "id": int(sid),
                                 "turns": self.memory.session_turns(int(sid))})
        elif t == "resume_session":         # make a past session the live conversation
            sid = m.get("id")
            if sid is not None:
                await self._resume_session(int(sid))
        elif t == "delete_session":
            sid = m.get("id")
            if sid is not None:
                self.memory.delete_session(int(sid))
                if self.session_id == int(sid):
                    self._discard_audio()
                    if self.hermes:
                        self.hermes.stop()
                    self.session_id = None
                    self.history = []
                    await self.emit({"type": "history", "sessionId": None, "turns": []})
                await self.emit_sessions()
        else:
            raise ValueError("Unsupported command.")

    # --- attention (open mic addressing) --------------------------------
    def _bump_attention(self) -> None:
        """(Re)open the conversation window — any addressed exchange keeps it open, so
        natural follow-ups never need the wake word."""
        import time
        self._attention_until = time.monotonic() + config.ATTENTION_WINDOW_S

    def _attention_verdict(self, text: str) -> str:
        """For an open-mic utterance: 'addressed' (run it), 'wake_only' (just the wake
        word — acknowledge and open the window), or 'ignored' (the room, not us)."""
        if self.attention_mode != "smart":
            return "addressed"
        import time
        norm = re.sub(r"[^a-z ]", " ", text.lower())
        norm = re.sub(r"\s+", " ", norm).strip()
        words = norm.split()
        # word-boundary matching for multi-word phrases too, so "hey jarvis" inside an
        # unrelated sentence from a TV/video doesn't count as a substring hit
        wake = (any(re.search(r"\b" + re.escape(p) + r"\b", norm)
                    for p in config.WAKE_PHRASES if " " in p)
                or any(w in config.WAKE_PHRASES for w in words))
        if wake:
            residue = self._wake_re.sub("", text).strip()
            return "addressed" if _HAS_LETTERS.search(residue) else "wake_only"
        if time.monotonic() < self._attention_until:
            return "addressed"
        return "ignored"

    def _strip_wake(self, text: str) -> str:
        """Drop a leading wake phrase ('Jarvis, …') so the brain gets the actual request."""
        out = self._wake_re.sub("", text.strip(), count=1).strip()
        return out or text

    # --- lifecycle handlers --------------------------------------------
    async def _needs_consent(self):
        if stt.is_cloud() and self.cloud_consent != config.STT_MODEL:
            await self.emit({"type": "cloud_consent", "model": config.STT_MODEL})
            return True
        return False

    async def on_ptt(self, down: bool):
        if self.sm.state in (State.PAUSED, State.OFF):
            return
        if down:
            if await self._needs_consent():
                return
            self._bump_attention()           # pressing the hotkey IS addressing the assistant
            if self._speaking:               # barge-in: stop talking
                self.stop_speaking()
            if self._turn_task and not self._turn_task.done():
                self._turn_task.cancel()     # barge-in: abandon the in-flight turn
            if not mic.available():
                await self.emit({"type": "transcript", "role": "assistant",
                                 "text": "Microphone support isn't installed (pip install sounddevice)."})
                return
            self.recorder.start()
            self._ptt_active = True
            await self.emit({"type": "recording", "on": True})
        else:
            if not self._ptt_active:
                return
            self._ptt_active = False
            await self.emit({"type": "recording", "on": False})
            samples = self.recorder.stop()
            if samples is not None and len(samples) > 0:
                self._turn_task = asyncio.create_task(self._turn_from_audio(samples))

    async def on_text(self, text: str):
        """Typed input. Uses the same barge-in/overlap guard as the audio path so a
        second message (or typing mid-turn) can't run two turns over shared state."""
        if not text.strip():
            return
        self._discard_audio()
        self.stop_speaking()
        if self._turn_task and not self._turn_task.done():
            if self.hermes_mode and self.hermes is not None:
                self.hermes.cancel()          # barge-in: stop Hermes's IN-FLIGHT turn only
            self._turn_task.cancel()          # abandon the in-flight turn
            await asyncio.gather(self._turn_task, return_exceptions=True)
        self._turn_task = self._spawn(self._start_turn(text, source="text"))

    async def on_pause(self):
        await self.on_kill()
        await self._stop_listening()
        self.sm.to(State.PAUSED)

    async def on_resume(self):
        self.sm.to(State.LISTENING)

    async def _resume_session(self, sid: int):
        """Make a stored session the live conversation and rebuild the brain context
        from its text turns (tool calls aren't persisted — a clean chat context)."""
        if self.memory_on and self.session_id is not None and self.session_id != sid:
            self._spawn(self._summarize_bg(self.session_id))   # summarize the one being left
        if self.hermes:
            self.hermes.stop()
        self._discard_audio()
        turns = self.memory.session_turns(sid)
        self.session_id = sid
        self.history = [{"role": t["role"], "content": t["text"]} for t in turns]
        self._trim()
        config.dlog(f"[session] resumed {sid} ({len(turns)} turns)")
        await self.emit(self._history_msg())
        await self.emit_sessions()

    async def on_listen_toggle(self):
        """Toggle continuous ('open mic') listening — no holding required."""
        config.dlog(f"[listen] toggle (open_mic={self.open_mic} state={self.sm.state.value} )")
        if self.sm.state == State.OFF:
            return
        if self.open_mic:
            await self._stop_listening()
            return
        if await self._needs_consent():
            return
        if not mic.available():
            config.dlog("[listen] mic unavailable")
            await self.emit({"type": "transcript", "role": "assistant",
                             "text": "Microphone support isn't installed."})
            return
        if self.sm.state == State.PAUSED:
            self.sm.to(State.LISTENING)
        self.listener = mic.ContinuousListener(
            on_utterance=self._on_utterance,
            # Hard pause only (user asked to stop listening). While the assistant SPEAKS we no
            # longer fully gate — the listener runs echo-aware barge-in so you can talk over it.
            is_paused=lambda: self.sm.state == State.PAUSED,
            # While a confirm prompt is open, capture normally (the user's spoken yes/no must
            # get through even though a turn is technically in flight awaiting it).
            # Echo/barge mode while producing audio. With VOICE_STOP we do NOT also gate during
            # a turn's SILENT execution, so a spoken "stop" is captured (routed in _on_utterance).
            is_speaking=lambda: tts.busy() or (self._turn_busy() and not self._awaiting_voice_confirm
                                               and not config.VOICE_STOP),
            on_barge=self._on_barge,
            on_status=self._on_mic_status,
            on_level=self._on_mic_level,      # voice-reactive orb (WS "level", ~10Hz)
            on_wake=self._on_wake,            # acoustic "hey jarvis" (works during TTS playback)
        )
        if not await asyncio.to_thread(self.listener.start):   # True only if the mic actually opened
            self.listener = None
            config.dlog("[listen] mic failed to open")
            await self.emit({"type": "transcript", "role": "assistant",
                             "text": "I couldn't open the microphone."})
            await self.emit({"type": "recording", "on": False})
            return
        self.open_mic = True
        self.mic_lost = False
        self._bump_attention()               # the user just opened the mic — they're talking to us
        tts.chime("listen")
        config.dlog("[listen] open-mic started")
        await self.emit({"type": "recording", "on": True})

    def _discard_audio(self):
        self._audio_epoch += 1
        self._barge_pending = False
        self._ptt_active = False
        self._pending_audio = None
        self._pending_text = ""
        self._cancel_pending_timer()

    async def _stop_listening(self):
        self._discard_audio()
        was_on = self.open_mic
        self.open_mic = False
        if self.listener:
            self.listener.stop()
            self.listener = None
        if was_on:
            tts.chime("off")
        await self.emit({"type": "recording", "on": False})

    def _on_mic_status(self, status: str):
        """Listener-thread callback for mic device loss/recovery — surface it instead of
        going silently deaf while the orb still says 'listening'."""
        self.loop.call_soon_threadsafe(lambda: self._spawn(self._mic_status_bg(status)))

    def _on_mic_level(self, lvl: float):
        """Listener-thread callback: coarse mic level → orb (voice-reactive intensity)."""
        if self.clients and self.loop and self.loop.is_running():
            self.loop.call_soon_threadsafe(
                lambda v=lvl: self._spawn(self.emit({"type": "level", "value": v})))

    def _on_wake(self):
        """Listener-thread callback: acoustic 'hey jarvis' detected (openWakeWord tap)."""
        self.loop.call_soon_threadsafe(self._handle_wake)

    def _handle_wake(self):
        """Acoustic wake only ACTS while the assistant is producing audio — that's the case
        the transcript gate can't cover (it's echo-gated during playback). Idle wake stays
        owned by the transcript path (which already chimes + answers 'Yes?'); acting here
        too would double-acknowledge every 'Jarvis'."""
        if not (self._speaking or tts.busy()):
            return
        trace.event("wake_acoustic")
        config.dlog("[wake] acoustic 'hey jarvis' during playback — interrupting")
        self._handle_barge()          # stop speaking, bump attention, let the utterance through
        tts.chime("listen")           # audible "I'm listening" after the interruption

    async def _mic_status_bg(self, status: str):
        if not self.open_mic:
            return
        self.mic_lost = status == "lost"
        trace.event(f"mic_{status}")
        if status == "lost":
            await self.emit({"type": "transcript", "role": "system",
                             "text": "Microphone lost — was it unplugged? Trying to reconnect…"})
            await self.emit({"type": "recording", "on": False})
        elif status == "recovered":
            tts.chime("listen")
            tts.speak("Microphone is back.")
            await self.emit({"type": "transcript", "role": "system", "text": "Microphone reconnected."})
            await self.emit({"type": "recording", "on": self.open_mic})

    def _turn_busy(self) -> bool:
        return self._turn_task is not None and not self._turn_task.done()

    def _on_utterance(self, samples):
        # called from the listener thread; hop to the loop. A barge-in utterance is allowed
        # through even though a turn is (being) cancelled — _barge_pending bridges the gap.
        busy = self._turn_busy()
        config.dlog(f"[mic] utterance received (turn_busy={busy} barge={self._barge_pending} "
                    f"confirm={self._awaiting_voice_confirm})")
        if busy and self._awaiting_voice_confirm:
            # a confirm prompt is open — this utterance is (probably) the spoken yes/no
            cid = next(iter(self._pending_confirms), None)
            if cid is not None:
                self.loop.call_soon_threadsafe(
                    lambda s=samples, c=cid: self._spawn(self._confirm_from_audio(s, c)))
            return
        if busy and not self._barge_pending:
            # A turn is running and the user spoke (not a barge). With VOICE_STOP, check whether
            # they said "stop"/"cancel" and abort the turn; otherwise ignore (a mid-turn mutter
            # must not start a new turn). Without it, drop as before.
            if config.VOICE_STOP:
                self.loop.call_soon_threadsafe(
                    lambda: self._spawn(self._maybe_stop_from_audio(samples)))
            return
        self.loop.call_soon_threadsafe(self._launch_turn, samples, self._audio_epoch)

    async def _maybe_stop_from_audio(self, samples):
        """A turn is running and the user spoke while it worked (mic stays open during silent
        execution when VOICE_STOP is on). Transcribe; if it's a stop word, kill the turn — this
        is the 'say stop' the progress narrator promises. Anything else is ignored so a mid-turn
        remark never spawns an overlapping turn."""
        turn, epoch = self._turn_task, self._audio_epoch
        if not self._turn_busy():
            return
        try:
            text = await asyncio.wait_for(asyncio.to_thread(stt.transcribe, samples), timeout=15)
            if turn is not self._turn_task or epoch != self._audio_epoch:
                return
        except Exception:
            return
        norm = re.sub(r"[^a-z' ]", " ", (text or "").lower())
        norm = re.sub(r"\s+", " ", norm).strip()
        if not norm:
            return
        toks = set(norm.split())
        if (toks & _STOP_WORDS) or any(p in norm for p in _STOP_PHRASES):
            trace.event("voice_stop", text=norm[:60])
            config.dlog(f"[turn] voice stop heard ({norm!r}) — aborting the turn")
            await self.on_kill()
        else:
            config.dlog(f"[turn] mid-turn speech ignored (not a stop word): {norm!r}")

    def _launch_turn(self, samples, epoch):
        if epoch != self._audio_epoch or not self.open_mic:
            return
        if self._turn_busy() and not self._barge_pending:
            return
        self._barge_pending = False
        config.dlog("[turn] launching from audio")
        self._turn_task = asyncio.create_task(self._turn_from_audio(samples))

    def _on_barge(self):
        """Called from the listener thread the instant a barge-in is detected — hop to the loop
        and stop the assistant so the user can talk over it."""
        self.loop.call_soon_threadsafe(self._handle_barge)

    def _handle_barge(self):
        if self._awaiting_voice_confirm:
            # The user is talking over the CONFIRM QUESTION (an eager "yes!"). Stop
            # reading it, but do NOT cancel the turn — it's waiting for their answer.
            config.dlog("[turn] barge during confirm: stopping prompt, keeping the turn")
            self.stop_speaking()
            return
        config.dlog("[turn] barge-in: interrupting the reply")
        trace.event("barge_in")
        self._bump_attention()                # interrupting us IS addressing us — the barge
        self._barge_pending = True            # utterance must never be attention-dropped
        self._pending_audio = None            # discard any held (trailed-off) audio
        self._cancel_pending_timer()
        self.stop_speaking()
        if self.hermes_mode and self.hermes is not None:
            self.hermes.cancel()
        if self._turn_task and not self._turn_task.done():
            self._turn_task.cancel()

    async def _shutdown(self):
        """Turn the agent fully off (requested from the overlay's 'Turn off')."""
        config.dlog("[core] shutdown requested")
        await self.on_kill()
        trace.event("shutdown")
        # Tell the supervisor this stop is INTENTIONAL — otherwise it would resurrect
        # the core it's watching. Any intentional launch (run.ps1 / restart script)
        # removes the marker, which re-arms supervision.
        try:
            (config.DATA_DIR / ".maintenance").write_text("off")
        except Exception:
            pass
        try:
            await self._stop_listening()
        except Exception:
            pass
        self.stop_speaking()
        # Summarize the live session before exiting — otherwise sessions that end by
        # "Turn off" (the common case) never get a summary. Short sync bound so quit stays fast.
        if self.memory_on and self.session_id is not None:
            try:
                from core.memory import mind
                await asyncio.wait_for(
                    asyncio.to_thread(mind.summarize_session, self.memory, self.session_id),
                    timeout=8)
            except Exception:
                pass
        try:
            from core.actions import browser
            await browser.shutdown()
        except Exception:
            pass
        try:
            from core.audio import ducking
            ducking.restore()      # never leave other apps' volume lowered after we exit
        except Exception:
            pass
        try:
            from core import telemetry   # flush buffered Langfuse traces before we exit
            await asyncio.wait_for(asyncio.to_thread(telemetry.shutdown), timeout=5)
        except Exception:
            pass
        try:
            await self.emit({"type": "state", "state": "off"})
        except Exception:
            pass
        os._exit(0)          # daemon threads (tts/mic) die with the process — clean full stop

    async def on_kill(self):
        was_active = self._speaking or self._turn_busy() or self._pending_audio is not None
        self._discard_audio()
        self._deny_pending()
        if self.kill_event:
            self.kill_event.set()
        self.stop_speaking()
        if was_active and self.hermes_mode and self.hermes is not None:
            self.hermes.cancel()                 # tell Hermes to stop only if a turn was running
        if self._turn_task and not self._turn_task.done():
            self._turn_task.cancel()
            await asyncio.gather(self._turn_task, return_exceptions=True)
        if was_active:                       # only note a stop when something was running
            await self.emit_action("-", "stopped", "Stopped")
        if self.sm.state not in (State.PAUSED, State.OFF):
            self.sm.to(State.LISTENING)

    # --- turns ----------------------------------------------------------
    async def _turn_from_audio(self, samples):
        epoch = self._audio_epoch
        import time as _t
        # Semantic endpointing: fold in any held (trailed-off) utterance and transcribe the
        # MERGED audio as one coherent request, so a mid-thought pause doesn't split the sentence.
        if self._pending_audio is not None:
            import numpy as np
            self._cancel_pending_timer()
            try:
                samples = np.concatenate([self._pending_audio, samples])
            except Exception:
                pass
            self._pending_audio = None
            self._pending_text = ""
        n = 0 if samples is None else len(samples)
        config.dlog(f"turn: transcribe start ({n} samples)")
        _t0 = _t.time()
        text = ""
        if stt.available():
            try:
                text = await asyncio.wait_for(
                    asyncio.to_thread(stt.transcribe, samples), timeout=20)
            except asyncio.TimeoutError:
                config.dlog("turn: transcribe TIMEOUT (>20s)")
        if epoch != self._audio_epoch:
            return
        secs = round(_t.time() - _t0, 2)
        config.dlog(f"turn: transcript={text!r} ({secs}s)")
        trace.event("stt", secs=secs, samples=n, transcript=text)
        if not text:
            await self.emit({"type": "transcript", "role": "system", "text": "(didn't catch that)"})
            return
        # Attention gate (open mic, design §7): the mic hears EVERYTHING in the room —
        # videos, calls, other people. Only answer speech addressed to us: a wake phrase
        # ("Jarvis …") or anything inside the active conversation window. Unaddressed
        # speech is traced + shown faintly, never sent to the brain (no junk "..." turns).
        if self.open_mic:
            verdict = self._attention_verdict(text)
            if verdict == "ignored":
                config.dlog(f"[attn] unaddressed, ignored: {text!r}")
                trace.event("unaddressed", text=text)
                await self.emit({"type": "heard", "addressed": False})
                return
            if verdict == "wake_only":            # just "Jarvis" → acknowledge, open the window
                self._bump_attention()
                tts.chime("listen")
                tts.speak("Yes?")
                await self.emit({"type": "heard", "text": text, "addressed": True})
                return
            if self._wake_re.match(text):
                text = self._strip_wake(text)
            self._bump_attention()
        # If the speaker trailed off on a continuation word ("… open the") they're likely
        # mid-thought — hold briefly and merge what comes next instead of firing a half request.
        if (self.open_mic and config.VAD_CONTINUE_MS > 0 and stt.looks_incomplete(text)
                and n < config.SAMPLE_RATE * 15):
            self._pending_audio = samples
            self._pending_text = text
            self._schedule_pending_finalize()
            config.dlog(f"[turn] semantic hold ({config.VAD_CONTINUE_MS}ms): {text!r}")
            return
        await self._start_turn(text, source="voice")

    def _schedule_pending_finalize(self):
        self._cancel_pending_timer()
        self._pending_timer = self.loop.call_later(
            config.VAD_CONTINUE_MS / 1000.0, self._finalize_pending)

    def _cancel_pending_timer(self):
        if self._pending_timer is not None:
            try:
                self._pending_timer.cancel()
            except Exception:
                pass
            self._pending_timer = None

    def _finalize_pending(self):
        """No continuation arrived within the window → treat the held utterance as complete."""
        self._pending_timer = None
        if self._pending_audio is None or not self.open_mic:
            return
        text = self._pending_text
        self._pending_audio = None
        self._pending_text = ""
        if text.strip() and not self._turn_busy():
            config.dlog(f"[turn] semantic finalize: {text!r}")
            self._turn_task = self._spawn(self._start_turn(text, source="voice"))

    async def _start_turn(self, text: str, source: str = "text"):
        if not text.strip():
            return
        turn_id = self.turn_id = trace.new_turn(source, text)
        self.action_seq = 0
        self.partial_answer = ""
        # Voice pause (FR-5) — local intent, no LLM, no session created for it.
        norm = re.sub(r"[^a-z ]", "", text.lower()).strip()
        if norm in _PAUSE_PHRASES:
            self.turn_id = None
            await self.emit({"type": "transcript", "role": "user", "text": text})
            await self._stop_listening()
            self.sm.to(State.PAUSED)
            tts.speak("Paused. Press control alt P, or click the orb, to resume.")
            await self.emit({"type": "transcript", "role": "assistant",
                             "text": "Paused — Ctrl+Alt+P or click the orb to resume."})
            return
        brain = self._active_brain()
        if brain is None:
            self.turn_id = None
            await self.emit({"type": "transcript", "role": "assistant",
                             "text": "Brain offline — set OPENROUTER_API_KEY (local) or enable Hermes mode."})
            return
        if self.kill_event:
            self.kill_event.clear()
        self._browser_active_turn = False    # fresh context each turn
        prior = self._prior_exchange()       # snapshot BEFORE this turn enters history (correction detection)
        if self.session_id is None:          # first turn of a fresh chat → open a session
            self.session_id = self.memory.start_session(title=text)
            await self.emit_sessions()
        sid = self.session_id
        hermes_mode = self.hermes_mode
        memory_on = self.memory_on
        await self.emit({"type": "transcript", "role": "user", "text": text, "turnId": turn_id})
        self.sm.to(State.ACTIVE)
        self._bump_attention()               # an addressed turn keeps the conversation window open
        if source == "voice":
            tts.chime("ack")                 # sonic "got it" — masks the seconds before first audio
        answer = ""
        narrator = self._spawn(self._progress_narrator()) if config.PROGRESS_SPEECH_S > 0 else None
        try:
            config.dlog(f"turn: brain start (hermes={hermes_mode})")
            answer = await asyncio.wait_for(
                brain.run_turn(text),
                # Hermes runs a whole tool-calling task per turn; give run_turn's own
                # timeout+reset room to fire first (+30s margin) instead of the core killing it.
                timeout=(config.HERMES_TURN_TIMEOUT + 30 if hermes_mode else 120))
            config.dlog(f"turn: brain done answer={answer[:80]!r}")
            trace.event("answer", text=answer)
            answer = await self._deliver_answer(answer, turn_id=turn_id)
        except asyncio.TimeoutError:
            config.dlog("turn: brain TIMEOUT")
            trace.event("turn_error", reason="timeout")
            self.stop_speaking()
            msg = "That took too long, so I stopped it. Try again, or break it into smaller steps."
            tts.chime("error")
            tts.speak(msg)
            await self.emit({"type": "transcript", "role": "assistant",
                             "text": msg + " (timed out — details in data/trace.jsonl)"})
        except asyncio.CancelledError:
            trace.event("turn_error", reason="cancelled")   # barge-in / kill abandoned the turn
        except Exception as e:
            from core.actions.permissions import KillSignal
            config.dlog(f"turn: brain error {e}")
            if isinstance(e, KillSignal):
                trace.event("turn_error", reason="killed")
                self.stop_speaking()
            else:
                trace.error("start_turn", e)
                self.stop_speaking()
                friendly = self._friendly_error(e)
                tts.chime("error")
                tts.speak(friendly)
                await self.emit({"type": "transcript", "role": "assistant",
                                 "text": f"{friendly} ({type(e).__name__}: {e})"})
        finally:
            is_current = self.turn_id == turn_id
            if is_current:
                self.partial_answer = ""
                self.turn_id = None
            if narrator is not None:
                narrator.cancel()
            if is_current and self.sm.state not in (State.PAUSED, State.OFF):
                self.sm.to(State.LISTENING)
            # Hermes keeps its own context, but the panel's session history (and a later
            # switch back to the local brain) live in OUR store — persist the exchange,
            # which the local Brain does itself via history_add_user/assistant.
            if hermes_mode and sid is not None:
                self.memory.add_turn(sid, "user", text)
                if sid == self.session_id:
                    self.history.append({"role": "user", "content": text})
                if answer:
                    self.memory.add_turn(sid, "assistant", answer)
                    if sid == self.session_id:
                        self.history.append({"role": "assistant", "content": answer})
                if sid == self.session_id:
                    self._trim()
            self._spawn(self.emit_sessions())   # refresh sidebar (count/order)
            # Remember whether this turn drove the browser (continuation lock next turn, item 12).
            self._last_turn_used_browser = any(str(t).startswith("browser_") for t in self._turn_tools)
            # Learn from EVERY non-trivial turn — including failed / canceled / empty-answer
            # ones (those carry the strongest lesson signal). Snapshot the per-turn state so
            # an overlapping next turn can't clobber it. In Hermes mode, Hermes owns memory.
            if memory_on and not hermes_mode and sid is not None:
                self._spawn(self._learn_bg(text, answer, list(self._turn_outcomes),
                                           list(self._turn_tools), sid, prior))

    async def _deliver_answer(self, answer: str, turn_id=None) -> str:
        """Surface the brain's answer honestly. A junk/empty answer ('...') or a raw
        internal error string must never be what the user hears — translate both to a
        short human sentence and keep the raw detail in the panel/trace."""
        raw = (answer or "").strip()
        if raw.startswith("[Hermes error"):
            trace.event("hermes_error_answer", text=raw)
            msg = "The Hermes brain hit a problem with that one. I've reset it — try again."
            tts.chime("error")
            tts.speak(msg)
            await self.emit({"type": "transcript", "role": "system", "text": raw})
            await self.emit({"type": "answer", "text": msg, "turnId": turn_id})
            return ""                        # don't persist the raw error as the exchange
        if raw in ("", "...", "…", ". . ."):
            trace.event("empty_answer")
            msg = "Hmm, I came up empty on that one. Mind rephrasing?"
            tts.chime("error")
            tts.speak(msg)
            await self.emit({"type": "answer", "text": msg, "turnId": turn_id})
            return ""
        await self.emit({"type": "answer", "text": answer, "turnId": turn_id})
        return answer

    def _friendly_error(self, e: Exception) -> str:
        """Map a turn failure to one short, speakable sentence (raw detail stays in the
        trace + panel). The user must never hear '[error: ConnectionError...]'."""
        blob = f"{type(e).__name__}: {e}".lower()
        if "authentication" in blob or "invalid api key" in blob or "401" in blob:
            return "My API key was rejected — check the OpenRouter key in the settings."
        if "ratelimit" in blob or "rate limit" in blob or "429" in blob:
            return "The model service is rate-limiting me. Give it a few seconds and ask again."
        if any(k in blob for k in ("connection", "connect", "timeout", "timed out",
                                   "network", "unreachable", "getaddrinfo", "ssl")):
            return "I can't reach my language model — the internet connection may be down. I'll be ready when it's back."
        return "Something went wrong with that one — the details are in the log. Try again."

    async def _progress_narrator(self):
        """Fill dead air on long turns: a multi-step task can run 30-60s of silent tool
        calls, which feels frozen. If nothing has played for PROGRESS_SPEECH_S, say a
        short 'still working'. Cancelled by _start_turn the moment the turn ends."""
        lines = ["Still working on it.",
                 "Almost there — still working.",
                 "This is taking a while. Say stop if you want me to drop it."]
        try:
            for i, line in enumerate(lines):
                await asyncio.sleep(config.PROGRESS_SPEECH_S * (1 if i == 0 else 2.5))
                while tts.busy():            # audio is flowing — the user isn't in dead air
                    await asyncio.sleep(1.0)
                config.dlog(f"[turn] progress narration {i + 1}")
                tts.speak(line)
        except asyncio.CancelledError:
            pass

    async def _confirm_from_audio(self, samples, cid):
        """A confirm prompt is open and the user spoke — interpret it as yes/no. Anything
        ambiguous is ignored (the panel buttons still work, and the 120s timeout denies)."""
        if tts.busy():
            # the question is still playing — this capture is likely our own echo
            config.dlog("[confirm] audio overlapped the prompt playback; ignoring (echo suspect)")
            return
        epoch = self._audio_epoch
        try:
            text = await asyncio.wait_for(asyncio.to_thread(stt.transcribe, samples), timeout=20)
        except Exception:
            return
        if epoch != self._audio_epoch:
            return
        norm = re.sub(r"[^a-z' ]", " ", (text or "").lower())
        norm = re.sub(r"\s+", " ", norm).strip()
        if not norm or "say yes or no" in norm:   # our own prompt echoed back
            return
        words = set(norm.split())
        yes_hit = bool(words & _CONFIRM_YES or any(p in norm for p in _CONFIRM_YES_PHRASES))
        no_hit = bool(words & _CONFIRM_NO or any(p in norm for p in _CONFIRM_NO_PHRASES))
        if yes_hit and no_hit:                    # "yes… no wait" / echo — ambiguous, ignore
            config.dlog(f"[confirm] ambiguous voice reply, ignoring: {text!r}")
            return
        allow = False if no_hit else (True if yes_hit else None)
        if allow is None:
            config.dlog(f"[confirm] voice reply not a clear yes/no, ignoring: {text!r}")
            return
        config.dlog(f"[confirm] voice reply {text!r} -> {allow}")
        if cid not in self._pending_confirms or self._pending_confirms[cid].done():
            return
        self._resolve_confirm(cid, allow)
        trace.event("voice_confirm", allow=allow)
        await self.emit({"type": "transcript", "role": "user", "text": text})

    # --- TTS (streamed sentences) --------------------------------------
    def on_assistant_delta(self, text: str, turn_id=None):
        """Called on the loop thread as tokens stream in."""
        if turn_id is not None and turn_id != self.turn_id:
            return
        if self.kill_event and self.kill_event.is_set():
            return   # killed mid-stream: stop feeding the overlay + TTS
        self.partial_answer += text
        self._spawn(self.emit({"type": "assistant_delta", "text": text, "turnId": self.turn_id}))
        self._sentence_buf += text
        last = 0
        for match in _SENTENCE_END.finditer(self._sentence_buf):
            sentence = match.group().strip()
            if sentence:
                tts.speak(sentence)      # sanitized; the model keeps spoken answers short (voice-first)
            last = match.end()
        self._sentence_buf = self._sentence_buf[last:]

    async def finish_speaking(self):
        rest = self._sentence_buf.strip()
        self._sentence_buf = ""
        if rest:
            tts.speak(rest)

    def stop_speaking(self):
        tts.stop()
        self._sentence_buf = ""

    async def _warm_all(self):
        """Preload STT/TTS models, RapidOCR, and prime PortAudio so the first turn /
        first Start isn't slow. The four are independent, so run them concurrently on
        the thread pool (first-turn readiness = max, not sum)."""
        def warm_stt():
            if stt.is_cloud():
                return
            import numpy as np
            if stt.available():
                stt.transcribe(np.zeros(16000, dtype="float32"))
        def warm_ocr():
            from core.perception import ocr
            ocr._get_engine()      # RapidOCR init is 1-2s; pay it here, not on first capture
        def warm_telemetry():
            from core import telemetry
            telemetry.init()       # pay the Langfuse/OpenTelemetry import off-loop, post-bind
        await asyncio.gather(
            asyncio.to_thread(mic.prewarm),
            asyncio.to_thread(warm_ocr),
            asyncio.to_thread(warm_stt),
            asyncio.to_thread(tts.warm),
            asyncio.to_thread(warm_telemetry),
            return_exceptions=True,
        )
        # Probes are cached now (warm imported the heavy modules), so this is non-blocking.
        print(f"[core] capabilities: mic={mic.available()} stt={stt.available()} "
              f"tts={tts.available()} brain={self.brain is not None} "
              f"vision_to_brain={self.vision_enabled} vision_helper={config.VISION_MODEL or 'off'}")
        # Ready signal: refresh the capability pills and play a soft chime so the user
        # knows models are warm (talking before this can race a model load).
        config.dlog("[core] warm complete — ready")
        await self.emit(self._caps_msg())
        self.ready = True
        await self.emit({"type": "ready"})
        tts.chime("ready")

    async def _speaking_monitor(self):
        """Mirror the TTS engine's speaking state to the overlay (orb animation), duck
        other apps' audio while we speak, and restart the attention window when a reply
        ends (follow-ups shouldn't need the wake word)."""
        from core.audio import ducking
        last = False
        while True:
            cur = tts.is_speaking()
            if cur != last:
                last = cur
                self._speaking = cur
                config.dlog(f"[tts] speaking={cur}")
                if not cur:
                    self._bump_attention()
                if config.DUCK_OTHERS:
                    self._spawn(asyncio.to_thread(ducking.duck if cur else ducking.restore))
                await self.emit({"type": "speaking", "on": cur})
            await asyncio.sleep(0.1)

    # --- safety round-trips (awaited by the tool layer) ----------------
    async def request_confirm(self, question: str, danger: bool) -> bool:
        if self.decision or not self.clients:
            return False
        self._confirm_seq += 1
        cid = f"{self.gateway.instance}-{self._confirm_seq}"
        fut = self.loop.create_future()
        self._pending_confirms[cid] = fut
        self.decision = {"type": "confirm_request", "id": cid, "question": question,
                         "danger": danger, "seconds": 120}
        self._awaiting_voice_confirm = self.open_mic
        try:
            await self.emit(self.decision)
            if danger or self.open_mic:
                tts.speak(question + (" Say yes or no." if self.open_mic else ""))
            return await asyncio.wait_for(fut, timeout=120)
        except asyncio.TimeoutError:
            return False
        finally:
            self._awaiting_voice_confirm = False
            self._pending_confirms.pop(cid, None)
            self.decision = None
            await self.emit({"type": "decision_closed", "id": cid})

    def _resolve_confirm(self, cid, allow: bool):
        fut = self._pending_confirms.get(cid)
        if fut and not fut.done():
            fut.set_result(allow)

    async def preview(self, desc: str) -> bool:
        """Fail closed unless a visible panel acknowledges this exact preview."""
        if self.decision or not self.clients:
            return False
        self._confirm_seq += 1
        cid = f"{self.gateway.instance}-{self._confirm_seq}"
        self._cancel_action = asyncio.Event()
        self._preview_visible = asyncio.Event()
        self.decision = {"type": "action", "status": "preview", "id": cid,
                         "desc": desc, "seconds": PREVIEW_SECONDS}
        try:
            await self.emit(self.decision)
            try:
                await asyncio.wait_for(self._preview_visible.wait(), timeout=3)
            except asyncio.TimeoutError:
                return False
            try:
                await asyncio.wait_for(self._cancel_action.wait(), timeout=PREVIEW_SECONDS)
            except asyncio.TimeoutError:
                return (not self._cancel_action.is_set() and self.enable_actions
                        and not self.kill_event.is_set() and bool(self.clients))
            return False
        finally:
            self.decision = None
            self._cancel_action = None
            await self.emit({"type": "decision_closed", "id": cid})

    # --- history --------------------------------------------------------
    def build_messages(self) -> list[dict]:
        from core.brain.prompts import SYSTEM_PROMPT
        from core.brain import skills
        msgs = [{"role": "system", "content": SYSTEM_PROMPT}]
        blk = skills.block(self.active_skills)          # after the cached system prompt
        if blk:
            msgs.append({"role": "system", "content": blk})
        if self.active_memory_block:                    # recalled facts/lessons (§12)
            msgs.append({"role": "system", "content": self.active_memory_block})
        return msgs + self.history

    def history_add_user(self, text: str):
        self.history.append({"role": "user", "content": text})
        if self.session_id is not None:
            self.memory.add_turn(self.session_id, "user", text)
        self._trim()

    def history_add_assistant(self, text: str, tool_calls: list):
        msg = {"role": "assistant", "content": text or ""}
        if tool_calls:
            msg["tool_calls"] = [{
                "id": tc.id, "type": "function",
                "function": {"name": tc.name, "arguments": tc.raw_args or json.dumps(tc.args)},
            } for tc in tool_calls]
        self.history.append(msg)
        if text and self.session_id is not None:
            self.memory.add_turn(self.session_id, "assistant", text)

    def history_add_tool_result(self, tool_call_id: str, text: str, image_b64=None):
        self.history.append({"role": "tool", "tool_call_id": tool_call_id, "content": text})
        if image_b64 and self.vision_enabled:
            self.history.append({"role": "user", "content": [
                {"type": "text", "text": "[screenshot for the capture_screen call above]"},
                {"type": "image_url",
                 "image_url": {"url": f"data:image/png;base64,{image_b64}"}},
            ]})

    def prune_history(self):
        # keep only the most recent screenshot; replace older images with text
        img_idxs = [i for i, m in enumerate(self.history)
                    if isinstance(m.get("content"), list)
                    and any(p.get("type") == "image_url" for p in m["content"])]
        for i in img_idxs[:-1]:
            self.history[i] = {"role": "user", "content": "[screenshot omitted to save context]"}
        # capture_screen results are large (element dumps + descriptions); keep only
        # the most recent, trim older ones so context/latency don't grow every turn.
        # substring (not startswith): browser captures are prefixed with a "NOTE: …" banner.
        cap_idxs = [i for i, m in enumerate(self.history)
                    if m.get("role") == "tool" and isinstance(m.get("content"), str)
                    and ("On-screen elements" in m["content"]
                         or "(no accessibility" in m["content"])]
        for i in cap_idxs[:-1]:
            self.history[i] = {**self.history[i], "content": "[earlier screen capture omitted]"}

    def _trim(self):
        # soft cap; never start the window on a 'tool' message (would orphan it)
        if len(self.history) <= MAX_HISTORY:
            return
        cut = len(self.history) - MAX_HISTORY
        while cut < len(self.history) and self.history[cut].get("role") == "tool":
            cut += 1
        self.history = self.history[cut:]

    def last_user_text(self) -> str | None:
        """Most recent plain-text user message — used to focus the vision helper."""
        for m in reversed(self.history):
            if m.get("role") == "user" and isinstance(m.get("content"), str):
                return m["content"]
        return None


def _set_dpi_aware():
    """Make UIA physical coordinates match pyautogui clicks under Windows display
    scaling — otherwise clicks land in the wrong place on scaled (125%/150%) displays."""
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)   # per-monitor v2
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def main():
    _set_dpi_aware()
    app = App()
    try:
        asyncio.run(app.run())
    except KeyboardInterrupt:
        print("\n[core] shutting down.")


if __name__ == "__main__":
    main()
