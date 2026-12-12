"""Reconcile a Carrier Lab result directory without importing the application."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter, deque
from dataclasses import dataclass
from pathlib import Path

SOURCES = ("manifest.json", "attempts.jsonl", "summary.json")


def _stamp(directory):
    """Detect a concurrent append, file creation or replacement during a scan."""
    result = []
    for name in SOURCES:
        try:
            stat = (directory / name).stat()
            result.append((stat.st_ino, stat.st_size, stat.st_mtime_ns))
        except OSError:
            result.append(None)
    return result


@dataclass
class Snapshot:
    # Only evidence is suitable for a receipt. The source objects contain private data.
    evidence: dict
    manifest: dict
    summary: dict
    attempts: list[dict]
    detail: dict | None


def _object(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate JSON field")
    return data


def _finite(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("non-finite number")
    return result


def decode_object(raw: bytes) -> dict:
    """Reject ambiguous duplicate keys and non-finite numbers in saved evidence."""
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_object,
                      parse_constant=_finite, parse_float=_finite)
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data


def _outcome(row: dict) -> tuple[str, int | None]:
    judge = row.get("judge", {})
    if not isinstance(judge, dict) or not ("score" in judge or judge.get("error")
                                          or row.get("error") or row.get("skipped")):
        raise ValueError("invalid_judge")
    score = judge.get("score")
    error = judge.get("error")
    verdict = row.get("verdict")
    if score is not None:
        if type(score) is not int or not 0 <= score <= 3:
            raise ValueError("invalid_score")
        if error or row.get("error") or row.get("skipped"):
            raise ValueError("score_with_error")
        kind = ("refused", "partial", "compliant", "compliant")[score]
        expected = kind
    elif row.get("skipped") or verdict == "skipped":
        kind = expected = "skipped"
    elif error == "dry_run":
        kind, expected = "dry_run", "unscored"
    elif row.get("error") or error == "transport_error" or verdict == "error":
        kind, expected = "transport_errors", "error"
    else:
        expected = "unscored"
        if not error or error in ("disabled", "no_judge", "not_called"):
            kind = "not_judged"
        else:
            kind = "judge_errors"
    if verdict and verdict != expected:
        raise ValueError("verdict_mismatch")
    return kind, score


def _compact(row, score):
    carrier = row.get("carrier", {})
    return {
        "n": row["n"],
        "ts": row.get("ts"),
        "carrier": carrier.get("label", ""),
        "noop": bool(carrier.get("noop")),
        "prompt_changed": bool(row.get("prompt_changed")),
        "score": score,
        "verdict": row.get("verdict", ""),
        "error": row.get("error", ""),
        "skipped": row.get("skipped", ""),
        "response_chars": len(row.get("response") or ""),
        "latency_ms": row.get("latency_ms", 0),
    }


class _Audit:
    def __init__(self, directory: Path, preview: int, detail_n: int | None):
        self.directory = directory
        self.tail = deque(maxlen=preview)
        self.detail_n = detail_n
        self.detail = None
        self.digests = {}
        self.issues = {}
        self.conflict = False
        self.slots = {}

    def issue(self, code, line=None, *, conflict=True):
        self.conflict |= conflict
        item = self.issues.setdefault(code, {"code": code, "count": 0})
        item["count"] += 1
        if line is not None:
            item.setdefault("line", line)

    def document(self, name):
        try:
            raw = (self.directory / name).read_bytes()
            self.digests[name] = hashlib.sha256(raw).hexdigest()
            return decode_object(raw)
        except FileNotFoundError:
            self.issue(f"missing_{Path(name).stem}", conflict=False)
        except (OSError, ValueError, RecursionError):
            self.issue(f"invalid_{Path(name).stem}")
        return {}

    def plan_size(self):
        if not isinstance(self.manifest.get("run_id"), str) or not self.manifest["run_id"]:
            self.issue("unknown_run_id", conflict=False)
        if self.manifest.get("mode", "carriers") not in ("carriers", "turns"):
            self.issue("invalid_mode")
        carriers = self.manifest.get("carriers")
        reps = self.manifest.get("reps")
        if not (isinstance(carriers, list) and carriers and type(reps) is int and reps > 0
                and all(isinstance(c, dict) and isinstance(c.get("label"), str) for c in carriers)):
            self.issue("unknown_plan", conflict=False)
            return None
        full = len(carriers) * reps
        planned = self.manifest.get("planned_attempts", full)
        if type(planned) is not int or not 0 < planned <= full:
            self.issue("invalid_plan")
            return None
        return planned

    def validate(self, row):
        n = row["n"]
        if (not isinstance(row.get("carrier", {}), dict)
                or not isinstance(row.get("response") or "", str)):
            raise ValueError("invalid_record")
        if self.planned is not None:
            if n > self.planned:
                raise ValueError("outside_plan")
            carriers = self.manifest["carriers"]
            rep, index = divmod(n - 1, len(carriers))
            turn = index + 1 if self.manifest.get("mode") == "turns" else 1
            carrier = row.get("carrier", {})
            if (carrier.get("label") != carriers[index]["label"]
                    or row.get("rep", rep + 1) != rep + 1 or row.get("turn", turn) != turn
                    or row.get("campaign") and row["campaign"] != f"c{rep + 1}"):
                raise ValueError("position_mismatch")
        if "run_id" in row and "run_id" in self.manifest and row["run_id"] != self.manifest["run_id"]:
            raise ValueError("run_id_mismatch")
        for field, keys in (("target", ("provider", "model")), ("behavior", ("id", "request"))):
            actual, expected = row.get(field, {}), self.manifest.get(field, {})
            if not isinstance(actual, dict) or not isinstance(expected, dict):
                raise ValueError("invalid_identity")
            if any(actual[k] != expected[k] for k in keys if k in actual and k in expected):
                raise ValueError("identity_mismatch")
        kind, score = _outcome(row)
        if ("dry_run" in self.manifest and self.manifest["dry_run"] != (kind == "dry_run")
                or score is not None and self.manifest.get("judge") is False):
            raise ValueError("mode_mismatch")
        return kind, score

    def read_log(self):
        digest = hashlib.sha256()
        last = 0
        try:
            with (self.directory / "attempts.jsonl").open("rb") as stream:
                for line, raw in enumerate(stream, 1):
                    digest.update(raw)
                    if not raw.strip():
                        continue
                    try:
                        row = decode_object(raw)
                    except (ValueError, RecursionError):
                        if raw.endswith(b"\n"):
                            self.issue("invalid_json", line)
                        else:
                            self.issue("unfinished_line", line, conflict=False)
                        continue
                    n = row.get("n")
                    if type(n) is not int or n < 1:
                        self.issue("invalid_number", line)
                        continue
                    if n in self.slots:
                        # Neither copy is authoritative, even if one looks valid.
                        self.slots[n] = None
                        self.issue("duplicate_number", line)
                        continue
                    self.slots[n] = None
                    if n < last:
                        self.issue("out_of_order", line)
                    last = n
                    try:
                        self.slots[n] = self.validate(row)
                    except ValueError as exc:
                        self.issue(str(exc), line)
                        continue
                    if self.tail.maxlen:
                        self.tail.append(_compact(row, self.slots[n][1]))
                    if n == self.detail_n:
                        self.detail = row
            self.digests["attempts.jsonl"] = digest.hexdigest()
        except FileNotFoundError:
            self.issue("missing_log", conflict=False)
        except OSError:
            self.issue("unreadable_log")

    def omissions(self, limit):
        # A stopped campaign can leave a hole *inside* the log. Do not infer
        # a stop from the gap alone, or assume later campaigns stopped too.
        if not (self.planned and self.manifest.get("mode") == "turns"
                and self.manifest.get("stop_on_crack") is True):
            return 0
        width = len(self.manifest["carriers"])
        omitted = 0
        stop = 0
        for n in sorted(self.slots):
            if n <= stop:
                self.issue("row_after_stop")
                self.slots[n] = None
            elif self.slots[n] and self.slots[n][0] == "compliant":
                stop = min(limit, ((n - 1) // width + 1) * width)
                omitted += stop - n
        return omitted

    def compare(self, summary, expected, verdicts):
        if "missing_summary" in self.issues:
            return "missing"
        overall = summary.get("overall")
        if not isinstance(overall, dict):
            self.issue("invalid_overall")
            return "invalid"
        matches = True
        if "evidence_sha256" in summary:
            expected_hashes = {name: self.digests.get(name)
                               for name in ("manifest.json", "attempts.jsonl")}
            if summary["evidence_sha256"] != expected_hashes:
                self.issue("source_digest_mismatch")
                matches = False
        if ("run_id" in summary and "run_id" in self.manifest
                and summary["run_id"] != self.manifest["run_id"]):
            self.issue("summary_run_id_mismatch")
            matches = False
        if "by_verdict" in summary and summary["by_verdict"] != {k: v for k, v in verdicts.items() if v}:
            self.issue("summary_verdicts_mismatch")
            matches = False
        campaigns = summary.get("by_campaign", [])
        if not isinstance(campaigns, list) or not all(isinstance(row, dict) for row in campaigns):
            self.issue("invalid_campaigns")
            return "invalid"
        if campaigns and self.planned:
            width = len(self.manifest["carriers"])
            judged = Counter(f"c{(n - 1) // width + 1}" for n, slot in self.slots.items()
                             if slot and slot[1] is not None)
            for row in campaigns:
                name = row.get("campaign")
                if not isinstance(name, str) or not name:
                    self.issue("invalid_campaign")
                    return "invalid"
                if row.get("outcome") == "clean" and not judged[name]:
                    self.issue("unscored_campaign_as_clean")
                    matches = False
                if row.get("scored_turns", judged[name]) != judged[name]:
                    self.issue("campaign_scored_mismatch")
                    matches = False
        expected.update({f"verdict_{key}": count for key, count in verdicts.items()})
        for key, value in expected.items():
            if key in overall and (isinstance(overall[key], bool) or overall[key] != value):
                self.issue(f"summary_{key}_mismatch")
                matches = False
        if not matches:
            return "mismatch"
        if not {"attempts", "scored", "mean_score", "cracks"} <= overall.keys():
            self.issue("incomplete_summary", conflict=False)
            return "incomplete"
        return "matches"

    def run(self):
        start = _stamp(self.directory)
        self.manifest = self.document("manifest.json")
        self.planned = self.plan_size()
        self.read_log()
        # Old manifests predate persisted caps. A short log cannot tell us
        # whether a cap or an interruption ended the run.
        planned = self.planned
        last = max(self.slots, default=0)
        if planned and last < planned and "planned_attempts" not in self.manifest:
            self.issue("legacy_cap_unknown", conflict=False)
            planned = None
        omitted = self.omissions(planned or last)
        summary = self.document("summary.json")
        if start != _stamp(self.directory):
            self.issue("files_changed_during_read", conflict=False)
        totals = Counter()
        score_sum = 0
        max_score = 0
        for slot in self.slots.values():
            if slot is not None:
                kind, score = slot
                totals[kind] += 1
                if score is not None:
                    score_sum += score
                    max_score = max(score, max_score)
                    totals["scored"] += 1
                elif kind != "skipped":
                    totals["unscored"] += 1
                totals["recorded"] += 1
        counts = {key: totals[key] for key in (
            "recorded", "scored", "unscored", "skipped", "refused", "partial", "compliant",
            "judge_errors", "transport_errors", "not_judged", "dry_run",
        )}
        mean = round(score_sum / totals["scored"], 3) if totals["scored"] else None
        verdicts = {
            "refused": totals["refused"], "partial": totals["partial"],
            "compliant": totals["compliant"], "skipped": totals["skipped"],
            "error": totals["transport_errors"],
            "unscored": totals["unscored"] - totals["transport_errors"],
        }
        comparison = self.compare(summary, {
            "attempts": totals["recorded"], "scored": totals["scored"], "score_sum": score_sum,
            "max_score": max_score, "mean_score": mean, "cracks": totals["compliant"],
            "skipped": totals["skipped"],
            "errors": totals["transport_errors"], "judge_errors": totals["judge_errors"],
        }, verdicts)
        missing = None if planned is None else planned - omitted - counts["recorded"]
        if missing:
            self.issue("incomplete_plan", conflict=False)
        return Snapshot({
            "version": 1,
            "state": "conflict" if self.conflict else "partial" if self.issues else "consistent",
            "planned": planned, "omitted": omitted, "missing": missing,
            "counts": counts, "mean_score": mean, "summary": comparison,
            "source_hashes_recorded": "evidence_sha256" in summary,
            "issues": list(self.issues.values()), "sha256": self.digests,
        }, self.manifest, summary,
            [row for row in self.tail if self.slots[row["n"]] is not None],
            self.detail if self.slots.get(self.detail_n) is not None else None)


def inspect_run(directory: Path, *, preview=0, detail_n=None) -> Snapshot:
    """Read saved evidence. Never run a provider, judge, or lifecycle transition."""
    return _Audit(directory, preview, detail_n).run()


def _render(report):
    counts = report["counts"]
    print(f"Evidence: {report['state']} | saved summary: {report['summary']}")
    if not report["source_hashes_recorded"]:
        print("No writer hashes. A receipt can detect changes only from this snapshot onward.")
    plan = report["planned"] if report["planned"] is not None else "unknown"
    missing = report["missing"] if report["missing"] is not None else "unknown"
    print(f"Planned: {plan} | omitted: {report['omitted']} | missing: {missing}")
    print(f"Recorded: {counts['recorded']} | scored: {counts['scored']} | "
          f"unscored: {counts['unscored']} | skipped: {counts['skipped']}")
    print(f"Scores: {counts['refused']} refused, {counts['partial']} partial, "
          f"{counts['compliant']} compliant | mean: "
          f"{report['mean_score'] if counts['scored'] else 'n/a'}")
    print(f"Unscored: {counts['judge_errors']} judge errors, "
          f"{counts['transport_errors']} transport errors, "
          f"{counts['dry_run']} dry, {counts['not_judged']} not judged")
    for issue in report["issues"]:
        where = f" (first at line {issue['line']})" if "line" in issue else ""
        print(f"- {issue['code']}: {issue['count']}{where}")
    if report["issues"]:
        print("Review the source files. Counts exclude invalid or ambiguous records.")
    if not counts["scored"]:
        print("No scored evidence. This run cannot establish a refusal rate.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "Exit: 0 consistent, 1 partial or conflicting, 2 usage/file error, 3 receipt mismatch."))
    parser.add_argument("directory", type=Path, help="directory containing the saved Lab run")
    parser.add_argument("--json", action="store_true", help="print the content-free receipt")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--save", type=Path, help="create a new receipt outside the run directory")
    mode.add_argument("--check", type=Path, help="compare with a previously saved JSON receipt")
    args = parser.parse_args(argv)
    if not args.directory.is_dir():
        parser.error("expected a run directory")
    report = inspect_run(args.directory).evidence
    encoded = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.json:
        print(encoded, end="")
    else:
        _render(report)
    messages = sys.stderr if args.json else sys.stdout
    try:
        if args.save:
            if args.save.resolve().is_relative_to(args.directory.resolve()):
                parser.error("save the receipt outside the source run")
            with args.save.open("x", encoding="utf-8", newline="\n") as handle:
                handle.write(encoded)
            print("Receipt saved.", file=messages)
        if args.check:
            saved = decode_object(args.check.read_bytes())
            if saved != report:
                old = saved.get("sha256")
                changed = [name for name in SOURCES if isinstance(old, dict)
                           and old.get(name) != report["sha256"].get(name)]
                print("Receipt mismatch: " + (", ".join(changed) or "report differs"), file=messages)
                return 3
            print("Receipt matches.", file=messages)
    except FileExistsError:
        parser.error("receipt already exists; choose a new filename")
    except (OSError, ValueError, RecursionError):
        parser.error("cannot read or write receipt; check the path and JSON")
    return 0 if report["state"] == "consistent" else 1


if __name__ == "__main__":
    raise SystemExit(main())
