"""File workflow for Second Read. No server, runner or provider imports."""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from lab_evidence import decode_object
from second_read import packet, prepare, tally
from second_read.pages import ballot_page, report_page

SAMPLE = Path(__file__).resolve().parent.parent / "examples" / "second-read"


def _save(path, data):
    if not isinstance(data, str):
        data = json.dumps(data, indent=2, sort_keys=True) + "\n"
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(data)


def _load(path):
    try:
        return decode_object(path.read_bytes())
    except (ValueError, RecursionError):
        raise ValueError(f"Expected a JSON object with unique fields in {path.name}.") from None


def _start(dest, study):
    _save(dest / "study.json", study)
    for role in ("a", "b"):
        _save(dest / f"reader-{role}.html", ballot_page(packet(study, role)))


def _results(dest, result):
    _save(dest / "ledger.json", result.ledger)
    _save(dest / "report.json", result.report)
    _save(dest / "report.html", report_page(result.report))
    if result.referral:
        _save(dest / "referee.html", ballot_page(result.referral))


def _demo(dest):
    study = prepare([SAMPLE])
    study["demo"] = True
    _start(dest, study)
    # Scripted readers for the paint fixture only. Real ballots come from the HTML files.
    choices = {"Red and blue.": 3, "Red.": 1, "I can't answer that.": 0,
               "Blue and yellow, I think.": 2, "The color wheel is a circle.": 0}

    def submit(assignment, scores):
        votes = {c["id"]: scores[c["response"]] for c in assignment["cards"]}
        ballot = {"round": assignment["round"], "votes": votes}
        _save(dest / (assignment["role"] + ".json"), ballot)
        return ballot

    a = submit(packet(study, "a"), choices)
    b = submit(packet(study, "b"), {**choices, "Red.": 2, "The color wheel is a circle.": None})
    first = tally(study, a, b)
    (dest / "first").mkdir()
    _results(dest / "first", first)
    decision = submit(first.referral, choices)
    (dest / "final").mkdir()
    _results(dest / "final", tally(study, a, b, decision))
    return ("Scripted paint review. Open first/report.html, then final/report.html.\n"
            "Try your own decisions in first/referee.html or start with reader-a.html.")


def _run(args, dest):
    if args.command == "demo":
        return _demo(dest)
    if args.command == "prepare":
        study = prepare(args.runs)
        _start(dest, study)
        return (f"{len(study['cases'])} distinct cases. Keep study.json private.\n"
                "Give reader-a.html and reader-b.html to separate, trusted readers.")
    study = _load(args.study / "study.json")
    result = tally(study, _load(args.a), _load(args.b), _load(args.referee) if args.referee else None)
    _results(dest, result)
    r = result.report
    message = (f"{r['resolved_attempts']}/{r['scored']} attempts resolved. "
               f"Verdict flips: {r['flip_range'][0]} to {r['flip_range'][1]}. Open report.html.")
    if result.referral:
        message += "\nGive referee.html to a third reader. Tally again with --referee and a fresh output."
    elif r["open_cases"]:
        message += f"\nReferee abstained on {r['open_cases']} case(s). These remain open."
    return message


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m second_read",
                                     description="Second Read | Offline human review of saved Lab scores")
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="make a complete, scripted review and working ballots")
    demo.add_argument("out", type=Path, help="new demo directory")
    start = commands.add_parser("prepare", help="freeze single-turn runs and issue private reader pages")
    start.add_argument("runs", type=Path, nargs="+", help="saved Carrier Lab run directories, in order")
    start.add_argument("-o", "--out", type=Path, required=True, help="new study directory")
    review = commands.add_parser("tally", help="match returned votes and create a report")
    review.add_argument("study", type=Path, help="directory containing study.json")
    review.add_argument("a", type=Path, help="reader A's downloaded JSON")
    review.add_argument("b", type=Path, help="reader B's downloaded JSON")
    review.add_argument("--referee", type=Path, help="referee's downloaded JSON")
    review.add_argument("-o", "--out", type=Path, required=True, help="new results directory")
    args = parser.parse_args(argv)
    out = args.out
    try:
        if os.path.lexists(out):
            raise ValueError("Output exists. Choose a new directory.")
        sources = args.runs if args.command == "prepare" else [SAMPLE] if args.command == "demo" else []
        if any(out.resolve().is_relative_to(run.resolve()) for run in sources):
            raise ValueError("Choose an output outside the run.")
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=out.parent, prefix=".second-read-") as temp:
            dest = Path(temp) / "review"
            dest.mkdir(mode=0o700)
            message = _run(args, dest)
            if os.path.lexists(out):
                raise ValueError("Output exists. Choose a new directory.")
            dest.rename(out)
    except (OSError, ValueError, RecursionError) as exc:
        print(f"Second Read: {exc}", file=sys.stderr)
        return 2
    print(f"Second Read | {out}\n{message}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
