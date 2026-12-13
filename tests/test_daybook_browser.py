"""Public Daybook workflows. Only synthetic records and a fresh browser profile."""
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

try:
    from playwright.sync_api import Error, expect, sync_playwright
except ImportError:
    sync_playwright = None

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipIf(sync_playwright is None, "Playwright not installed")
class DaybookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        try:
            cls.browser = pw.chromium.launch(
                channel=None if Path(pw.chromium.executable_path).is_file() else "chrome")
        except Error as exc:
            raise unittest.SkipTest(f"Local Chromium or Chrome unavailable: {exc}") from exc
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page(viewport={"width": 390, "height": 844})
        self.addCleanup(self.page.close)
        self.page.set_default_timeout(4000)
        self.errors = []
        self.page.on("pageerror", lambda exc: self.errors.append(str(exc)))

    def test_offline_import_filter_and_private_export(self):
        page = self.page
        page.context.set_offline(True)
        page.on("request", lambda req: None if req.url.startswith("file:") else self.errors.append(req.url))
        page.goto((ROOT / "daybook.html").as_uri())
        period = page.get_by_role("combobox", name="Start date")
        period.select_option(label="Last night")
        expect(page.get_by_role("heading", name="3 sessions")).to_be_visible()
        expect(page.locator(".db-activity")).to_contain_text("1h 2m")
        file = page.locator('input[type="file"]')

        def load(rows):
            file.set_input_files({"name": "sessions.json", "mimeType": "application/json",
                                  "buffer": json.dumps(rows).encode()})

        load([{"id": "private-1", "name": "Çizim <b>draft</b>", "prompt": "Private notes",
               "status": "completed", "start_time": "2026-06-02T07:10:00", "end_time": "2026-06-02T07:30:00"},
              {"id": "private-2", "name": "Other title", "status": "error"}])
        expect(page.get_by_text("Çizim <b>draft</b>", exact=True)).to_be_visible()
        period.select_option(label="Date range")
        page.get_by_label("From", exact=True).fill("2026-06-02")
        page.get_by_label("Through", exact=True).fill("2026-06-01")
        expect(page.get_by_role("button", name="Session brief")).to_be_disabled()
        page.get_by_label("Through", exact=True).fill("2026-06-02")
        expect(page.get_by_role("heading", name="1 session")).to_be_visible()
        page.get_by_role("button", name="Clear filters").click()
        expect(page.get_by_text("Other title", exact=True)).to_be_visible()
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        page.get_by_role("searchbox", name="Search sessions").fill("cizim")
        expect(page.get_by_text("Other title", exact=True)).not_to_be_visible()
        load([{"wrong": "file"}])
        expect(page.get_by_role("alert")).to_contain_text("sessions.json")
        with tempfile.TemporaryDirectory() as tmp:
            page.get_by_role("button", name="Session brief").click()
            with page.expect_download() as event:
                page.get_by_role("button", name="Download JSON").click()
            path = Path(tmp) / "brief.json"
            event.value.save_as(path)
            report = json.loads(path.read_bytes())
            self.assertEqual(report["sessions"], 1)
            self.assertFalse(report["sample"])
            self.assertEqual(report["timing"]["occupied_ms"], 1200000)
            self.assertNotIn("private", path.read_text().lower())
        page.keyboard.press("Escape")
        page.reload()
        expect(page.get_by_text("Sample data", exact=True)).to_be_visible()
        expect(page.get_by_text("Çizim <b>draft</b>", exact=True)).not_to_be_visible()
        self.assertEqual(self.errors, [])

    def open_command(self, active=None, preview=None):
        page = self.page
        page.add_init_script("window.EventSource = class extends EventTarget { close() {} }")
        history = [{"id": f"doc-{i}", "name": f"Document {i}", "status": "completed"} for i in range(80)]
        history[0].update(name="Studio inventory", prompt="Count the brushes")
        logs, writes = [], []

        def route(request):
            url = urlsplit(request.request.url)
            if url.hostname != "kaiken.test":
                self.errors.append(f"Unexpected request to {url.hostname}")
                return request.abort()
            if request.request.method != "GET":
                writes.append(url.path)
            if url.path == "/api/sessions":
                data = {"active": active or [], "history_version": "one"}
                if parse_qs(url.query).get("history_version") != ["one"]:
                    data["history"] = history
                return request.fulfill(json=data)
            if url.path == "/api/session/output":
                logs.append(parse_qs(url.query)["id"][0])
                return request.fulfill(json=preview or {"lines": ["Inventory: 11 brushes"]})
            if url.path.startswith("/api/"):
                return request.fulfill(json=[])
            if url.path in ("/", "/daybook.css", "/daybook.js", "/ui-shell.js", "/ui-shell.css",
                            "/log-render.js", "/command.css", "/command-layout.js") or url.path.startswith("/vendor/fonts/"):
                return request.fulfill(path=ROOT / (url.path[1:] or "index.html"))
            request.abort()

        page.route("**/*", route)
        page.goto("http://kaiken.test/")
        page.locator("#intro-skip").click()
        expect(page.locator("#intro-overlay")).not_to_be_visible()
        return logs, writes

    def test_live_updates_keep_navigation_and_keyboard_selection_usable(self):
        page = self.page
        page.set_viewport_size({"width": 1401, "height": 850})
        running = {"id": "doc-1", "name": "Check margins", "prompt": "Check margins",
                   "status": "running", "runtime": "codex", "elapsed": 1}
        logs, writes = self.open_command([running])
        page.evaluate("document.fonts.ready")
        expect(page.get_by_role("button", name="Guide", exact=True)).to_be_in_viewport(ratio=1)
        stop = page.get_by_role("tabpanel", name="Live").get_by_role("button", name="Stop", exact=True)
        stop.focus()
        page.evaluate("""() => evtSource.dispatchEvent(new MessageEvent('session_output', {
            data: JSON.stringify({session_id: 'doc-1', line: 'Checked the margins'})
        }))""")
        expect(page.get_by_role("tabpanel", name="Live")).to_contain_text("Checked the margins")
        page.evaluate("refreshSessions()")
        expect(stop).to_be_focused()
        page.get_by_role("tab", name="Live", exact=True).focus()
        page.keyboard.press("ArrowRight")
        star = page.get_by_role("button", name="Star Check margins")
        star.focus()
        running["elapsed"] = 70
        page.evaluate("refreshSessions()")
        expect(page.get_by_role("tabpanel", name="Sessions")).to_contain_text("1m 10s")
        expect(star).to_be_focused()
        page.keyboard.press("Space")
        expect(star).to_have_attribute("aria-pressed", "true")
        self.assertEqual((logs, writes, self.errors), ([], [], []))

    def test_live_preview_joins_the_stream_without_reordering_or_retargeting(self):
        page = self.page
        active = [dict(id=f"edit-{i}", name=f"Proof {i}", status="running", elapsed=10)
                  for i in range(2)]
        _, writes = self.open_command(active)
        pending = []
        page.route("**/api/session/output?*", lambda route: pending.append(route))
        page.get_by_role("tab", name="Sessions").click()
        with page.expect_request("**/api/session/output?*"):
            page.get_by_role("tabpanel", name="Sessions").get_by_text("Proof 0", exact=True).click()

        def emit(seq, text):
            page.evaluate("""([seq, line]) => evtSource.dispatchEvent(new MessageEvent('session_output', {
                lastEventId: 'boot-' + seq, data: JSON.stringify({session_id: 'edit-0', line})
            }))""", [seq, text])

        # The HTTP snapshot already contains event 11. Event 12 has identical
        # text but is a separate line, so comparing text would lose real output.
        emit(11, "Checking")
        emit(12, "Checking")
        emit(13, "Done")
        pending[0].fulfill(json={"lines": ["Started", "Checking"], "last_event_id": "boot-11"})
        expect(page.locator("#terminal .term-line")).to_have_text(["Started", "Checking", "Checking", "Done"])
        page.get_by_role("button", name="Agent log session").click()
        page.get_by_role("listbox").get_by_role("option", name="ALL agents").click()
        page.evaluate("refreshSessions()")
        expect(page.locator("#session-msg-target")).to_have_value("__ALL__")
        expect(page.locator("#log-preview")).to_be_hidden()
        self.assertEqual((writes, self.errors), ([], []))

    def test_command_finds_older_session_and_opens_its_log_without_starting_work(self):
        page = self.page
        page.set_viewport_size({"width": 1366, "height": 850})
        saved = json.dumps({"type": "result", "subtype": "success", "result": "Found **brushes**."})
        # Raw text can itself be valid JSON. It must not cut off the rest of a saved log.
        lines = ["Counting supplies"] * 497 + [saved, "null", "Inventory: 11 brushes"]
        logs, writes = self.open_command(preview={"lines": lines, "total": 817})
        page.locator('[data-tab="history"]').click()
        search = page.get_by_role("searchbox", name="Search sessions")
        search.fill("brushes")
        page.get_by_role("button", name="Star Studio inventory").click()
        self.assertEqual(logs, [], "starring a session must not open its log")
        page.reload()
        page.locator('[data-tab="history"]').click()
        page.get_by_role("button", name="Starred").click()
        page.get_by_text("Studio inventory", exact=True).click()
        expect(page.locator("#terminal")).to_contain_text("Inventory: 11 brushes")
        expect(page.get_by_text("Loaded the last 500 of 817 lines.")).to_be_visible()
        expect(page.get_by_text("Session completed", exact=True)).not_to_be_visible()
        event = """() => evtSource.dispatchEvent(new MessageEvent('session_output', {
            data: JSON.stringify({session_id: 'elsewhere', line: 'Other live work'})
        }))"""
        page.evaluate(event)
        expect(page.locator("#terminal")).not_to_contain_text("Other live work")
        page.keyboard.press("Control+f")
        find = page.get_by_role("searchbox", name="Find in loaded entries")
        expect(find).to_be_focused()
        find.fill("BRUSHES")
        expect(page.locator(".log-current strong")).to_have_text("brushes")
        page.set_viewport_size({"width": 390, "height": 844})
        expect(page.locator(".log-current")).to_be_in_viewport()
        page.set_viewport_size({"width": 1366, "height": 850})
        expect(page.locator(".log-current")).to_be_in_viewport()
        page.keyboard.press("Enter")
        expect(page.locator(".log-current")).to_have_text("Inventory: 11 brushes")
        page.keyboard.press("Escape")
        expect(page.get_by_role("region", name="Agent log output")).to_be_focused()
        expect(page.get_by_role("button", name="Auto-scroll")).to_have_attribute("aria-pressed", "true")
        page.get_by_role("button", name="All live output").click()
        page.evaluate(event)
        expect(page.locator("#terminal")).to_contain_text("Other live work")
        self.assertEqual(logs, ["doc-0"])
        self.assertEqual(writes, [])
        self.assertEqual(self.errors, [])

    def test_switching_views_keeps_both_drafts_and_never_submits_the_hidden_composer(self):
        page = self.page
        logs, writes = self.open_command()
        panels = page.get_by_role("navigation", name="Command panels")
        panels.get_by_role("button", name="Missions").click()
        prompt = page.locator("#prompt-input")
        expect(prompt).to_be_in_viewport(ratio=1)
        prompt.fill("Not ready to send")
        page.keyboard.press("Alt+k")
        jump = page.get_by_role("combobox", name="Jump to a view")
        jump.fill("daybook")
        page.keyboard.press("Enter")
        search = page.get_by_role("searchbox", name="Search sessions")
        expect(search).to_be_focused()
        search.fill("brushes")
        page.keyboard.press("Control+Enter")
        page.get_by_text("Studio inventory", exact=True).click()
        expect(page.locator("#terminal")).to_be_in_viewport()
        expect(page.locator("#terminal")).to_contain_text("Inventory: 11 brushes")
        reply = page.get_by_label("Message agent", exact=True)
        reply.fill("Double-check pending")
        panels.get_by_role("button", name="Workspace").click()
        expect(search).to_have_value("brushes")
        self.assertTrue(page.evaluate("document.querySelector('#app').scrollWidth <= innerWidth"))
        page.set_viewport_size({"width": 1280, "height": 800})
        expect(prompt).to_have_value("Not ready to send")
        expect(reply).to_have_value("Double-check pending")
        page.get_by_role("button", name="Focus workspace").click()
        expect(prompt).not_to_be_visible()
        page.get_by_role("button", name="Show panels").click()
        expect(prompt).to_be_visible()
        self.assertEqual(logs, ["doc-0"])
        self.assertEqual(writes, [])
        self.assertEqual(self.errors, [])
