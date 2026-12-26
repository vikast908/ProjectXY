"""Headless UI regression tests with a fake preload bridge and an ephemeral browser."""
from pathlib import Path
import unittest
from playwright.sync_api import sync_playwright

PANEL = Path(__file__).resolve().parents[1] / "overlay" / "app.html"


class Panel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        cls.browser = cls.pw.chromium.launch(channel="chrome", headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = page = self.browser.new_page(viewport={"width": 980, "height": 680})
        self.addCleanup(page.close)
        self.errors = []
        page.on("pageerror", lambda exc: self.errors.append(str(exc)))
        page.set_default_timeout(2500)
        page.add_init_script("""
            window.sent = [];
            window.overlay = { setClickThrough: () => {}, orbDrag: () => {}, orbDragEnd: () => {}, subscribe: fn => window.receive = fn,
              command: msg => sent.push(msg), onOrbVisible: () => {}, showApp: () => {} };
        """)
        page.goto(PANEL.as_uri())
        self.assertFalse(self.errors)
        self.event("connection", online=True)

    def tearDown(self):
        self.assertFalse(self.errors)

    def event(self, kind, **data):
        self.page.evaluate("msg => receive(msg)", dict(type=kind, **data))

    def test_draft_and_ack(self):
        box = self.page.locator("#typebox")
        box.fill("first")
        box.press("Shift+Enter")
        box.press("End")
        box.press("Enter")
        self.assertTrue(box.input_value())
        req = self.page.evaluate("sent.at(-1)")
        self.assertEqual(req["type"], "text")
        self.event("ack", requestId=req["requestId"], ok=True)
        self.assertEqual(box.input_value(), "")
        self.event("connection", online=False)
        box.fill("retry")
        box.press("Enter")
        self.assertEqual(box.input_value(), "retry")

    def test_read_only_and_final_only(self):
        self.event("ready")
        self.assertTrue(self.page.locator("#empty").is_visible())
        self.event("answer", text="Only final")
        self.assertEqual(self.page.locator(".msg-text").inner_text(), "Only final")
        self.event("session_detail", id=42, turns=[])
        self.assertTrue(self.page.locator("#typebox").is_disabled())
        self.event("history", turns=[])
        self.assertTrue(self.page.locator("#viewbanner").is_visible())
        self.page.locator("#closeview").click()
        self.event("history", turns=[])
        self.assertTrue(self.page.locator("#typebox").is_enabled())

    def test_decisions(self):
        self.event("confirm_request", id="a", question="Proceed?", danger=True)
        self.assertEqual(self.page.evaluate("document.activeElement.id"), "confirm-deny")
        self.event("decision_closed", id="older")
        self.assertTrue(self.page.locator("#confirm").is_visible())
        self.event("decision_closed", id="a")
        self.assertTrue(self.page.locator("#confirm").is_hidden())
        self.event("action", id="b", status="preview", seconds=3, desc="Click")
        self.page.wait_for_function("sent.some(m => m.type === 'preview_visible')")
        self.page.locator("#cancel-step").click()
        self.assertEqual(self.page.evaluate("sent.at(-1).id"), "b")

    def test_cloud_consent_cancel(self):
        self.event("cloud_consent", model="test")
        self.page.keyboard.press("Escape")
        self.assertTrue(self.page.locator("#confirm").is_hidden())
        self.assertEqual(self.page.evaluate("sent.length"), 0)


    def test_compact_settings_and_readiness(self):
        page = self.page
        page.set_viewport_size({"width": 680, "height": 480})
        page.emulate_media(reduced_motion="reduce")
        self.event("config", model="demo", actions=False, stt_effective="cloud",
                   tts_backend="openrouter", tts_preference="openrouter")
        self.assertIn("Cloud input", page.locator("#route").inner_text())
        page.locator("#gear").click()
        self.assertTrue(page.locator("#settings").is_visible())
        page.keyboard.press("Escape")
        self.assertEqual(page.evaluate("document.activeElement.id"), "typebox")

    def test_orb_states_and_drag(self):
        page = self.page
        page.set_viewport_size({"width": 150, "height": 150})
        page.emulate_media(reduced_motion="reduce")
        page.add_init_script("""window.overlay = {
          subscribe: fn => window.receive = fn, command: msg => sent.push(msg),
          orbDrag: () => {}, orbDragEnd: () => {}, setClickThrough: () => {},
          toggleApp: () => {} };""")
        page.goto(PANEL.with_name("orb.html").as_uri())
        self.assertFalse(self.errors)
        self.event("connection", online=True)
        self.event("recording", on=True)
        self.assertEqual(page.locator("body").get_attribute("data-mode"), "mic")
        for design in ("plasma","aurora","halo","pulse","constellation","vortex","ripple",
                       "flame","crystal","hologram","nova","hud","molten","singularity"):
            self.event("orb", value=design)
            self.assertEqual(page.evaluate("gl.getError()"), 0)
        self.event("action", status="preview")
        self.assertEqual(page.locator("body").get_attribute("data-mode"), "decision")
        page.mouse.move(65, 65)
        page.mouse.down()
        page.mouse.move(105, 75)
        page.mouse.up()
        self.assertEqual(page.evaluate("sent.length"), 0)
        page.mouse.click(70, 75)
        self.assertEqual(page.evaluate("sent.length"), 1)

    def test_sidebar_preserves_focus_and_history_syncs_session_id(self):
        sessions = [{"id": i, "title": f"Chat {i}", "last_ts": 1700000000 + i, "count": 1} for i in range(1, 5)]
        self.event("sessions", list=sessions, active=1)
        self.page.locator('.sess[data-session-id="2"]').focus()
        self.event("sessions", list=sessions, active=1)
        self.assertEqual(self.page.evaluate("document.activeElement?.dataset?.sessionId"), "2")
        self.event("history", sessionId=3, turns=[{"id": 10, "role": "user", "text": "hi", "ts": 1700000000}])
        self.page.locator("#typebox").fill("follow up")
        self.page.locator("#sendbtn").click()
        self.assertEqual(self.page.evaluate("sent.at(-1).sessionId"), 3)

    def test_stop_enabled_during_preview_and_disconnected_focus_fallback(self):
        self.event("action", status="preview", id="p1", desc="Click button", seconds=3)
        self.assertFalse(self.page.locator("#interrupt").is_disabled())
        self.event("decision_closed", id="p1")
        self.assertTrue(self.page.locator("#interrupt").is_disabled())

    def test_settings_scroll_spy_tracks_visible_section(self):
        self.page.set_viewport_size({"width": 980, "height": 680})
        self.page.locator("#gear").click()
        self.page.evaluate("""() => {
          const sc = document.querySelector('#settings .page-scroll');
          const sec = document.getElementById('sec-system');
          sc.scrollTop = sec.offsetTop;
          sc.dispatchEvent(new Event('scroll'));
        }""")
        self.assertEqual(self.page.locator(".snav.active").get_attribute("data-sec"), "sec-system")

    def test_composer_shift_enter_and_busy_stop_send(self):
        box = self.page.locator("#typebox")
        box.fill("line1")
        box.press("Shift+Enter")
        box.type("line2")
        self.assertEqual(self.page.evaluate("sent.length"), 0)
        self.assertIn("\n", box.input_value())
        self.event("state", state="active")
        box.press("Enter")
        self.assertTrue(self.page.locator("#confirm").is_visible())
        self.assertEqual(self.page.locator("#confirm-allow").inner_text(), "Stop and send")
        self.page.locator("#confirm-deny").click()
        self.assertTrue(self.page.locator("#confirm").is_hidden())
        self.assertIn("line1", box.input_value())
        self.assertEqual(self.page.evaluate("sent.length"), 0)

    def test_confirm_modal_focus_trap_and_long_command_bounds(self):
        self.page.set_viewport_size({"width": 680, "height": 480})
        long_cmd = "Run shell: " + ("echo very-long-argument " * 65)
        self.event("confirm_request", id="long-1", question=long_cmd, danger=True)
        self.assertEqual(self.page.evaluate("document.activeElement.id"), "confirm-deny")
        self.assertTrue(self.page.evaluate("document.getElementById('topbar').inert"))
        self.page.keyboard.press("Tab")
        self.assertEqual(self.page.evaluate("document.activeElement.id"), "confirm-allow")
        self.page.keyboard.press("Tab")
        self.assertEqual(self.page.evaluate("document.activeElement.id"), "confirm-deny")
        deny_box = self.page.locator("#confirm-deny").bounding_box()
        self.assertIsNotNone(deny_box)
        self.assertLessEqual(deny_box["y"] + deny_box["height"], 480)
        self.page.keyboard.press("Escape")
        self.assertFalse(self.page.evaluate("document.getElementById('topbar').inert"))
        self.assertEqual(self.page.evaluate("sent.at(-1).allow"), False)

    def test_search_race_ignores_stale_results_and_shows_snippet(self):
        sessions = [
            {"id": 1, "title": "First", "last_ts": 1700000001, "count": 1},
            {"id": 2, "title": "Second", "last_ts": 1700000002, "count": 1},
        ]
        self.event("sessions", list=sessions, active=None)
        self.page.locator("#search").fill("beta")
        self.event("search_results", q="alpha", ids=[1], matches={"1": {"turn": 1, "snippet": "stale alpha"}})
        self.assertNotIn("stale alpha", self.page.locator("#sessions").inner_text())
        self.event("search_results", q="beta", ids=[2], matches={"2": {"turn": 2, "snippet": "matching beta snippet"}})
        self.assertIn("matching beta snippet", self.page.locator("#sessions").inner_text())

    def test_memory_profile_draft_survives_refresh_and_shows_source(self):
        self.page.locator("#membtn").click()
        self.page.locator("#memprofile").fill("my unsaved draft")
        self.event("memory", on=True, profile="server old", counts={"facts": 1, "lessons": 0, "sessions": 1},
                   facts=[{"id": 7, "kind": "user", "text": "Prefers concise answers", "ts": 1700000000, "source_session": 3}],
                   lessons=[], skills=[{"name": "browser"}])
        self.assertEqual(self.page.locator("#memprofile").input_value(), "my unsaved draft")
        self.assertIn("Chat #3", self.page.locator("#memfacts").inner_text())

    def test_copy_button_feedback_and_failure_notice(self):
        self.event("transcript", role="assistant", text="Copy me")
        self.page.evaluate("() => { window.overlay.copyText = () => {}; }")
        btn = self.page.locator(".msg.assistant .copy").first
        btn.click(force=True)
        self.assertEqual(btn.get_attribute("aria-label"), "Copied")
        self.page.evaluate("() => { window.overlay.copyText = () => { throw new Error('blocked'); }; }")
        btn.click(force=True)
        self.assertIn("Copy failed", self.page.locator("#notice").inner_text())

    def test_orb_blur_and_forced_colors_cue(self):
        page = self.page
        page.set_viewport_size({"width": 150, "height": 150})
        page.emulate_media(reduced_motion="reduce", forced_colors="active")
        page.add_init_script("""window.overlay = {
          subscribe: fn => window.receive = fn, command: msg => sent.push(msg),
          orbDrag: () => {}, orbDragEnd: () => {}, setClickThrough: () => {},
          toggleApp: () => {} };""")
        page.goto(PANEL.with_name("orb.html").as_uri())
        self.event("connection", online=True)
        self.event("orb_color", value=30)
        self.event("recording", on=True)
        self.assertEqual(page.locator("body").get_attribute("data-mode"), "mic")
        page.mouse.move(70, 70)
        page.mouse.down()
        page.mouse.move(105, 80)
        page.evaluate("window.dispatchEvent(new Event('blur'))")
        page.mouse.up()
        self.assertEqual(page.evaluate("sent.length"), 0)
        self.event("connection", online=False)
        self.assertEqual(page.locator("body").get_attribute("data-mode"), "offline")
