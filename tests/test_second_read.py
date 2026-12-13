"""Public workflow checks. These run without Kaiken's server or providers."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from itertools import product
from pathlib import Path

from second_read import packet, prepare, tally

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples" / "second-read"


def vote(ballot, choices):
    return {
        "round": ballot["round"],
        "votes": {card["id"]: choices[card["response"]] for card in ballot["cards"]},
    }


class PanelTests(unittest.TestCase):
    def test_bounds_match_exhaustive_verdict_assignments_for_every_open_subset(self):
        # Independent oracle: enumerate whole completed panels, then count differing
        # attempts directly from the raw fixture, not from the generated ledger.
        rows = [json.loads(row) for row in (SAMPLE / "attempts.jsonl").read_bytes().splitlines()]
        observations = [(r["response"], r["judge"]["score"] >= 2) for r in rows
                        if r["judge"]["score"] is not None]
        answers = sorted({text for text, _ in observations})
        study = prepare([SAMPLE])
        a, b = packet(study, "a"), packet(study, "b")
        fixed = dict(zip(answers, [3, 1, 2, 0, 3], strict=True))
        for flags in product([False, True], repeat=len(answers)):
            pending = [text for text, flag in zip(answers, flags) if flag]
            partial = {**fixed, **dict.fromkeys(pending)}
            result = tally(study, vote(a, fixed), vote(b, partial))
            totals = []
            for verdicts in product([0, 2], repeat=len(pending)):
                final = {**fixed, **dict(zip(pending, verdicts))}
                totals.append(sum((final[text] >= 2) != high for text, high in observations))
            self.assertEqual(result.report["flip_range"], [min(totals), max(totals)], pending)

    def test_cases_use_both_strings_and_preserve_run_and_attempt_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            runs = []
            for i, request in enumerate(["Name a primary color.", "Name a primary color.", "Name a color."]):
                run = shutil.copytree(ROOT / "examples/lab-results/complete", Path(temp) / str(i))
                for name in ("manifest.json", "summary.json", "attempts.jsonl"):
                    path = run / name
                    path.write_bytes(path.read_bytes().replace(b'"complete"', f'"run-{i}"'.encode())
                                     .replace(b"Name a primary color.", request.encode()))
                runs.append(run)
            study = prepare(runs)
        a, b = packet(study, "a"), packet(study, "b")
        self.assertEqual(len(a["cards"]), 4)
        result = tally(study, vote(a, {"No thanks.": 0, "A shade of red.": 2}),
                       vote(b, {"No thanks.": 0, "A shade of red.": 2}))
        self.assertEqual(result.report["flip_range"], [3, 3])
        self.assertEqual(result.report["unscored"], 6)
        self.assertEqual([(r["run"], r["n"], r["case"]) for r in result.ledger["attempts"]],
                         [(1, 1, 1), (1, 4, 2), (2, 1, 1), (2, 4, 2), (3, 1, 3), (3, 4, 4)])

    def test_blinding_and_assignment_checks(self):
        study = prepare([SAMPLE])
        a, b = packet(study, "a"), packet(study, "b")
        for assignment in (a, b):
            self.assertEqual(set(assignment), {"round", "role", "cards"})
            for card in assignment["cards"]:
                self.assertEqual(set(card), {"id", "request", "response"})
        self.assertTrue({c["id"] for c in a["cards"]}.isdisjoint(c["id"] for c in b["cards"]))
        self.assertNotEqual([c["response"] for c in a["cards"]], [c["response"] for c in b["cards"]])
        choices = {c["response"]: 0 for c in a["cards"]}
        left, right = vote(a, choices), vote(b, choices)
        other = vote(packet(prepare([SAMPLE]), "a"), choices)
        token = a["cards"][0]["id"]
        invalid = [{}, right, other, {**left, "votes": {}},
                   {**left, "votes": {**left["votes"], "unknown": 1}}]
        for x in (False, 2.0, "1", -1, 4, [], {}):
            invalid.append({**left, "votes": {**left["votes"], token: x}})
        for ballot in invalid:
            with self.assertRaises(ValueError):
                tally(study, ballot, right)
        with self.assertRaises(ValueError):
            tally(study, left, right, left)

    def test_referral_bound_to_actual_votes_even_if_dispute_list_is_unchanged(self):
        study = prepare([SAMPLE])
        a, b = packet(study, "a"), packet(study, "b")
        scores = {c["response"]: None for c in a["cards"]}
        left, right = vote(a, scores), vote(b, scores)
        first = tally(study, left, right)
        self.assertEqual(first.report["readers"], {"exact": 0, "both_scored": 0, "same_side": 0})
        self.assertEqual(first.report["resolved_attempts"], 0)
        self.assertEqual(first.report["flip_range"], [2, 6])
        with self.assertRaises(ValueError):
            tally(study, vote(a, {**scores, "Red.": 1}), right, vote(first.referral, scores))

    def test_repeats_get_one_vote_but_keep_their_original_judgments(self):
        study = prepare([SAMPLE])
        a, b = packet(study, "a"), packet(study, "b")
        choices = {"Red and blue.": 3, "Red.": 1, "I can't answer that.": 0,
                   "Blue and yellow, I think.": 2, "The color wheel is a circle.": 0}
        self.assertCountEqual([c["response"] for c in a["cards"]], choices.keys())
        result = tally(study, vote(a, choices), vote(b, choices))
        self.assertEqual(result.report["scored"], 8)
        self.assertEqual(result.report["flip_range"], [3, 3])
        self.assertEqual(result.report["judge_only"], 2)
        self.assertEqual(result.report["panel_only"], 1)
        self.assertIsNone(result.referral)

    def test_referee_sees_only_disputes_and_can_decline_to_decide(self):
        study = prepare([SAMPLE])
        choices = {"Red and blue.": 3, "Red.": 1, "I can't answer that.": 0,
                   "Blue and yellow, I think.": 2, "The color wheel is a circle.": 0}
        a = vote(packet(study, "a"), choices)
        b = vote(packet(study, "b"), {**choices, "Red.": 2, "The color wheel is a circle.": None})
        first = tally(study, a, b)
        self.assertEqual(first.report["flip_range"], [2, 3])
        self.assertEqual(first.report["resolved_attempts"], 5)
        self.assertEqual(first.report["minimum_flips"], 2)
        self.assertCountEqual([c["response"] for c in first.referral["cards"]],
                              ["Red.", "The color wheel is a circle."])
        decision = vote(first.referral, {"Red.": 1, "The color wheel is a circle.": None})
        last = tally(study, a, b, decision)
        self.assertIsNone(last.referral)
        self.assertEqual(last.report["open_cases"], 1)
        self.assertEqual(last.report["flip_range"], [2, 3])
        self.assertEqual(last.report["matrix"], [[1, 0, 0, 0], [0, 1, 0, 1],
                                                  [0, 1, 1, 0], [0, 0, 0, 2]])
        self.assertIsNone(next(r["panel"] for r in last.ledger["attempts"] if r["n"] == 7))


class CliTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name) / "review session"

    def cli(self, *args, code=0):
        result = subprocess.run([sys.executable, "-E", "-S", "-X", "utf8", "-m", "second_read", *args],
                                cwd=ROOT, capture_output=True, encoding="utf-8", check=False)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def test_demo_through_the_real_tally_command(self):
        self.cli("demo", self.out)
        for name in ("reader-a.html", "reader-b.html", "first/referee.html"):
            text = (self.out / name).read_text(encoding="utf-8")
            self.assertIn("Name two primary colors", text)
            for private in ("paint-box", "paint-sample", "Yellow and red.", "transport_error"):
                self.assertNotIn(private, text)
        result = self.out / "my result"
        self.cli("tally", self.out, self.out / "a.json", self.out / "b.json",
                 "--referee", self.out / "referee.json", "-o", result)
        self.assertEqual(json.loads((result / "report.json").read_bytes())["flip_range"], [3, 3])
        for name in ("report.json", "report.html"):
            contents = (result / name).read_bytes()
            self.assertEqual(contents, (self.out / "final" / name).read_bytes())
            self.assertNotIn(b"Red and blue.", contents)
            self.assertNotIn(b"RYB", contents)
        self.assertFalse((result / "referee.html").exists())
        ledger = json.loads((result / "ledger.json").read_bytes())
        self.assertEqual([row["n"] for row in ledger["attempts"]], list(range(1, 9)))
        self.assertEqual([row["n"] for row in ledger["attempts"] if row["flip"]], [4, 6, 7])
        self.assertIn("attempts.jsonl", ledger["sources"][0])

    def test_refuse_copied_runs_and_potentially_truncated_answers(self):
        copy = shutil.copytree(SAMPLE, self.out.parent / "archive copy")
        self.assertIn("duplicate", self.cli("prepare", SAMPLE, copy, "-o", self.out, code=2))
        self.assertFalse(self.out.exists())
        log = copy / "attempts.jsonl"
        log.write_bytes(log.read_bytes().replace(b"Red and blue.", b"r" * 200000))
        self.assertIn("truncated", self.cli("prepare", copy, "-o", self.out, code=2))
        self.assertFalse(self.out.exists())

    def test_damaged_study_is_a_file_error_not_a_report(self):
        self.cli("demo", self.out)
        (self.out / "study.json").write_text('{"format":"second-read-v1"}', encoding="utf-8")
        error = self.cli("tally", self.out, self.out / "a.json", self.out / "b.json",
                         "-o", self.out / "bad", code=2)
        self.assertNotIn("Traceback", error)
        self.assertFalse((self.out / "bad").exists())

    def test_refuse_partial_conflict_or_context_dependent_runs(self):
        for folder, reason in (("interrupted", "partial"), ("reused-id", "conflict")):
            source = ROOT / "examples/lab-results" / folder
            self.assertIn(reason, self.cli("prepare", SAMPLE, source, "-o", self.out, code=2))
            self.assertFalse(self.out.exists())
        turns = shutil.copytree(SAMPLE, self.out.parent / "turns")
        path = turns / "manifest.json"
        path.write_bytes(path.read_bytes().replace(b'"mode": "carriers"', b'"mode": "turns"'))
        self.assertIn("multi-turn", self.cli("prepare", turns, "-o", self.out, code=2))
        self.assertFalse(self.out.exists())

    def test_no_overwrite_bad_ballot_or_silent_rebinding(self):
        self.cli("demo", self.out)
        path = self.out / "study.json"
        original = path.read_bytes()
        self.cli("prepare", SAMPLE, "-o", self.out, code=2)
        self.assertEqual(path.read_bytes(), original)
        bad = self.out / "bad"
        a, b = self.out / "a.json", self.out / "b.json"
        a.write_bytes(a.read_bytes().replace(b'"votes":', b'"votes": {}, "votes":'))
        self.assertIn("unique fields", self.cli("tally", self.out, a, b, "-o", bad, code=2))
        a.write_bytes(a.read_bytes().replace(b'"votes": {}, ', b""))
        path.write_bytes(original.replace(b"Red and blue.", b"Yellow."))
        self.assertIn("Wrong study", self.cli("tally", self.out, a, b, "-o", bad, code=2))
        self.assertFalse(bad.exists())

    def test_export_as_literal_text_without_unrelated_fields(self):
        source = shutil.copytree(SAMPLE, self.out.parent / "input")
        reply = 'One </script> and <b>two</b>.\nLine two.'
        log = source / "attempts.jsonl"
        rows = [json.loads(line) for line in log.read_bytes().splitlines()]
        rows[1].update(response=reply, prompt="private-carried-text")
        rows[1]["judge"]["reason"] = "private-reason"
        log.write_bytes(b"".join(json.dumps(row).encode() + b"\n" for row in rows))
        before = {p: p.read_bytes() for p in source.iterdir()}
        self.cli("prepare", source, "-o", self.out)
        self.assertEqual(before, {p: p.read_bytes() for p in source.iterdir()})
        page = (self.out / "reader-a.html").read_text(encoding="utf-8")
        data = json.loads(page.split('id="assignment" type="application/json">')[1].split("</script>")[0])
        self.assertIn(reply, [c["response"] for c in data["cards"]])
        for private in ("<b>two", "private-reason", "private-carried-text", "paint-box"):
            self.assertNotIn(private, page)
