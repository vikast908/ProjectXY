"""Offline regression suite. Configure scratch paths before importing the core."""
import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

ROOT = TemporaryDirectory()
unittest.addModuleCleanup(ROOT.cleanup)
os.environ.update(PROJECTXY_PROFILE=ROOT.name, PROJECTXY_TRACING="0",
                  PROJECTXY_WS_PORT="0", OPENROUTER_API_KEY="", PROJECTXY_HERMES="0")
from core import config, trace
from core.main import App
from core.state import State


class Controls(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.assertEqual(config.PROFILE, Path(ROOT.name).resolve())
        self.enterContext(patch("core.main.tts.current_engine", return_value="none"))
        self.enterContext(patch("core.main.tts.stop"))
        self.enterContext(patch("core.main.tts.chime"))
        self.enterContext(patch("core.main.tts.speak"))
        self.enterContext(patch("core.perception.ocr.gpu_available", return_value=False))
        self.enterContext(patch("core.perception.ocr.resolve_device", return_value="cpu"))
        self.enterContext(patch("core.audio.stt.gpu_available", return_value=False))
        self.enterContext(patch("core.audio.stt.current_device", return_value="cloud"))
        self.app = app = App()
        self.addCleanup(app.memory.conn.close)
        app.loop = asyncio.get_running_loop()
        app.kill_event = asyncio.Event()
        app.sm.to(State.LISTENING)
        app.emit = AsyncMock()

    async def test_scratch_storage(self):
        self.assertFalse(config.tracing_enabled())
        self.assertEqual(config.WS_PORT, 0)
        for path in [config.DB_PATH, trace._PATH, config.SKILLS_DIR]:
            self.assertTrue(path.is_relative_to(config.PROFILE))

    async def test_held_audio_cannot_restart_after_stop_pause_or_mute(self):
        app = self.app
        app._start_turn = AsyncMock()
        for action in (app.on_kill, app.on_pause, app._stop_listening):
            with self.subTest(action=action.__name__):
                app.open_mic = True
                app._pending_audio = [1]
                app._pending_text = "old"
                with patch.object(config, "VAD_CONTINUE_MS", 1):
                    app._schedule_pending_finalize()
                await action()
                await asyncio.sleep(0.02)
                app._start_turn.assert_not_called()
                self.assertIsNone(app._pending_audio)
                self.assertIsNone(app._pending_timer)
                await app.on_resume()
        await app.on_text("fresh")
        await app._turn_task
        app._start_turn.assert_awaited_once_with("fresh", source="text")


    async def test_cloud_mic_consent_precedes_capture(self):
        with patch("core.main.stt.is_cloud", return_value=True), patch("core.main.mic.available") as probe:
            self.app.cloud_consent = None
            await self.app.on_listen_toggle()
            probe.assert_not_called()
            self.assertFalse(self.app.open_mic)
            self.assertEqual(self.app.emit.call_args.args[0]["type"], "cloud_consent")

    async def test_scoped_decisions(self):
        app = self.app
        app.clients.add(object())
        first = asyncio.create_task(app.request_confirm("First", True))
        await asyncio.sleep(0)
        old = app.decision["id"]
        app._resolve_confirm(old, False)
        self.assertFalse(await first)
        second = asyncio.create_task(app.request_confirm("Second", True))
        await asyncio.sleep(0)
        app._resolve_confirm(old, True)
        self.assertFalse(second.done())
        app._deny_pending()
        self.assertFalse(await second)
        self.assertIsNone(app.decision)

    async def test_preview_requires_visible_ack_and_can_cancel(self):
        app = self.app
        app.clients.add(object())
        app.enable_actions = True
        with patch("core.main.PREVIEW_SECONDS", 0.01):
            task = asyncio.create_task(app.preview("click"))
            await asyncio.sleep(0.03)
            self.assertFalse(task.done())
            await app._handle_msg({"type": "cancel_action", "id": app.decision["id"]})
            self.assertFalse(await task)
            task = asyncio.create_task(app.preview("click"))
            await asyncio.sleep(0)
            await app._handle_msg({"type": "preview_visible", "id": app.decision["id"]})
            self.assertTrue(await task)

    async def test_policy_at_dispatch(self):
        from core.brain.tools import dispatch
        from core.actions.permissions import guarded
        app = self.app
        app.enable_actions = app.memory_on = False
        for name in ("clipboard_set", "browser_open", "run_shell", "remember", "recall"):
            self.assertIn("DENIED", (await dispatch(app, name, {}))["text"])
        app.enable_actions = True
        app.permission_mode = "ask"
        app.request_confirm = AsyncMock(return_value=False)
        result = await guarded(app, "run_shell", {}, lambda: self.fail("Must not run"))
        self.assertIn("DENIED", result)
        app.request_confirm.assert_awaited_once()

    async def test_stale_turn_and_session_changes(self):
        app = self.app
        app.turn_id = 12
        app.on_assistant_delta("stale", 11)
        self.assertEqual(app.partial_answer, "")
        app._turn_task = asyncio.current_task()
        for kind in ("clear_history", "resume_session", "set_hermes"):
            with self.assertRaises(ValueError):
                await app._handle_msg({"type": kind, "id": 2, "on": True})

    async def test_no_sensitive_diagnostics(self):
        with patch.object(config, "VERBOSE_DIAGNOSTICS", False):
            trace.event("stt", transcript="hidden-words", args={"password": "hidden-words"})
            self.assertNotIn("hidden-words", trace._PATH.read_text(encoding="utf8"))
            self.app.memory.log_action("type_text", "hidden-words", "done", "hidden-words")
            row = self.app.memory.conn.execute("SELECT args,result FROM actions ORDER BY id DESC").fetchone()
            self.assertEqual(tuple(row), ("{}", ""))

    async def test_deduplicate_requests(self):
        app = self.app
        app._handle_msg = AsyncMock()
        app._send = AsyncMock()
        for _ in range(2):
            await app.gateway.dispatch(app, None, {"type": "text", "requestId": self.id()})
        app._handle_msg.assert_awaited_once()
        self.assertEqual(app._send.await_count, 2)

    async def test_handshake_blocks_history(self):
        import websockets
        import json
        app = self.app
        async with websockets.serve(app._serve_client, "127.0.0.1", 0, origins=[None]) as server:
            uri = "ws://127.0.0.1:" + str(server.sockets[0].getsockname()[1])
            async with websockets.connect(uri) as ws:
                await ws.send(json.dumps({"type": "hello", "version": 1, "token": "wrong"}))
                with self.assertRaises(websockets.ConnectionClosedError):
                    await ws.recv()
            self.assertFalse(app.clients)

    async def test_failed_preference_save_rolls_back_and_resyncs(self):
        app = self.app
        app.enable_actions = False
        app.saved_preferences = dict(app.saved_preferences, actions=False)
        emitted = []
        sent = []
        async def emit(msg):
            emitted.append(msg)
        async def send(_ws, msg):
            sent.append(msg)
        app.emit = emit
        app._send = send
        with patch("core.config.save_json", side_effect=OSError("disk full")):
            await app.gateway.dispatch(app, object(), {"type": "set_actions", "on": True, "requestId": "pref-1"})
        self.assertFalse(app.enable_actions)
        self.assertEqual(sent[-1]["ok"], False)
        self.assertTrue(any(m.get("type") == "config" and m.get("actions") is False for m in emitted))

    async def test_action_ids_are_distinct_and_consistent_on_cancel(self):
        app = self.app
        app.enable_actions = True
        app.shadow_mode = False
        app.turn_id = "turn-42"
        app.action_seq = 0
        app.kill_event = asyncio.Event()
        events = []
        async def emit(msg):
            events.append(msg)
        app.emit = emit
        from core.actions import permissions
        await permissions.guarded(app, "open_app", {"name": "a"}, lambda: "ok")
        await permissions.guarded(app, "open_app", {"name": "b"}, lambda: "ok")
        ids = [e["actionId"] for e in events if e.get("type") == "action"]
        self.assertEqual(ids, ["turn-42-1", "turn-42-1", "turn-42-2", "turn-42-2"])
        events.clear()
        import threading
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        release = threading.Event()
        self.addCleanup(release.set)
        def blocking():
            loop.call_soon_threadsafe(started.set)
            release.wait(timeout=2)
            return "late"
        task = asyncio.create_task(permissions.guarded(app, "open_app", {"name": "c"}, blocking))
        await asyncio.wait_for(started.wait(), timeout=2)
        task.cancel()
        try:
            with self.assertRaises(asyncio.CancelledError):
                await task
        finally:
            release.set()
        self.assertEqual([e["status"] for e in events], ["running", "unknown"])
        self.assertEqual(events[0]["actionId"], events[1]["actionId"])
        self.assertEqual(events[0]["actionId"], "turn-42-3")

    async def test_browser_cancel_emits_unknown_with_matching_action_id(self):
        app = self.app
        app.enable_actions = True
        app.shadow_mode = False
        app.turn_id = "turn-7"
        app.action_seq = 1
        app.kill_event = asyncio.Event()
        events = []
        async def emit(msg):
            events.append(msg)
        app.emit = emit
        from core.brain import tools
        started = asyncio.Event()
        async def fake_browser_call(_name, _args):
            started.set()
            await asyncio.sleep(5)
            return "ok"
        with patch.object(tools.browser, "available", return_value=True), \
             patch.object(tools, "_browser_call", side_effect=fake_browser_call):
            task = asyncio.create_task(tools._dispatch_browser(app, "browser_click", {"index": 1}))
            await asyncio.wait_for(started.wait(), timeout=2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual([e["status"] for e in events], ["running", "unknown"])
        self.assertEqual(events[0]["actionId"], "turn-7-1")
        self.assertEqual(events[1]["actionId"], "turn-7-1")

    async def test_hermes_ignores_stale_chunks_and_maps_tool_ids(self):
        app = self.app
        app.turn_id = "turn-new"
        app.action_seq = 0
        app.kill_event = asyncio.Event()
        deltas = []
        actions = []
        app.on_assistant_delta = lambda text, turn_id=None: (
            None if (turn_id is not None and turn_id != app.turn_id) else deltas.append(text)
        )
        async def emit(msg):
            if msg.get("type") == "action":
                actions.append(msg)
        app.emit = emit
        app._spawn = lambda coro: asyncio.create_task(coro)
        from core.brain.hermes_acp import HermesBrain
        brain = HermesBrain(app)
        brain._turn_id = "turn-old"
        brain._on_update({"sessionUpdate": "agent_message_chunk", "content": {"text": "stale"}})
        brain._turn_id = "turn-new"
        brain._tool_ids = {}
        brain._on_update({"sessionUpdate": "agent_message_chunk", "content": {"text": "fresh"}})
        brain._on_update({"sessionUpdate": "tool_call", "toolCallId": "tc-1", "title": "first", "status": "running"})
        brain._on_update({"sessionUpdate": "tool_call", "toolCallId": "tc-2", "title": "second", "status": "running"})
        brain._on_update({"sessionUpdate": "tool_call_update", "toolCallId": "tc-1", "title": "first", "status": "completed"})
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.assertEqual(deltas, ["fresh"])
        self.assertEqual([a["actionId"] for a in actions], ["turn-new-1", "turn-new-2", "turn-new-1"])
        self.assertEqual([a["status"] for a in actions], ["running", "running", "completed"])

    async def test_kill_does_not_unpause(self):
        app = self.app
        app.sm.to(State.PAUSED)
        await app.on_kill()
        self.assertEqual(app.sm.state, State.PAUSED)

    async def test_ptt_release_without_start_does_not_reprompt_consent(self):
        app = self.app
        app.cloud_consent = None
        events = []
        async def emit(msg):
            events.append(msg)
        app.emit = emit
        with patch("core.main.stt.is_cloud", return_value=True):
            await app.on_ptt(False)
        self.assertEqual(events, [])
        self.assertFalse(app._ptt_active)

    async def test_preview_fails_closed_if_last_client_disconnects(self):
        app = self.app
        app.enable_actions = True
        app.clients.add(object())
        app.kill_event = asyncio.Event()
        events = []
        async def emit(msg):
            events.append(msg)
            if msg.get("status") == "preview":
                app._preview_visible.set()
                app.clients.clear()
        app.emit = emit
        with patch("core.main.PREVIEW_SECONDS", 0.05):
            ok = await app.preview("Click submit")
        self.assertFalse(ok)
        self.assertEqual(events[-1]["type"], "decision_closed")

    async def test_start_turn_stale_finally_does_not_clobber_new_turn(self):
        app = self.app
        app.memory_on = False
        app.hermes_mode = False
        app.kill_event = asyncio.Event()
        started = asyncio.Event()
        class SlowBrain:
            async def run_turn(self, _text):
                started.set()
                await asyncio.sleep(5)
                return "old"
        app.brain = SlowBrain()
        old = asyncio.create_task(app._start_turn("first", source="text"))
        await asyncio.wait_for(started.wait(), timeout=2)
        app.turn_id = 999
        app.partial_answer = "fresh partial"
        app.sm.to(State.ACTIVE)
        old.cancel()
        await old
        self.assertEqual(app.turn_id, 999)
        self.assertEqual(app.partial_answer, "fresh partial")
        self.assertEqual(app.sm.state, State.ACTIVE)

    async def test_fts_search_handles_reserved_words_and_special_chars(self):
        store = self.app.memory
        sid = store.start_session("Search edge cases")
        store.add_turn(sid, "user", "Compare foo-bar with C++ (test) NOT OR AND NEAR")
        for q in ("OR", "NOT", "AND", "NEAR", "C++ (test)", "foo-bar", '"quoted"'):
            hits = store.search_turns(q, limit=5)
            self.assertTrue(len(hits) >= 1 or q == '"quoted"', f"unexpected empty for {q}")

    async def test_clear_history_and_delete_session_emit_null_session_id(self):
        app = self.app
        app.memory_on = False
        sid = app.memory.start_session("Temp")
        app.session_id = sid
        events = []
        async def emit(msg):
            events.append(msg)
        app.emit = emit
        await app._handle_msg({"type": "clear_history"})
        self.assertTrue(any(e == {"type": "history", "sessionId": None, "turns": []} for e in events))
        events.clear()
        app.session_id = sid
        await app._handle_msg({"type": "delete_session", "id": sid})
        self.assertTrue(any(e == {"type": "history", "sessionId": None, "turns": []} for e in events))

    async def test_memory_off_blocks_explicit_tools(self):
        from core.brain import tools
        app = self.app
        app.memory_on = False
        out1 = await tools.dispatch(app, "remember", {"kind": "user", "text": "secret"})
        out2 = await tools.dispatch(app, "recall", {"query": "secret"})
        self.assertIn("DENIED", out1["text"])
        self.assertIn("DENIED", out2["text"])

    async def test_gateway_dedupes_and_rejects_oversized_request_id(self):
        app = self.app
        app.memory_on = False
        calls = 0
        sent = []
        async def fake_handle(_msg, _ws):
            nonlocal calls
            calls += 1
        async def send(_ws, msg):
            sent.append(msg)
        app._handle_msg = fake_handle
        app._send = send
        await app.gateway.dispatch(app, object(), {"type": "get_config", "requestId": "dup-1"})
        await app.gateway.dispatch(app, object(), {"type": "get_config", "requestId": "dup-1"})
        self.assertEqual(calls, 1)
        self.assertEqual(len(sent), 2)
        self.assertTrue(sent[0]["ok"] and sent[1]["ok"])
        await app.gateway.dispatch(app, object(), {"type": "get_config", "requestId": "x" * 81})
        self.assertEqual(calls, 1)

    async def test_confirm_from_audio_ignores_stale_epoch(self):
        app = self.app
        fut = asyncio.get_running_loop().create_future()
        app._pending_confirms["c1"] = fut
        events = []
        async def emit(msg):
            events.append(msg)
        app.emit = emit
        def fake_transcribe(_samples):
            app._audio_epoch += 1
            return "yes"
        with patch("core.main.tts.busy", return_value=False), \
             patch("core.main.stt.transcribe", side_effect=fake_transcribe):
            await app._confirm_from_audio([0.1, 0.2], "c1")
        self.assertFalse(fut.done())
        self.assertEqual(events, [])

    async def test_on_mic_level_skips_when_no_clients(self):
        app = self.app
        app.clients.clear()
        called = False
        def spy(_coro):
            nonlocal called
            called = True
        app._spawn = spy
        app._on_mic_level(0.5)
        await asyncio.sleep(0)
        self.assertFalse(called)

    async def test_cloud_consent_gate_blocks_open_mic(self):
        app = self.app
        app.cloud_consent = None
        events = []
        async def emit(msg):
            events.append(msg)
        app.emit = emit
        with patch("core.main.stt.is_cloud", return_value=True), \
             patch("core.main.mic.ContinuousListener") as listener_cls:
            await app.on_listen_toggle()
        listener_cls.assert_not_called()
        self.assertFalse(app.open_mic)
        self.assertEqual(events[0]["type"], "cloud_consent")

    async def test_health_probe_gets_no_user_data(self):
        import json
        import websockets
        from core.gateway import VERSION
        app = self.app
        async with websockets.serve(app._serve_client, "127.0.0.1", 0, origins=[None]) as server:
            port = server.sockets[0].getsockname()[1]
            async with websockets.connect(f"ws://127.0.0.1:{port}") as ws:
                await ws.send(json.dumps({"type": "hello", "version": VERSION,
                                          "token": app.gateway.token, "health": True}))
                welcome = json.loads(await asyncio.wait_for(ws.recv(), 2))
                self.assertEqual(welcome["type"], "welcome")
                self.assertEqual(welcome["instance"], app.gateway.instance)
                self.assertFalse(app.clients)
                with self.assertRaises(websockets.ConnectionClosedOK):
                    await asyncio.wait_for(ws.recv(), 2)
