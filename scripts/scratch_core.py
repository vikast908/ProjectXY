"""Private, temporary text-only core for reliability trials. No live desktop or audio."""
import asyncio
from contextlib import asynccontextmanager, ExitStack
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


@asynccontextmanager
async def scratch_core(live=False):
    if "core.config" in sys.modules:
        raise RuntimeError("Launch this harness in a fresh Python process.")
    import websockets
    with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
        env = dict(PROJECTXY_PROFILE=folder, PROJECTXY_WS_PORT="0", PROJECTXY_TRACING="0",
                   PROJECTXY_HERMES="0", PROJECTXY_MEMORY="0", PROJECTXY_VERBOSE_DIAGNOSTICS="0")
        if not live:
            env["OPENROUTER_API_KEY"] = ""
        stack.enter_context(patch.dict(os.environ, env))
        from core.main import App
        from core import config
        from core.state import State
        from core.gateway import ENDPOINT
        from core.brain.loop import Brain

        for name in ("speak", "stop", "chime", "current_engine", "available"):
            stack.enter_context(patch("core.audio.tts." + name, return_value=None))
        stack.enter_context(patch("core.audio.mic.available", return_value=False))
        stack.enter_context(patch("core.audio.stt.available", return_value=False))
        stack.enter_context(patch("core.brain.loop.get_schemas", return_value=[]))
        async def refuse(*args):
            return {"text": "[DENIED: isolated trial]"}
        stack.enter_context(patch("core.brain.loop.dispatch", refuse))
        stack.enter_context(patch("core.audio.stt.gpu_available", return_value=False))
        stack.enter_context(patch("core.audio.stt.current_device", return_value="none"))
        stack.enter_context(patch("core.perception.ocr.gpu_available", return_value=False))
        stack.enter_context(patch("core.perception.ocr.resolve_device", return_value="cpu"))
        app = App()
        stack.callback(app.memory.close)
        app.loop = asyncio.get_running_loop()
        app.kill_event = asyncio.Event()
        app.hermes_mode = app.enable_actions = app.memory_on = False
        app.sm.to(State.LISTENING)
        if live:
            if not config.OPENROUTER_API_KEY:
                raise RuntimeError("Live trials need OPENROUTER_API_KEY.")
            app.brain = Brain(app)
        else:
            class FakeBrain:
                async def run_turn(self, text):
                    app.history_add_user(text)
                    app.on_assistant_delta("offline ")
                    await asyncio.sleep(0)
                    app.history_add_assistant("offline response", [])
                    return "offline response"
            app.brain = FakeBrain()
        async with websockets.serve(app._serve_client, "127.0.0.1", 0, origins=[None]) as server:
            app.gateway.publish(server)
            try:
                yield ENDPOINT
            finally:
                for task in list(app._bg_tasks):
                    task.cancel()
                await asyncio.gather(*app._bg_tasks, return_exceptions=True)
