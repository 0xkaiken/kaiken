"""Offline collection transfers through the public CLI, using only fixed samples."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "examples" / "lab-results"


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.archive = self.root / "saved evidence"

    def cli(self, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-S", "-X", "utf8", str(ROOT / "lab_archive.py"), *args, "--json"],
            cwd=self.root, capture_output=True, encoding="utf-8", check=False,
        )
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def test_faithful_copy_of_incomplete_results_is_not_a_clean_evaluation(self):
        runs = shutil.copytree(SAMPLES, self.root / "runs")
        for name in ("meta.json", "payload.txt", "console.log", "summary.md"):
            (runs / "complete" / name).write_text("do not copy", encoding="utf-8")
        saved = self.cli("save", runs, self.archive)
        self.assertEqual(saved["status"], "verified")
        self.assertEqual((saved["runs"], saved["files"]), (3, 8))
        self.assertEqual(saved["evidence"], {"consistent": 1, "partial": 1, "conflict": 1})
        self.assertEqual([item["folder"] for item in saved["attention"]], ["interrupted", "reused-id"])
        self.assertEqual(files(self.archive / "runs"), files(SAMPLES))
        for private in ("primary color", "Blue.", "do not copy", str(self.root), "mock"):
            self.assertNotIn(private, str(saved))
            self.assertNotIn(private, (self.archive / "index.json").read_text(encoding="utf-8"))

    def test_every_remaining_receipt_matches_but_the_oldest_run_is_missing(self):
        source = self.root / "source"
        copy = self.root / "copy"
        for n in range(105):
            name = f"entry-{n:03}"
            run = shutil.copytree(SAMPLES / "complete", source / name)
            for file in run.iterdir():
                file.write_bytes(file.read_bytes().replace(b'"complete"', f'"{name}"'.encode()))
            if n:
                shutil.copytree(run, copy / name)
        saved = self.cli("save", source, self.archive)
        checked = self.cli("verify", self.archive, "--runs", copy, code=3)
        self.assertEqual((saved["runs"], checked["runs"]), (105, 104))
        self.assertEqual(checked["checked"], "external_runs")
        self.assertEqual(checked["evidence"]["consistent"], 104)
        self.assertEqual(checked["status"], "mismatch")
        self.assertEqual(checked["differences"], [{"folder": "entry-000", "change": "missing_run"}])

    def test_restored_evidence_is_byte_exact_and_repeatable_without_the_original(self):
        original = shutil.copytree(SAMPLES, self.root / "original")
        # A torn multibyte tail is evidence, not a text file to fix during a transfer.
        with (original / "interrupted" / "attempts.jsonl").open("ab") as stream:
            stream.write(b'{"n":3,"response":"\xe2\x82')
        expected = files(original)
        saved = self.cli("save", original, self.archive)
        original.rename(self.root / "moved")
        restored = self.root / "restored"
        result = self.cli("restore", self.archive, restored)
        self.assertEqual(result["status"], "verified")
        self.assertEqual(files(restored), expected)
        self.assertEqual(result["evidence"], saved["evidence"])
        other = self.root / "new snapshot"
        repeated = self.cli("save", restored, other)
        self.assertEqual(repeated["index_sha256"], saved["index_sha256"])
        self.assertEqual(self.cli("verify", other)["differences"], [])

    def test_a_different_internally_valid_archive_cannot_replace_a_pinned_snapshot(self):
        saved = self.cli("save", SAMPLES, self.archive)
        changed = shutil.copytree(SAMPLES, self.root / "changed")
        log = changed / "complete" / "attempts.jsonl"
        log.write_bytes(log.read_bytes().replace(b"Blue.", b"Pink."))
        replacement = self.root / "replacement"
        other = self.cli("save", changed, replacement)
        self.assertEqual(saved["evidence"], other["evidence"])
        pin = saved["index_sha256"]
        self.assertEqual(self.cli("verify", self.archive, "--pin", pin)["status"], "verified")
        self.assertEqual(self.cli("verify", replacement, "--pin", pin, code=3)["status"], "pin_mismatch")
        output = self.root / "restore"
        report = self.cli("restore", replacement, output, "--pin", pin, code=3)
        self.assertEqual(report["status"], "pin_mismatch")
        self.assertFalse(output.exists())

    def test_changed_missing_and_extra_evidence_block_publication_together(self):
        self.cli("save", SAMPLES, self.archive)
        runs = self.archive / "runs"
        log = runs / "complete" / "attempts.jsonl"
        log.write_bytes(log.read_bytes().replace(b"Blue.", b"Pink."))
        (runs / "complete" / "summary.json").rename(runs / "interrupted" / "summary.json")
        (runs / "reused-id").rename(runs / "renamed")
        before = files(self.root)
        output = self.root / "restored"
        verified = self.cli("verify", self.archive, code=3)
        restored = self.cli("restore", self.archive, output, code=3)
        self.assertEqual(verified["differences"], [
            {"folder": "complete", "change": "changed_file", "file": "attempts.jsonl"},
            {"folder": "complete", "change": "missing_file", "file": "summary.json"},
            {"folder": "interrupted", "change": "extra_file", "file": "summary.json"},
            {"folder": "renamed", "change": "extra_run"},
            {"folder": "reused-id", "change": "missing_run"},
        ])
        self.assertEqual(restored["differences"], verified["differences"])
        self.assertEqual(files(self.root), before)
        self.assertEqual(list(self.root.iterdir()), [self.archive])

    def test_never_merges_with_existing_results_or_writes_inside_the_source(self):
        runs = shutil.copytree(SAMPLES, self.root / "source")
        self.cli("save", runs, self.archive)
        before = files(self.root)
        for action, source, dest in [
            ("save", runs, self.archive), ("restore", self.archive, runs),
            ("restore", self.archive, self.archive / "nested"),
            ("save", runs, runs / "nested"),
        ]:
            with self.subTest(action=action, dest=dest):
                result = self.cli(action, source, dest, code=2)
                self.assertEqual(result["status"], "error")
        self.assertEqual(files(self.root), before)

    def test_empty_or_misdirected_inputs_cannot_produce_a_false_success(self):
        empty = self.root / "empty"
        empty.mkdir()
        for source in (empty, SAMPLES / "complete"):
            self.cli("save", source, self.archive, code=2)
            self.assertFalse(self.archive.exists())
        self.cli("save", SAMPLES, self.archive)
        checked = self.cli("verify", self.archive, "--runs", empty, code=3)
        self.assertEqual(checked["runs"], 0)
        self.assertEqual(len(checked["differences"]), 3)

    def test_a_missing_manifest_and_an_empty_folder_survive_the_round_trip(self):
        source = self.root / "collection"
        (source / "still starting").mkdir(parents=True)
        (source / "old").mkdir()
        shutil.copyfile(SAMPLES / "interrupted" / "attempts.jsonl", source / "old" / "attempts.jsonl")
        saved = self.cli("save", source, self.archive)
        self.assertEqual(saved["evidence"]["partial"], 2)
        output = self.root / "restored"
        self.cli("restore", self.archive, output, "--pin", saved["index_sha256"])
        self.assertTrue((output / "still starting").is_dir())
        self.assertEqual(files(output), files(source))

    def test_invalid_or_ambiguous_index_never_publishes_a_restore(self):
        self.cli("save", SAMPLES, self.archive)
        path = self.archive / "index.json"
        valid = path.read_bytes()
        output = self.root / "restored"
        for raw in (valid[:-3], valid.replace(b'"runs":', b'"runs": {}, "runs":'),
                    valid.replace(b"archive-v1", b"archive-v2"),
                    valid.replace(b"summary.json", b"console.log")):
            path.write_bytes(raw)
            self.cli("restore", self.archive, output, code=2)
            self.assertFalse(output.exists())

    def test_external_check_does_not_imply_the_archive_payload_is_still_intact(self):
        self.cli("save", SAMPLES, self.archive)
        log = self.archive / "runs" / "complete" / "attempts.jsonl"
        log.write_bytes(log.read_bytes().replace(b"Blue.", b"Pink."))
        external = self.cli("verify", self.archive, "--runs", SAMPLES)
        archived = self.cli("verify", self.archive, code=3)
        self.assertEqual((external["checked"], external["status"]), ("external_runs", "verified"))
        self.assertEqual((archived["checked"], archived["status"]), ("archive", "mismatch"))
        self.assertEqual(archived["evidence"]["consistent"], 1)


def files(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
