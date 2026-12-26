"""The agent loop (design.md §4): stream a model round, speak the text, run any
tool calls under the permission layer, feed results back, repeat until the model
stops calling tools."""
from __future__ import annotations

import asyncio
import json

from core import config, trace
from core.actions.permissions import KillSignal
from core.audio import tts
from core.brain import skills
from core.brain.client import make_client, stream_round
from core.brain.tools import dispatch, get_schemas
from core.memory import mind
from core.perception import uia

MAX_ROUNDS = 12
RECITE_AFTER = 4        # from this round on, re-state the goal each round (Manus recitation)
FAIL_BUDGET = 4         # give up honestly after this many failed actions in a turn (don't grind to MAX_ROUNDS)
REDUNDANT_OBSERVE_CAP = 3  # consecutive identical look-only calls (capture_screen/browser_read) with no
                           # action between → stop grinding (the 12x-capture_screen loop seen in the trace)

# For enforced post-condition verification: which tools change the world vs. observe it.
_VERIFY_TOOLS = {"capture_screen", "browser_read"}
_MUTATING_TOOLS = {"click_element", "click_target", "click_at", "type_text", "press_keys",
                   "scroll", "open_app", "run_shell",
                   "browser_click", "browser_type", "browser_key", "browser_open"}


class Brain:
    def __init__(self, app):
        self.app = app
        # Lazy: the OpenAI client is built on the first turn, not here. __init__ runs
        # BEFORE the WS port binds; when tracing is on make_client() pulls in the Langfuse
        # drop-in (OpenTelemetry), and a heavy pre-bind import would delay the bind.
        self.client = None

    async def run_turn(self, user_text: str) -> str:
        """Wrap the turn in one Langfuse trace (no-op when tracing is off): the streamed
        rounds and any tool-time vision calls nest under it via contextvar propagation, and
        the trace carries the user's message in + final answer out, grouped by session."""
        from core import telemetry
        if self.client is None:
            self.client = make_client()
        with telemetry.turn_span("brain-turn", user_text=user_text,
                                 session_id=getattr(self.app, "session_id", None),
                                 tags=["local-brain"]) as span:
            answer = await self._run_turn(user_text)
            telemetry.set_output(span, answer)
            return answer

    async def _run_turn(self, user_text: str) -> str:
        app = self.app
        app.history_add_user(user_text)
        app.active_skills = skills.match(user_text)          # inject task how-to for this turn
        if app.active_skills:
            trace.event("skills", matched=[s["name"] for s in app.active_skills])
        # Recall relevant facts/lessons for this turn (sync, no LLM); reset per-turn learning state.
        app.active_memory_block = mind.recall_block(app.memory, user_text) if app.memory_on else ""
        app._turn_outcomes = []
        app._turn_tools = []
        app._turn_reminders = set()   # action-time lessons already injected this turn (no repeats)
        app._turn_failed_sigs = set() # (tool,args) that already failed this turn — never repeat them
        # One lessons snapshot per turn — lessons don't change mid-turn, and re-reading the
        # table on every tool call was a redundant sync read on the event loop.
        turn_lessons = app.memory.get_lessons() if app.memory_on else []
        if app.active_memory_block:
            trace.event("memory_recall", chars=len(app.active_memory_block))

        # Entry routing (item 12): if a browser is already in front, steer straight to the
        # browser tools; and if the previous turn drove the browser, stay in browser context
        # from the start so desktop input can't leak into the page (the turn-11 bug).
        steer = ""
        media_task = any(s.get("name") == "Media & volume" for s in (app.active_skills or []))
        if app.enable_actions:
            try:
                fg_browser = uia.foreground_is_browser()
            except Exception:
                fg_browser = False
            if fg_browser:
                steer = ("A web browser is in the foreground. To see or act on the page use "
                         "browser_read / browser_click / browser_type — capture_screen only shows "
                         "the browser's frame, not the page content.")
                if getattr(app, "_last_turn_used_browser", False):
                    # Continuation steer (item 12) — NOT a hard lock. Hard-locking here made an
                    # unrelated follow-up turn (a plain file delete) inherit the browser context
                    # and lose even run_shell (e2e 2026-07-06 turn 125: stuck-bail at round 0).
                    # The hard lock arms only when a mutating browser tool actually runs THIS
                    # turn (tools._dispatch_browser); keystroke-leak protection is independent —
                    # _DESKTOP_INPUT stays blocked while a browser is foreground (tools._dispatch).
                    steer += (" Your previous turn drove the browser: if this request continues "
                              "that web task, stay with browser_* tools. If it is a NEW desktop "
                              "or file task, use the right desktop tool (e.g. run_shell) directly.")
            # Media control was demonstrably a case where the budget model ignored the matched
            # skill and wandered through capture_screen/browser_* (a separate automation Chrome)
            # instead of pressing one media key. Raise the salience with a per-round steer.
            if media_task:
                steer = (steer + " " if steer else "") + (
                    "This is a media-control request. If a video or song is already playing/on "
                    "screen, control it with a MEDIA KEY (press_keys 'playpause' / 'volumeup' / "
                    "'nexttrack') — media keys hit the foreground player directly. Your browser_* "
                    "tools may drive a DIFFERENT automation browser, so do NOT use them (or "
                    "capture_screen) to control what's already on screen; only use the browser to "
                    "CHOOSE new content when nothing suitable is open.")

        tools = get_schemas(app.enable_actions)
        if not app.memory_on:
            tools = [tool for tool in tools if tool["function"]["name"] not in {"remember", "recall"}]
        final_text = ""
        had_failure = False       # a failed tool → think harder on subsequent rounds
        mutated_unverified = False # a world-changing action happened with no observation since
        forced_verify = False     # we've already forced one verify this turn (don't loop on it)
        fail_count = 0            # total failed actions this turn → early bail (item: anti-loop)
        observe_streak = 0        # consecutive identical look-only calls with no action between them
        last_observe_sig = None

        for i in range(MAX_ROUNDS):
            if app.kill_event.is_set():
                raise KillSignal()

            messages = app.build_messages()
            if steer:
                messages.append({"role": "system", "content": steer})
            if i >= RECITE_AFTER:      # recitation: keep the goal in recent attention (anti-drift)
                messages.append({"role": "system", "content":
                    f"(You are several steps in.) The user's request was: \"{user_text}\". "
                    "State in one clause what remains, then take the single next action and verify "
                    "it. Do not repeat a step that already failed."})
            # Adaptive effort: stay at the snappy base tier while things work; escalate
            # only when a tool failed or the task is dragging (round >= 5) — deep
            # reasoning costs ~2s/round, so the happy path shouldn't pay it.
            effort = (config.ACTION_REASONING_EFFORT
                      if (app.enable_actions and (had_failure or i >= 5))
                      else config.REASONING_EFFORT)
            config.dlog(f"brain round {i}: calling model (messages={len(messages)}, effort={effort})")
            trace.event("round_request", i=i, messages=len(messages), effort=effort)
            result = await asyncio.to_thread(
                stream_round, self.client, messages, tools,
                lambda text, turn=app.turn_id: app.loop.call_soon_threadsafe(
                    app.on_assistant_delta, text, turn), effort
            )
            config.dlog(f"brain round {i}: text={len(result.text)}c "
                        f"tools={[tc.name for tc in result.tool_calls]} finish={result.finish_reason}")
            trace.event("round_response", i=i, text=result.text, finish=result.finish_reason,
                        tools=[{"name": tc.name, "args": tc.args} for tc in result.tool_calls])
            app.history_add_assistant(result.text, result.tool_calls)
            if result.text:
                final_text = result.text

            if not result.tool_calls:
                # Enforced post-condition (item 11): don't let the model declare success right
                # after a world-changing action without confirming it worked.
                if mutated_unverified and not forced_verify:
                    forced_verify = True
                    trace.event("verify_forced")
                    app.history.append({"role": "system", "content":
                        "Before you finish: you performed an action but haven't confirmed the "
                        "result. Call capture_screen (or browser_read for a web page) to verify it "
                        "actually worked, then either confirm truthfully or fix it. Never claim "
                        "success you haven't observed."})
                    continue
                await app.finish_speaking()
                return final_text

            # Speak the narration ("Let me take a look") NOW, while the tools run —
            # otherwise a punctuation-less fragment sits silent in the sentence buffer
            # through a multi-second capture and gets glued onto the next round's text.
            await app.finish_speaking()

            for tc in result.tool_calls:
                if app.kill_event.is_set():
                    raise KillSignal()
                config.dlog(f"dispatch {tc.name} args={tc.args}")
                sig = f"{tc.name}:{json.dumps(tc.args, sort_keys=True, ensure_ascii=False)}"
                if sig in app._turn_failed_sigs:
                    # Don't re-run a call that already failed identically this turn (the
                    # "click #12 twice" loop). Force a different approach.
                    out = {"text": f"[you already tried {tc.name} with these exact arguments and it "
                                   f"failed — do NOT repeat it. Re-read first (indices change), use a "
                                   f"different tool (e.g. a media key for playback), or stop and ask]"}
                    trace.event("repeat_blocked", tool=tc.name)
                else:
                    out = await dispatch(app, tc.name, tc.args)
                config.dlog(f"dispatch {tc.name} -> {len(out['text'])}c")
                ok = not out["text"].startswith("[")   # markers ([ERROR/[DENIED/[blocked/[could not…) = failure
                if not ok:
                    had_failure = True
                    fail_count += 1
                    app._turn_failed_sigs.add(sig)     # never repeat this exact failed call
                if tc.name in _VERIFY_TOOLS:
                    if ok:
                        mutated_unverified = False      # a SUCCESSFUL observation → verified
                    # (a failed/blocked read proved nothing — the verify debt stands)
                    if sig == last_observe_sig:         # same look as last time, nothing done between
                        observe_streak += 1
                    else:
                        observe_streak, last_observe_sig = 1, sig
                else:
                    if tc.name in _MUTATING_TOOLS and not out["text"].startswith(
                            ("[blocked", "[DENIED", "[you already tried")):
                        # Guard-blocked / denied / repeat-blocked calls never executed, so they
                        # don't change the world and must not create a verify debt (that debt made
                        # the loop demand verification of an action that never happened).
                        mutated_unverified = True        # changed the world → owe a verification
                    observe_streak, last_observe_sig = 0, None  # any other tool breaks the look-loop
                app._turn_outcomes.append({"tool": tc.name, "ok": ok, "result": out["text"]})
                app._turn_tools.append(tc.name)
                # Inject a relevant past lesson right when acting with this tool (design §12).
                # Appended AFTER the real result so the failure marker check above is unaffected.
                model_text = out["text"]
                if app.memory_on:
                    reminder = mind.lessons_for_action(app.memory, tc.name, str(tc.args),
                                                       lessons=turn_lessons)
                    if reminder and reminder not in app._turn_reminders:
                        app._turn_reminders.add(reminder)
                        trace.event("lesson_injected", tool=tc.name)
                        model_text = f"{model_text}\n\n[{reminder}]"
                # Anti-loop: the model keeps re-observing the SAME view without acting (the
                # 12x-capture_screen pathology in the trace). Tell it plainly to act; the
                # post-loop bail below stops the turn once the streak hits the cap.
                if observe_streak >= 2:
                    trace.event("observe_loop", tool=tc.name, streak=observe_streak)
                    model_text += (
                        f"\n\n[You've observed this exact view {observe_streak} times with no action "
                        "in between — it hasn't changed. Stop looking and take ONE concrete action now "
                        "(for on-screen playback use a media key, e.g. press_keys 'playpause'; else "
                        "click/type, or say what's blocking you). Do NOT capture_screen or browser_read "
                        "again before acting.]")
                app.history_add_tool_result(tc.id, model_text, out.get("image_b64"))

            app.prune_history()  # drop stale screenshots (design §4)

            # Give up honestly instead of grinding to MAX_ROUNDS once clearly stuck — either from
            # repeated failures or from re-observing the same view without ever acting.
            if fail_count >= FAIL_BUDGET or observe_streak >= REDUNDANT_OBSERVE_CAP:
                await app.finish_speaking()
                looping = observe_streak >= REDUNDANT_OBSERVE_CAP and fail_count < FAIL_BUDGET
                trace.event("stuck_bail", fails=fail_count, observe_streak=observe_streak)
                app._turn_outcomes.append({"tool": "-", "ok": False,
                    "result": ("[stuck: kept observing without acting]" if looping
                               else "[stuck: too many failed actions this turn]")})
                addendum = ("I keep looking without making progress — want to guide me, or should I "
                            "try another way?" if looping else
                            "I'm stuck — that approach isn't working. Want to guide me, or should I "
                            "try a different way?")
                if not app.kill_event.is_set():
                    tts.speak(addendum)
                return (final_text + " " if final_text else "") + addendum

        # Ran out of rounds (item 13): be honest instead of returning stale narration, and
        # record a synthetic failure so the learning loop writes a "plan tighter" lesson.
        await app.finish_speaking()
        trace.event("max_rounds", tools=list(app._turn_tools))
        app._turn_outcomes.append({"tool": "-", "ok": False,
                                   "result": "[max_rounds: task not completed within the step budget]"})
        addendum = "I couldn't fully finish that within my step budget — want me to keep going?"
        if not app.kill_event.is_set():
            tts.speak(addendum)
        return (final_text + " " if final_text else "") + addendum

    def _on_delta(self, text: str) -> None:
        # Called from the worker thread running stream_round; hop to the loop.
        self.app.loop.call_soon_threadsafe(self.app.on_assistant_delta, text)
