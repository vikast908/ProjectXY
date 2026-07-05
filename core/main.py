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

from core import config, trace
from core.audio import mic, stt, tts
from core.memory.store import Store
from core.state import State, StateMachine

PREVIEW_SECONDS = 0.8
MAX_HISTORY = 60
_SENTENCE_END = re.compile(r"[^.!?\n]*[.!?\n]")
# Voice pause intent (FR-5: pause "via voice") — handled locally, before the brain.
# Conservative exact-phrase match: a mishear must not pause the assistant.
_PAUSE_PHRASES = {"pause listening", "stop listening", "pause the mic", "mute the mic",
                  "stop the mic", "go to sleep", "pause yourself"}


class App:
    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self.clients: set = set()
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
        if _ui.get("tts_voice"): config.TTS_VOICE = _ui["tts_voice"]      # persisted voice / speed / effect
        if _ui.get("tts_effect"): config.TTS_EFFECT = _ui["tts_effect"]
        if _ui.get("ocr_device"): config.OCR_DEVICE = _ui["ocr_device"]   # persisted OCR compute device
        if _ui.get("stt_device"): config.STT_DEVICE = _ui["stt_device"]   # persisted STT compute device
        if _ui.get("stt_engine"): config.STT_ENGINE = _ui["stt_engine"]   # parakeet | whisper
        if _ui.get("tts_engine"): config.TTS_ENGINE = _ui["tts_engine"]   # chatterbox | kokoro
        if _ui.get("tts_clone_ref") is not None: config.TTS_CLONE_REF = _ui["tts_clone_ref"]
        if _ui.get("barge_in") is not None: config.BARGE_IN = bool(_ui["barge_in"])  # talk-over toggle
        self.cloned_voices = self._load_clones()   # [{name, ref}] saved Chatterbox voice clones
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
        self._pending_audio = None         # semantic endpointing: held audio that trailed off mid-thought
        self._pending_text = ""            # its transcript (finalized if no continuation arrives)
        self._pending_timer = None         # loop timer that finalizes a held utterance
        self.enable_actions = True         # Phase 2 tools on/off
        self.shadow_mode = True            # preview actions before executing (design §9)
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
        async with websockets.serve(self._serve_client, config.WS_HOST, config.WS_PORT):
            print(f"[core] listening on ws://{config.WS_HOST}:{config.WS_PORT}")
            await asyncio.Future()  # run forever

    async def _serve_client(self, ws, *_):
        self.clients.add(ws)
        config.dlog(f"[ws] client connected (total={len(self.clients)})")
        await self._send(ws, {"type": "state", "state": self.sm.state.value})
        await self._send(ws, self._caps_msg())
        await self._send(ws, self._config_msg())
        await self._send(ws, self._history_msg())
        await self._send(ws, self._sessions_msg())
        await self._send(ws, {"type": "orb", "value": self.orb_design})
        await self._send(ws, {"type": "orb_color", "value": self.orb_color})
        await self._send(ws, {"type": "memory_state", "on": self.memory_on})
        try:
            async for raw in ws:
                try:
                    await self._handle_msg(json.loads(raw))
                except Exception as e:
                    print(f"[core] bad message: {e}")
        finally:
            self.clients.discard(ws)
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

    async def emit_action(self, tool, status, desc):
        await self.emit({"type": "action", "tool": tool, "status": status, "desc": desc})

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

    def _save_ui(self) -> None:
        try:
            (config.DATA_DIR / "ui_prefs.json").write_text(
                json.dumps({"orb": self.orb_design, "orb_color": self.orb_color, "memory": self.memory_on,
                            "hermes": self.hermes_mode, "tts_voice": config.TTS_VOICE,
                            "tts_speed": config.TTS_SPEED, "tts_effect": config.TTS_EFFECT,
                            "ocr_device": config.OCR_DEVICE, "stt_device": config.STT_DEVICE,
                            "stt_engine": config.STT_ENGINE, "tts_engine": config.TTS_ENGINE,
                            "tts_clone_ref": config.TTS_CLONE_REF, "barge_in": config.BARGE_IN}))
        except Exception:
            pass

    def _load_clones(self) -> list:
        try:
            return json.loads((config.DATA_DIR / "cloned_voices.json").read_text())
        except Exception:
            return []

    def _save_clones(self) -> None:
        try:
            (config.DATA_DIR / "cloned_voices.json").write_text(json.dumps(self.cloned_voices))
        except Exception:
            pass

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
        try:
            await asyncio.to_thread(stt._get_model)
        except Exception as e:
            config.dlog(f"[stt] model reload failed: {e}")
        await self.emit_config()

    async def _warm_engines_bg(self):
        """Start the isolated engine workers (Parakeet / Chatterbox) off the event loop when they're
        the selected + installed engine, so the first turn isn't slow. No-op if not installed."""
        try:
            if stt.current_engine() == "parakeet":
                from core.audio import parakeet_client
                await asyncio.to_thread(parakeet_client.warm)
            if tts.current_engine() == "chatterbox":
                from core.audio import chatterbox_client
                await asyncio.to_thread(chatterbox_client.warm)
        except Exception as e:
            config.dlog(f"[engines] warm failed: {e}")
        await self.emit_config()

    def _config_msg(self) -> dict:
        from core.audio import effects
        from core.perception import ocr
        return {"type": "config", "model": config.MODEL,
                "effort": config.REASONING_EFFORT, "vision_model": config.VISION_MODEL,
                "shadow": self.shadow_mode, "actions": self.enable_actions,
                "hermes": self.hermes_mode,
                "voice": config.TTS_VOICE, "speed": config.TTS_SPEED, "effect": config.TTS_EFFECT,
                "voices": config.VOICE_CATALOG, "effects": effects.CATALOG,
                "ocr_device": config.OCR_DEVICE,          # user preference (auto/gpu/cpu)
                "ocr_gpu": ocr.gpu_available(),           # is a GPU onnxruntime provider present?
                "ocr_effective": ocr.resolve_device(config.OCR_DEVICE),   # what OCR actually runs on
                "stt_device": config.STT_DEVICE,          # speech-recognition device preference
                "stt_gpu": stt.gpu_available(),           # is a CUDA device present for STT?
                "stt_effective": stt.current_device(),    # what STT is actually using
                "stt_engine": config.STT_ENGINE,          # parakeet | whisper (preference)
                "stt_engine_effective": stt.current_engine(),      # what STT engine is actually used
                "parakeet_installed": stt.parakeet_installed(),
                "tts_engine": config.TTS_ENGINE,          # chatterbox | kokoro (preference)
                "tts_engine_effective": tts.current_engine(),      # what TTS engine is actually used
                "chatterbox_installed": tts.chatterbox_installed(),
                "clone_ref": config.TTS_CLONE_REF,        # active voice-clone reference (chatterbox)
                "cloned_voices": self.cloned_voices,      # [{name, ref}] saved clones for the voice list
                "barge_in": config.BARGE_IN}              # talk-over-the-assistant enabled?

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
        return {"type": "history", "turns": self.memory.recent_turns(self.session_id, 40)}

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
    async def _handle_msg(self, m: dict):
        t = m.get("type")
        config.dlog(f"[ws] recv {t}")
        if t == "ptt":
            await self.on_ptt(bool(m.get("down")))
        elif t == "listen_toggle":
            await self.on_listen_toggle()
        elif t == "text":                      # typed input (useful w/o mic)
            await self.on_text(m.get("text", ""))
        elif t == "pause":
            await self.on_pause()
        elif t == "resume":
            await self.on_resume()
        elif t == "kill":
            await self.on_kill()
        elif t == "shutdown":
            await self._shutdown()
        elif t == "confirm_response":
            self._resolve_confirm(m.get("id"), bool(m.get("allow")))
        elif t == "cancel_action":
            if self._cancel_action:
                self._cancel_action.set()
        elif t == "set_shadow":
            self.shadow_mode = bool(m.get("on")); await self.emit_config()
        elif t == "set_actions":
            self.enable_actions = bool(m.get("on")); await self.emit_config()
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
        elif t == "set_stt_device":              # GPU / CPU / auto for speech recognition
            stt.set_device(m.get("value", "auto"))
            self._save_ui()
            self._spawn(self._reload_stt_bg())   # reload model off-loop (GPU large-v3: 1st use downloads ~3GB)
            await self.emit_config()
        elif t == "set_barge":                   # let the user talk over the assistant
            config.BARGE_IN = bool(m.get("on"))
            self._save_ui(); await self.emit_config()
        elif t == "set_stt_engine":              # parakeet | whisper
            stt.set_engine(m.get("value", "whisper"))
            self._save_ui()
            self._spawn(self._warm_engines_bg())
            await self.emit_config()
        elif t == "set_tts_engine":              # chatterbox | kokoro
            tts.set_engine(m.get("value", "kokoro"))
            self._save_ui()
            self._spawn(self._warm_engines_bg())
            await self.emit_config()
        elif t == "set_clone_ref":               # select a voice: "" = built-in, else a clone's ref path
            config.TTS_CLONE_REF = (m.get("value") or "").strip()
            if config.TTS_CLONE_REF:
                config.TTS_ENGINE = "chatterbox"     # a clone only works with Chatterbox
                self._spawn(self._warm_engines_bg())
            self._save_ui(); await self.emit_config()
        elif t == "add_clone_voice":             # register a named voice clone → appears in the list
            name = (m.get("name") or "").strip()
            path = (m.get("path") or "").strip()
            if not name:
                await self.emit({"type": "transcript", "role": "system", "text": "Clone needs a name."})
            elif not (path and os.path.isfile(path)):
                await self.emit({"type": "transcript", "role": "system",
                                 "text": f"Clone file not found: {path}"})
            else:
                self.cloned_voices = [v for v in self.cloned_voices if v.get("name") != name]
                self.cloned_voices.append({"name": name, "ref": path})
                self._save_clones()
                config.TTS_ENGINE = "chatterbox"; config.TTS_CLONE_REF = path   # activate the new voice
                self._save_ui(); self._spawn(self._warm_engines_bg())
            await self.emit_config()
        elif t == "remove_clone_voice":
            name = (m.get("name") or "").strip()
            gone = next((v for v in self.cloned_voices if v.get("name") == name), None)
            self.cloned_voices = [v for v in self.cloned_voices if v.get("name") != name]
            self._save_clones()
            if gone and config.TTS_CLONE_REF == gone.get("ref"):
                config.TTS_CLONE_REF = ""; self._save_ui()      # deselected → back to built-in
            await self.emit_config()
        elif t == "get_history":
            await self.emit(self._history_msg())
        elif t == "get_config":
            await self.emit(self._config_msg())
        elif t == "clear_history":          # "New chat" — detach; next turn opens a fresh session
            if self.memory_on and self.session_id is not None:
                self._spawn(self._summarize_bg(self.session_id))   # summarize the chat being left
            self.history = []
            self.session_id = None
            await self.emit({"type": "history", "turns": []})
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
            await self.emit(self._memory_msg())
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
            await self.emit_sessions()
        elif t == "get_session":            # view a past session (read-only)
            sid = m.get("id")
            if sid is not None:
                await self.emit({"type": "session_detail", "id": int(sid),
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
                    self.session_id = None
                    self.history = []
                    await self.emit({"type": "history", "turns": []})
                await self.emit_sessions()

    # --- lifecycle handlers --------------------------------------------
    async def on_ptt(self, down: bool):
        if self.sm.state in (State.PAUSED, State.OFF):
            return
        if down:
            if self._speaking:               # barge-in: stop talking
                self.stop_speaking()
            if self._turn_task and not self._turn_task.done():
                self._turn_task.cancel()     # barge-in: abandon the in-flight turn
            if not mic.available():
                await self.emit({"type": "transcript", "role": "assistant",
                                 "text": "Microphone support isn't installed (pip install sounddevice)."})
                return
            self.recorder.start()
            await self.emit({"type": "recording", "on": True})
        else:
            await self.emit({"type": "recording", "on": False})
            samples = self.recorder.stop()
            self._turn_task = asyncio.create_task(self._turn_from_audio(samples))

    async def on_text(self, text: str):
        """Typed input. Uses the same barge-in/overlap guard as the audio path so a
        second message (or typing mid-turn) can't run two turns over shared state."""
        if not text.strip():
            return
        if self._speaking:
            self.stop_speaking()
        if self._turn_task and not self._turn_task.done():
            if self.hermes_mode and self.hermes is not None:
                self.hermes.cancel()          # barge-in: stop Hermes's IN-FLIGHT turn only
            self._turn_task.cancel()          # abandon the in-flight turn
        self._turn_task = self._spawn(self._start_turn(text, source="text"))

    async def on_pause(self):
        self.stop_speaking()
        await self._stop_listening()
        self.sm.to(State.PAUSED)

    async def on_resume(self):
        self.sm.to(State.LISTENING)

    async def _resume_session(self, sid: int):
        """Make a stored session the live conversation and rebuild the brain context
        from its text turns (tool calls aren't persisted — a clean chat context)."""
        if self.memory_on and self.session_id is not None and self.session_id != sid:
            self._spawn(self._summarize_bg(self.session_id))   # summarize the one being left
        turns = self.memory.session_turns(sid)
        self.session_id = sid
        self.history = [{"role": t["role"], "content": t["text"]} for t in turns]
        self._trim()
        config.dlog(f"[session] resumed {sid} ({len(turns)} turns)")
        await self.emit(self._history_msg())
        await self.emit_sessions()

    async def on_listen_toggle(self):
        """Toggle continuous ('open mic') listening — no holding required."""
        config.dlog(f"[listen] toggle (open_mic={self.open_mic} state={self.sm.state.value} mic={mic.available()})")
        if self.sm.state == State.OFF:
            return
        if self.open_mic:
            await self._stop_listening()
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
            is_speaking=lambda: tts.busy() or self._turn_busy(),
            on_barge=self._on_barge,
        )
        if not await asyncio.to_thread(self.listener.start):   # True only if the mic actually opened
            self.listener = None
            config.dlog("[listen] mic failed to open")
            await self.emit({"type": "transcript", "role": "assistant",
                             "text": "I couldn't open the microphone."})
            await self.emit({"type": "recording", "on": False})
            return
        self.open_mic = True
        config.dlog("[listen] open-mic started")
        await self.emit({"type": "recording", "on": True})

    async def _stop_listening(self):
        self.open_mic = False
        if self.listener:
            self.listener.stop()
            self.listener = None
        await self.emit({"type": "recording", "on": False})

    def _turn_busy(self) -> bool:
        return self._turn_task is not None and not self._turn_task.done()

    def _on_utterance(self, samples):
        # called from the listener thread; hop to the loop. A barge-in utterance is allowed
        # through even though a turn is (being) cancelled — _barge_pending bridges the gap.
        busy = self._turn_busy()
        config.dlog(f"[mic] utterance received (turn_busy={busy} barge={self._barge_pending})")
        if busy and not self._barge_pending:
            return
        self.loop.call_soon_threadsafe(self._launch_turn, samples)

    def _launch_turn(self, samples):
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
        config.dlog("[turn] barge-in: interrupting the reply")
        trace.event("barge_in")
        self._barge_pending = True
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
        trace.event("shutdown")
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
            await self.emit({"type": "state", "state": "off"})
        except Exception:
            pass
        os._exit(0)          # daemon threads (tts/mic) die with the process — clean full stop

    async def on_kill(self):
        was_active = self._speaking or self._turn_busy()
        if self.kill_event:
            self.kill_event.set()
        self.stop_speaking()
        if was_active and self.hermes_mode and self.hermes is not None:
            self.hermes.cancel()                 # tell Hermes to stop only if a turn was running
        if self._turn_task and not self._turn_task.done():
            self._turn_task.cancel()
        if was_active:                       # only note a stop when something was running
            await self.emit_action("-", "stopped", "Stopped")
        self.sm.to(State.LISTENING)

    # --- turns ----------------------------------------------------------
    async def _turn_from_audio(self, samples):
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
        secs = round(_t.time() - _t0, 2)
        config.dlog(f"turn: transcript={text!r} ({secs}s)")
        trace.event("stt", secs=secs, samples=n, transcript=text)
        if not text:
            await self.emit({"type": "transcript", "role": "system", "text": "(didn't catch that)"})
            return
        # If the speaker trailed off on a continuation word ("… open the") they're likely
        # mid-thought — hold briefly and merge what comes next instead of firing a half request.
        if (config.VAD_CONTINUE_MS > 0 and stt.looks_incomplete(text)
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
        if self._pending_audio is None:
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
        trace.new_turn(source, text)
        # Voice pause (FR-5) — local intent, no LLM, no session created for it.
        norm = re.sub(r"[^a-z ]", "", text.lower()).strip()
        if norm in _PAUSE_PHRASES:
            await self.emit({"type": "transcript", "role": "user", "text": text})
            await self._stop_listening()
            self.sm.to(State.PAUSED)
            tts.speak("Paused. Press control alt P, or click the orb, to resume.")
            await self.emit({"type": "transcript", "role": "assistant",
                             "text": "Paused — Ctrl+Alt+P or click the orb to resume."})
            return
        brain = self._active_brain()
        if brain is None:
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
        await self.emit({"type": "transcript", "role": "user", "text": text})
        self.sm.to(State.ACTIVE)
        answer = ""
        try:
            config.dlog(f"turn: brain start (hermes={self.hermes_mode})")
            answer = await asyncio.wait_for(
                brain.run_turn(text),
                # Hermes runs a whole tool-calling task per turn; give run_turn's own
                # timeout+reset room to fire first (+30s margin) instead of the core killing it.
                timeout=(config.HERMES_TURN_TIMEOUT + 30 if self.hermes_mode else 120))
            config.dlog(f"turn: brain done answer={answer[:80]!r}")
            trace.event("answer", text=answer)
            await self.emit({"type": "answer", "text": answer})
        except asyncio.TimeoutError:
            config.dlog("turn: brain TIMEOUT")
            trace.event("turn_error", reason="timeout")
            self.stop_speaking()
            await self.emit({"type": "transcript", "role": "assistant",
                             "text": "[timed out — see data/trace.jsonl]"})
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
                await self.emit({"type": "transcript", "role": "assistant",
                                 "text": f"[error: {e}]"})
        finally:
            self.sm.to(State.LISTENING)
            # Hermes keeps its own context, but the panel's session history (and a later
            # switch back to the local brain) live in OUR store — persist the exchange,
            # which the local Brain does itself via history_add_user/assistant.
            if self.hermes_mode and self.session_id is not None:
                self.memory.add_turn(self.session_id, "user", text)
                self.history.append({"role": "user", "content": text})
                if answer:
                    self.memory.add_turn(self.session_id, "assistant", answer)
                    self.history.append({"role": "assistant", "content": answer})
                self._trim()
            self._spawn(self.emit_sessions())   # refresh sidebar (count/order)
            # Remember whether this turn drove the browser (continuation lock next turn, item 12).
            self._last_turn_used_browser = any(str(t).startswith("browser_") for t in self._turn_tools)
            # Learn from EVERY non-trivial turn — including failed / canceled / empty-answer
            # ones (those carry the strongest lesson signal). Snapshot the per-turn state so
            # an overlapping next turn can't clobber it. In Hermes mode, Hermes owns memory.
            if self.memory_on and not self.hermes_mode and self.session_id is not None:
                self._spawn(self._learn_bg(text, answer, list(self._turn_outcomes),
                                           list(self._turn_tools), self.session_id, prior))

    # --- TTS (streamed sentences) --------------------------------------
    def on_assistant_delta(self, text: str):
        """Called on the loop thread as tokens stream in."""
        if self.kill_event and self.kill_event.is_set():
            return   # killed mid-stream: stop feeding the overlay + TTS
        self._spawn(self.emit({"type": "assistant_delta", "text": text}))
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
            import numpy as np
            if stt.available():
                stt.transcribe(np.zeros(16000, dtype="float32"))
        def warm_ocr():
            from core.perception import ocr
            ocr._get_engine()      # RapidOCR init is 1-2s; pay it here, not on first capture
        await asyncio.gather(
            asyncio.to_thread(mic.prewarm),
            asyncio.to_thread(warm_ocr),
            asyncio.to_thread(warm_stt),
            asyncio.to_thread(tts.warm),
            return_exceptions=True,
        )
        # Probes are cached now (warm imported the heavy modules), so this is non-blocking.
        print(f"[core] capabilities: mic={mic.available()} stt={stt.available()} "
              f"tts={tts.available()} brain={self.brain is not None} "
              f"vision_to_brain={self.vision_enabled} vision_helper={config.VISION_MODEL or 'off'}")

    async def _speaking_monitor(self):
        """Mirror the TTS engine's speaking state to the overlay (orb animation)."""
        last = False
        while True:
            cur = tts.is_speaking()
            if cur != last:
                last = cur
                self._speaking = cur
                config.dlog(f"[tts] speaking={cur}")
                await self.emit({"type": "speaking", "on": cur})
            await asyncio.sleep(0.1)

    # --- safety round-trips (awaited by the tool layer) ----------------
    async def request_confirm(self, question: str, danger: bool) -> bool:
        self._confirm_seq += 1
        cid = str(self._confirm_seq)
        fut = self.loop.create_future()
        self._pending_confirms[cid] = fut
        await self.emit({"type": "confirm_request", "id": cid,
                         "question": question, "danger": danger})
        if danger:                            # also speak the prompt (never voice-only, §9)
            tts.speak(question)
        try:
            return await asyncio.wait_for(fut, timeout=120)
        except asyncio.TimeoutError:
            return False
        finally:
            self._pending_confirms.pop(cid, None)

    def _resolve_confirm(self, cid, allow: bool):
        fut = self._pending_confirms.get(cid)
        if fut and not fut.done():
            fut.set_result(allow)

    async def preview(self, desc: str) -> bool:
        """Shadow-mode cancelable countdown. True = proceed, False = canceled."""
        self._cancel_action = asyncio.Event()
        await self.emit({"type": "action", "status": "preview",
                         "desc": desc, "seconds": PREVIEW_SECONDS})
        try:
            await asyncio.wait_for(self._cancel_action.wait(), timeout=PREVIEW_SECONDS)
            await self.emit_action("-", "canceled", desc)
            return False
        except asyncio.TimeoutError:
            return True
        finally:
            self._cancel_action = None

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
