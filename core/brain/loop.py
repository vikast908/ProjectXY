"""The agent loop (design.md §4): stream a model round, speak the text, run any
tool calls under the permission layer, feed results back, repeat until the model
stops calling tools."""
from __future__ import annotations

import asyncio

from core import config, trace
from core.actions.permissions import KillSignal
from core.brain import skills
from core.brain.client import make_client, stream_round
from core.brain.tools import dispatch, get_schemas
from core.memory import mind

MAX_ROUNDS = 12


class Brain:
    def __init__(self, app):
        self.app = app
        self.client = make_client()

    async def run_turn(self, user_text: str) -> str:
        app = self.app
        app.history_add_user(user_text)
        app.active_skills = skills.match(user_text)          # inject task how-to for this turn
        if app.active_skills:
            trace.event("skills", matched=[s["name"] for s in app.active_skills])
        # Recall relevant facts/lessons for this turn (sync, no LLM); reset per-turn learning state.
        app.active_memory_block = mind.recall_block(app.memory, user_text) if app.memory_on else ""
        app._turn_outcomes = []
        app._turn_tools = []
        if app.active_memory_block:
            trace.event("memory_recall", chars=len(app.active_memory_block))
        tools = get_schemas(app.enable_actions)
        final_text = ""
        had_failure = False   # a failed tool → think harder on subsequent rounds

        for i in range(MAX_ROUNDS):
            if app.kill_event.is_set():
                raise KillSignal()

            messages = app.build_messages()
            # Adaptive effort: stay at the snappy base tier while things work; escalate
            # only when a tool failed or the task is dragging (round >= 5) — deep
            # reasoning costs ~2s/round, so the happy path shouldn't pay it.
            effort = (config.ACTION_REASONING_EFFORT
                      if (app.enable_actions and (had_failure or i >= 5))
                      else config.REASONING_EFFORT)
            config.dlog(f"brain round {i}: calling model (messages={len(messages)}, effort={effort})")
            trace.event("round_request", i=i, messages=len(messages), effort=effort)
            result = await asyncio.to_thread(
                stream_round, self.client, messages, tools, self._on_delta, effort
            )
            config.dlog(f"brain round {i}: text={len(result.text)}c "
                        f"tools={[tc.name for tc in result.tool_calls]} finish={result.finish_reason}")
            trace.event("round_response", i=i, text=result.text, finish=result.finish_reason,
                        tools=[{"name": tc.name, "args": tc.args} for tc in result.tool_calls])
            app.history_add_assistant(result.text, result.tool_calls)
            if result.text:
                final_text = result.text

            if not result.tool_calls:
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
                out = await dispatch(app, tc.name, tc.args)
                config.dlog(f"dispatch {tc.name} -> {len(out['text'])}c")
                ok = not out["text"].startswith("[")   # markers ([ERROR/[DENIED/[blocked/[could not…) = failure
                if not ok:
                    had_failure = True
                app._turn_outcomes.append({"tool": tc.name, "ok": ok, "result": out["text"]})
                app._turn_tools.append(tc.name)
                app.history_add_tool_result(tc.id, out["text"], out.get("image_b64"))

            app.prune_history()  # drop stale screenshots (design §4)

        await app.finish_speaking()
        return final_text

    def _on_delta(self, text: str) -> None:
        # Called from the worker thread running stream_round; hop to the loop.
        self.app.loop.call_soon_threadsafe(self.app.on_assistant_delta, text)
