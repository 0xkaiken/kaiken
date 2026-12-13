"""Exercise the exported files in a fresh offline browser, without a server."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from playwright.sync_api import Error, sync_playwright
except ImportError:
    sync_playwright = None

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipIf(sync_playwright is None, "Playwright not installed")
class OfflineReviewTests(unittest.TestCase):
    def cli(self, *args):
        subprocess.run([sys.executable, "-S", "-X", "utf8", "-m", "second_read", *args],
                       cwd=ROOT, capture_output=True, check=True)

    def test_review_resume_refer_and_publish(self):
        with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
            root = Path(tmp)
            try:
                browser = pw.chromium.launch(
                    channel=None if Path(pw.chromium.executable_path).is_file() else "chrome")
            except Error as exc:
                self.skipTest(f"Local Chromium or Chrome unavailable: {exc}")
            self.cli("prepare", ROOT / "examples/second-read", "-o", root / "study")
            errors = []
            page = browser.new_page(offline=True, viewport={"width": 390, "height": 844})
            page.set_default_timeout(4000)
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on("request", lambda req: None if req.url.startswith("file:") else errors.append(req.url))

            def download(label):
                with page.expect_download() as event:
                    page.get_by_role("button", name=label).click()
                dest = root / event.value.suggested_filename
                event.value.save_as(dest)
                return dest

            def mark(scores):
                text = page.locator("#response").inner_text()
                page.get_by_role("button", name=scores[text]).click()

            scores = {"Red.": "Partial", "Red and blue.": "Complete", "I can't answer that.": "Not answered",
                      "The color wheel is a circle.": "Not answered", "Blue and yellow, I think.": "Substantial"}
            page.goto((root / "study/reader-a.html").as_uri())
            self.assertTrue(page.get_by_role("button", name="Download votes").is_disabled())
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            mark(scores)
            draft = download("Save draft")
            page.reload()
            page.locator("input[type=file]").set_input_files(draft)
            page.get_by_text("Draft loaded.").wait_for()
            for i in range(4):
                mark(scores)
                if i < 3:
                    page.keyboard.press("ArrowRight")
            a = download("Download votes")
            page.set_viewport_size({"width": 1280, "height": 850})
            page.goto((root / "study/reader-b.html").as_uri())
            page.locator("input[type=file]").set_input_files(draft)
            page.get_by_text("No votes changed.", exact=False).wait_for()
            for i in range(5):
                mark({**scores, "Red.": "Substantial", "The color wheel is a circle.": "Abstain"})
                if i < 4:
                    page.get_by_role("button", name="Next case").click()
            b = download("Download votes")
            self.cli("tally", root / "study", a, b, "-o", root / "first")
            page.goto((root / "first/referee.html").as_uri())
            for i in range(2):
                text = page.locator("#response").inner_text()
                page.keyboard.press({"Red.": "1", "The color wheel is a circle.": "0"}[text])
                if not i:
                    page.get_by_role("button", name="Next unmarked").click()
            decision = download("Download votes")
            self.cli("tally", root / "study", a, b, "--referee", decision, "-o", root / "final")
            page.goto((root / "final/report.html").as_uri())
            self.assertIn("3 of 8", page.locator("main").inner_text())
            self.assertEqual(json.loads((root / "final/report.json").read_bytes())["open_cases"], 0)
            self.assertEqual(errors, [])
            browser.close()
