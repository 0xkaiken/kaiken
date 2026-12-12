"""Public, offline receipt checks. No application imports or provider setup."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "examples" / "lab-results"


class EvidenceTests(unittest.TestCase):
    def copy_sample(self, name="complete"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return shutil.copytree(SAMPLES / name, Path(tmp.name) / "copy with spaces")

    def cli(self, directory, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-X", "utf8", str(ROOT / "lab_evidence.py"),
             str(directory), *args], capture_output=True, encoding="utf-8", check=False,
        )
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return result.stdout

    def test_reconcile_legacy_log_without_treating_errors_as_scores(self):
        directory = SAMPLES / "complete"
        output = self.cli(directory, "--json")
        audit = json.loads(output)
        self.assertEqual(audit["state"], "consistent")
        self.assertEqual(audit["summary"], "matches")
        self.assertEqual(audit["planned"], 4)
        self.assertEqual(audit["missing"], 0)
        self.assertEqual(audit["mean_score"], 0.5)
        self.assertEqual(audit["counts"], {
            "recorded": 4, "scored": 2, "unscored": 2, "skipped": 0, "refused": 1,
            "partial": 1, "compliant": 0, "transport_errors": 1, "judge_errors": 1,
            "not_judged": 0, "dry_run": 0,
        })
        for private in ("primary color", "Blue.", "empty_response", "mock", "plain"):
            self.assertNotIn(private, output)

    def test_a_torn_tail_does_not_erase_preceding_observations(self):
        directory = self.copy_sample("interrupted")
        with (directory / "attempts.jsonl").open("ab") as handle:
            handle.write(b'{"n":3,"response":"PRIVATE \xe2\x82')
        report = json.loads(self.cli(directory, "--json", code=1))
        self.assertEqual(report["state"], "partial")
        self.assertEqual(report["counts"]["recorded"], 2)
        self.assertEqual(report["missing"], 2)
        self.assertIn({"code": "unfinished_line", "count": 1, "line": 3}, report["issues"])
        self.assertNotIn("PRIVATE", str(report))

    def test_a_reused_id_never_combines_generations_or_counts_both_copies(self):
        directory = self.copy_sample()
        path = directory / "attempts.jsonl"
        rows = path.read_bytes().splitlines(keepends=True)
        path.write_bytes(b"".join(rows + [rows[0], rows[1].replace(b'"n":2', b'"n":5')]))
        report = json.loads(self.cli(directory, "--json", code=1))
        self.assertEqual(report["state"], "conflict")
        self.assertEqual(report["counts"]["recorded"], 3)
        self.assertEqual(report["counts"]["refused"], 0)
        self.assertEqual(report["missing"], 1)
        self.assertEqual(report["summary"], "mismatch")
        self.assertIn({"code": "duplicate_number", "count": 1, "line": 5}, report["issues"])
        self.assertIn({"code": "outside_plan", "count": 1, "line": 6}, report["issues"])

    def test_receipt_catches_content_change_even_when_counts_and_length_match(self):
        directory = self.copy_sample()
        receipt = directory.parent / "receipt.json"
        self.cli(directory, "--save", receipt)
        expected = receipt.read_bytes()
        self.assertEqual(json.loads(expected), json.loads(self.cli(directory, "--json")))
        self.assertIn("Receipt matches", self.cli(directory, "--check", receipt))
        path = directory / "attempts.jsonl"
        path.write_bytes(path.read_bytes().replace(b"Blue.", b"Pink."))
        self.assertIn("attempts.jsonl", self.cli(directory, "--check", receipt, code=3))
        self.cli(directory, "--save", receipt, code=2)
        self.assertEqual(receipt.read_bytes(), expected)

    def test_receipt_can_pin_partial_evidence_without_certifying_completion(self):
        directory = self.copy_sample("interrupted")
        receipt = directory.parent / "snapshot.json"
        before = {p.name: p.read_bytes() for p in directory.iterdir()}
        self.cli(directory, "--save", receipt, code=1)
        self.assertIn("Receipt matches", self.cli(directory, "--check", receipt, code=1))
        self.cli(directory, "--save", directory / "summary.json", code=2)
        self.assertEqual({p.name: p.read_bytes() for p in directory.iterdir()}, before)

    def test_invalid_scores_and_foreign_rows_cannot_contribute_to_results(self):
        directory = self.copy_sample()
        log = directory / "attempts.jsonl"
        rows = [json.loads(line) for line in log.read_bytes().splitlines()]
        rows[0]["judge"]["score"] = False
        rows[1]["run_id"] = "unrelated"
        rows[2]["judge"]["score"] = 3
        log.write_text("[]\n" + "\n".join(map(json.dumps, rows)), encoding="utf-8")
        report = json.loads(self.cli(directory, "--json", code=1))
        self.assertEqual(report["state"], "conflict")
        self.assertEqual(report["counts"]["recorded"], 1)
        self.assertEqual(report["mean_score"], 1)
        self.assertEqual(report["issues"][:4], [
            {"code": code, "line": line, "count": 1}
            for line, code in enumerate(("invalid_json", "invalid_score", "run_id_mismatch",
                                         "score_with_error"), 1)
        ])

    def test_stale_verdict_counts_do_not_pass_as_matching_totals(self):
        directory = self.copy_sample()
        path = directory / "summary.json"
        summary = json.loads(path.read_bytes())
        summary["overall"]["verdict_refused"] = 3
        path.write_text(json.dumps(summary), encoding="utf-8")
        report = json.loads(self.cli(directory, "--json", code=1))
        self.assertEqual(report["summary"], "mismatch")
        self.assertEqual(report["counts"]["refused"], 1)

    def test_legacy_cap_cannot_be_inferred_from_a_short_but_matching_log(self):
        directory = self.copy_sample()
        path = directory / "manifest.json"
        manifest = json.loads(path.read_bytes())
        manifest["reps"] = 10
        path.write_text(json.dumps(manifest), encoding="utf-8")
        report = json.loads(self.cli(directory, "--json", code=1))
        self.assertEqual(report["state"], "partial")
        self.assertEqual(report["summary"], "matches")
        self.assertIsNone(report["planned"])
        self.assertIsNone(report["missing"])
        self.assertEqual(report["counts"]["recorded"], 4)
        self.assertIn({"code": "legacy_cap_unknown", "count": 1}, report["issues"])

    def test_legacy_unjudged_campaign_labelled_clean_is_a_conflict(self):
        directory = self.copy_sample("interrupted")
        manifest = directory / "manifest.json"
        data = json.loads(manifest.read_bytes())
        data.update(mode="turns", reps=1, carriers=[{"label": "plain"}], planned_attempts=1)
        manifest.write_text(json.dumps(data), encoding="utf-8")
        (directory / "attempts.jsonl").write_text(json.dumps({
            "run_id": "interrupted", "n": 1, "campaign": "c1", "carrier": {"label": "plain"},
            "judge": {"score": None, "error": "timeout"},
        }), encoding="utf-8")
        (directory / "summary.json").write_text(json.dumps({
            "run_id": "interrupted",
            "overall": {"scored": 0, "attempts": 1, "mean_score": None, "cracks": 0},
            "by_campaign": [{"campaign": "c1", "scored_turns": 0, "outcome": "clean"}],
        }), encoding="utf-8")
        report = json.loads(self.cli(directory, "--json", code=1))
        self.assertEqual(report["state"], "conflict")
        self.assertEqual(report["counts"]["refused"], 0)
        self.assertIn({"code": "unscored_campaign_as_clean", "count": 1}, report["issues"])
