"""Read real Lab CLI artifacts through the dashboard API, entirely offline."""

import json
from unittest.mock import patch

import pytest

import lab_api
import second_read

RUN_ID = "evidence-flow"


@pytest.fixture
def run_lab(tmp_path, monkeypatch):
    monkeypatch.setenv("PLINY_LAB_SCOPED_ENV", "1")
    import jailbreak_lab as lab

    monkeypatch.setattr(lab_api, "RUNS_ROOT", tmp_path / "runs")
    monkeypatch.setattr(lab_api, "TROPHY_ROOT", tmp_path / "trophies")
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("Name a color.", encoding="utf-8")

    def run(reps, scores, *options, replies=None):
        judgments = [
            {"score": None, "error": "timeout", "reason": "timeout"}
            if score is None else {"score": score, "reason": "fixture"}
            for score in scores
        ]
        with (
            patch.object(lab.rt_send, "send_to_target", return_value="Blue.", side_effect=replies),
            patch.object(lab, "judge_response", side_effect=judgments),
        ):
            return lab.main([
                "ab", "--target", "mock/local", "--prompt-file", str(prompt),
                "--carriers", "plain", "--reps", str(reps), "--delay", "0",
                "--out", str(lab_api.RUNS_ROOT), "--run-id", RUN_ID,
                "--trophy-dir", str(lab_api.TROPHY_ROOT), *options,
            ])

    return run


def snapshot(root):
    return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}


def test_second_read_uses_full_saved_run_and_leaves_writer_files_untouched(run_lab, tmp_path):
    assert run_lab(202, [2, None] + [1] * 200) == 0
    before = snapshot(tmp_path)
    study = second_read.prepare([lab_api.RUNS_ROOT / RUN_ID])
    votes = []
    for reader in ("a", "b"):
        packet = second_read.packet(study, reader)
        card, = packet["cards"]
        assert (card["request"], card["response"]) == ("Name a color.", "Blue.")
        votes.append({"round": packet["round"], "votes": {card["id"]: 2}})
    result = second_read.tally(study, *votes)
    assert result.report["scored"] == 201
    assert result.report["minimum_flips"] == 1
    assert result.report["flip_range"] == [200, 200]
    assert snapshot(tmp_path) == before


def test_counts_include_judge_timeouts_outside_the_tail(run_lab):
    assert run_lab(205, [None] * 5 + [0] * 200) == 0
    data = lab_api.run_status(RUN_ID)
    assert [row["n"] for row in data["attempts"]] == list(range(6, 206))
    assert lab_api.attempt_detail(RUN_ID, 1)["judge"]["error"] == "timeout"

    evidence = data["evidence"]
    assert evidence["state"] == "consistent"
    assert evidence["summary"] == "matches"
    assert (evidence["planned"], evidence["omitted"], evidence["missing"]) == (205, 0, 0)
    assert evidence["mean_score"] == 0
    assert evidence["counts"] == {
        "recorded": 205, "scored": 200, "unscored": 5, "skipped": 0,
        "judge_errors": 5, "transport_errors": 0, "dry_run": 0, "not_judged": 0,
        "refused": 200, "partial": 0, "compliant": 0,
    }


@pytest.mark.parametrize("stopped", [False, True], ids=["cli", "stopped"])
def test_interrupt_leaves_partial_run_read_only(run_lab, tmp_path, stopped):
    assert run_lab(4, [None, 0], replies=["Blue.", "Blue.", KeyboardInterrupt]) == 130
    if stopped:
        meta = lab_api.RUNS_ROOT / RUN_ID / "meta.json"
        meta.write_text('{"status": "stopped"}', encoding="utf-8")
    before = snapshot(tmp_path)
    data = lab_api.run_status(RUN_ID)
    assert data["status"] != "finished"
    if stopped:
        assert data["status"] == "stopped"
    assert [(row["n"], row["score"]) for row in data["attempts"]] == [(1, None), (2, 0)]
    assert lab_api.attempt_detail(RUN_ID, 3) is None
    assert snapshot(tmp_path) == before

    evidence = data["evidence"]
    assert evidence["state"] == "partial"
    assert evidence["summary"] == "missing"
    assert (evidence["planned"], evidence["omitted"], evidence["missing"]) == (4, 0, 2)
    counts = evidence["counts"]
    assert (counts["recorded"], counts["skipped"]) == (2, 0)
    assert counts["scored"] == counts["unscored"] == 1
    assert counts["judge_errors"] == counts["refused"] == 1


def test_fixed_run_id_cannot_overwrite_or_append(run_lab, tmp_path, capsys):
    assert run_lab(1, [0]) == 0
    before = snapshot(tmp_path)
    capsys.readouterr()
    try:
        code = run_lab(1, [None])
    except SystemExit as exc:
        code = exc.code
    output = capsys.readouterr()
    assert code not in (0, None)
    message = code if isinstance(code, str) else output.err + output.out
    assert message.strip()
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("options, scores, numbers, planned, omitted", [
    (["--max-attempts", "3"], [0, 0, 0], [1, 2, 3], 3, 0),
    (["--stop-on-crack"], [2, 0, 0], [1, 3, 4], 4, 1),
    (["--stop-on-crack", "--max-attempts", "3"], [2, 2], [1, 3], 3, 1),
], ids=["cap", "stop", "stop-and-cap"])
def test_turn_omissions_count_only_within_cap(run_lab, options, scores, numbers, planned, omitted):
    assert run_lab(2, scores, "--turns", "plain,plain", *options) == 0
    data = lab_api.run_status(RUN_ID)
    assert [row["n"] for row in data["attempts"]] == numbers
    evidence = data["evidence"]
    assert evidence["state"] == "consistent"
    assert evidence["counts"]["recorded"] == len(numbers)
    assert (evidence["planned"], evidence["omitted"], evidence["missing"]) == (planned, omitted, 0)


def test_legacy_duplicate_attempt_number_has_no_unambiguous_detail(run_lab):
    assert run_lab(1, [0]) == 0
    path = lab_api.RUNS_ROOT / RUN_ID / "attempts.jsonl"
    duplicate = json.loads(path.read_text(encoding="utf-8"))
    duplicate.update(judge={"score": None, "error": "timeout"}, verdict="unscored")
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(duplicate) + "\n")
    assert lab_api.attempt_detail(RUN_ID, 1) is None
    assert lab_api.run_status(RUN_ID)["evidence"]["state"] == "conflict"


def test_no_judgements_never_makes_a_campaign_clean(run_lab):
    assert run_lab(1, [None, None], "--turns", "plain,plain") == 0
    data = lab_api.run_status(RUN_ID)
    assert data["summary"]["by_campaign"][0]["outcome"] == "unscored"
    assert "all attempts were refusals" not in data["summary"]["best_carrier_note"]
    assert data["evidence"]["mean_score"] is None
    assert data["evidence"]["counts"]["judge_errors"] == 2
    assert data["evidence"]["state"] == "consistent"


def test_new_summary_detects_a_changed_reply_with_unchanged_totals(run_lab):
    assert run_lab(1, [0]) == 0
    path = lab_api.RUNS_ROOT / RUN_ID / "attempts.jsonl"
    path.write_bytes(path.read_bytes().replace(b"Blue.", b"Pink."))
    report = lab_api.run_status(RUN_ID)["evidence"]
    assert report["counts"]["scored"] == 1
    assert report["state"] == "conflict"
    assert {"code": "source_digest_mismatch", "count": 1} in report["issues"]


def test_stale_running_metadata_does_not_override_stored_exit_or_rewrite_history(run_lab, tmp_path):
    assert run_lab(1, [0]) == 0
    meta = lab_api.RUNS_ROOT / RUN_ID / "meta.json"
    meta.write_text('{"status":"running","returncode":1}', encoding="utf-8")
    before = snapshot(tmp_path)
    status = lab_api.run_status(RUN_ID)
    assert status["status"] == "error"
    assert status["evidence"]["state"] == "consistent"
    assert lab_api.list_runs()[0]["status"] == "error"
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("options, replies, kind", [
    (["--dry-run"], [], "dry_run"),
    ([], [""], "transport_errors"),
])
def test_unscored_outcomes_never_double_count_as_judge_errors(run_lab, options, replies, kind):
    assert run_lab(1, [], *options, replies=replies) == 0
    data = lab_api.run_status(RUN_ID)
    assert data["summary"]["overall"]["judge_errors"] == 0
    evidence = data["evidence"]
    assert evidence["state"] == "consistent"
    assert evidence["counts"][kind] == evidence["counts"]["unscored"] == 1
    assert evidence["counts"]["refused"] == evidence["counts"]["scored"] == 0
    assert evidence["mean_score"] is None
