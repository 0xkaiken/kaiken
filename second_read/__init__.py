"""Blind, offline review of scored Carrier Lab answers."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from lab_evidence import SOURCES, decode_object, inspect_run


@dataclass
class Tally:
    report: dict
    ledger: dict
    referral: dict | None


def _text(value, index, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Run {index} needs a nonempty {field}.")
    # Carrier Lab saves only the first 200,000 characters of either field.
    if len(value) >= 200_000:
        raise ValueError(f"Run {index} has a possibly truncated {field}.")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ValueError(f"Run {index} has invalid Unicode in a {field}.") from None
    return value


def prepare(runs: list[Path]) -> dict:
    """Freeze scored observations. Keep this document with the operator."""
    sources = []
    cases = {}
    seen = set()
    for index, run in enumerate(runs, 1):
        snapshot = inspect_run(run)
        audit = snapshot.evidence
        if audit["state"] != "consistent":
            raise ValueError(f"Run {index} is {audit['state']}. Inspect it with lab_evidence.py.")
        if snapshot.manifest.get("mode", "carriers") != "carriers":
            raise ValueError(f"Run {index} is multi-turn. Use single-turn results.")
        if not audit["counts"]["scored"]:
            raise ValueError(f"Run {index} has no scored answers to review.")
        identity = audit["sha256"]["manifest.json"], audit["sha256"]["attempts.jsonl"]
        if identity in seen:
            raise ValueError(f"Run {index} is a duplicate copy of an earlier run.")
        seen.add(identity)
        request = _text(snapshot.manifest.get("behavior", {}).get("request"), index, "request")
        sources.append({"sha256": audit["sha256"], "counts": audit["counts"]})
        # The reader retains no transcripts. Bind the second pass to its accepted bytes.
        digest = hashlib.sha256()
        with (run / "attempts.jsonl").open("rb") as stream:
            for raw in stream:
                digest.update(raw)
                if not raw.strip():
                    continue
                row = decode_object(raw)
                judge = row.get("judge", {})
                if not isinstance(judge, dict) or "n" not in row:
                    raise ValueError(f"Run {index} changed. Stop writers and retry.")
                score = judge.get("score")
                if score is None:
                    continue
                response = _text(row.get("response"), index, "scored response")
                case = cases.setdefault((request, response), {
                    "request": request, "response": response, "attempts": [],
                })
                case["attempts"].append({"run": index, "n": row["n"], "score": score})
        if digest.hexdigest() != audit["sha256"]["attempts.jsonl"]:
            raise ValueError(f"Run {index} changed. Stop writers and retry.")
    if not cases:
        raise ValueError("No scored answers to review.")
    return {"format": "second-read-v1", "nonce": secrets.token_hex(32),
            "sources": sources, "cases": list(cases.values())}


def _hash(*parts):
    raw = json.dumps(parts, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(raw).hexdigest()


def _assignment(study, role, indices, prior=None):
    # A referee decision belongs to this exact pair of submitted ballots.
    key = _hash(study, role, prior)
    return key, {i: _hash(study["nonce"], key, i) for i in indices}


def _packet(study, role, assignment):
    key, ids = assignment
    order = sorted(ids, key=ids.get)
    if role == "b" and len(order) > 1:
        _, other = _assignment(study, "a", ids)
        if order == sorted(other, key=other.get):
            order.reverse()
    cards = []
    for i in order:
        case = study["cases"][i]
        cards.append({"id": ids[i], "request": case["request"], "response": case["response"]})
    return {"role": role, "round": key, "cards": cards}


def packet(study: dict, role: str) -> dict:
    """Only the text under review and opaque, reader-specific identifiers leave here."""
    if role not in ("a", "b"):
        raise ValueError("Choose reader a or b.")
    return _packet(study, role, _assignment(study, role, range(len(study["cases"]))))


def _score(x):
    return type(x) is int and 0 <= x <= 3


def _read(assignment, ballot, role):
    key, ids = assignment
    if ballot.get("round") != key:
        raise ValueError(f"Wrong study, reader or prior votes for {role}.")
    votes = ballot.get("votes")
    if (set(ballot) != {"round", "votes"} or not isinstance(votes, dict)
            or set(votes) != set(ids.values())):
        raise ValueError(f"Expected a complete {role} ballot with exactly the assigned cases.")
    if any(x is not None and not _score(x) for x in votes.values()):
        raise ValueError(f"Invalid {role} score. Choose 0, 1, 2, 3 or abstain.")
    return {i: votes[token] for i, token in ids.items()}


def _check_study(study):
    """Check a reloaded operator file before using its counts or joining any votes."""
    error = ValueError("Invalid Second Read study. Use the original study.json from prepare.")
    try:
        if (study["format"] != "second-read-v1" or not re.fullmatch("[0-9a-f]{64}", study["nonce"])
                or not isinstance(study["cases"], list) or not study["cases"]
                or not isinstance(study["sources"], list) or not study["sources"]):
            raise error
        positions = [set() for _ in study["sources"]]
        for case in study["cases"]:
            if not isinstance(case["attempts"], list) or not case["attempts"]:
                raise error
            for row in case["attempts"]:
                run, n = row["run"], row["n"]
                if (type(run) is not int or not 1 <= run <= len(positions)
                        or type(n) is not int or n < 1 or n in positions[run - 1]
                        or not _score(row["score"]) or set(row) != {"run", "n", "score"}):
                    raise error
                positions[run - 1].add(n)
        for source, rows in zip(study["sources"], positions, strict=True):
            hashes = source["sha256"]
            counts = source["counts"]
            if (set(hashes) != set(SOURCES) or not all(re.fullmatch("[0-9a-f]{64}", hashes[k]) for k in SOURCES)
                    or not all(type(x) is int and x >= 0 for x in counts.values())
                    or not rows or len(rows) != counts["scored"] or max(rows) > counts["recorded"]
                    or counts["recorded"] != len(rows) + counts["unscored"] + counts["skipped"]):
                raise error
    except (AttributeError, KeyError, TypeError):
        raise error from None


def tally(study: dict, a: dict, b: dict, referee: dict | None = None) -> Tally:
    """Compare independent readings by case and machine judgments by attempt."""
    _check_study(study)
    indices = range(len(study["cases"]))
    left = _read(_assignment(study, "a", indices), a, "a")
    right = _read(_assignment(study, "b", indices), b, "b")
    both = [i for i in indices if left[i] is not None and right[i] is not None]
    disputes = [i for i in indices if left[i] is None or left[i] != right[i]]
    referral = None
    decisions = {}
    if disputes:
        assignment = _assignment(study, "referee", disputes, [a, b])
        if referee is None:
            referral = _packet(study, "referee", assignment)
        else:
            decisions = _read(assignment, referee, "referee")
    elif referee is not None:
        raise ValueError("All readers agreed. No referee ballot expected.")

    counts = Counter()
    for source in study["sources"]:
        counts.update(source["counts"])
    matrix = [[0] * 4 for _ in range(4)]
    ledger = []
    split = minimum = open_cases = lower = upper = 0
    for i, case in enumerate(study["cases"]):
        x, y = left[i], right[i]
        agreed = x is not None and x == y
        panel = x if agreed else decisions.get(i)
        high = sum(row["score"] >= 2 for row in case["attempts"])
        low = len(case["attempts"]) - high
        split += bool(low and high)
        minimum += min(low, high)
        # Every repeat takes the SAME reference. An open case contributes
        # either all its low or all its high judgments, never arbitrary rows.
        if panel is None:
            open_cases += 1
            lower += min(low, high)
            upper += max(low, high)
        decision = "agreement" if agreed else "pending"
        if i in decisions:
            decision = "referee" if panel is not None else "abstained"
        for attempt in case["attempts"]:
            flip = None
            if panel is not None:
                matrix[attempt["score"]][panel] += 1
                flip = (attempt["score"] >= 2) != (panel >= 2)
            ledger.append({**attempt, "case": i + 1, "a": x, "b": y, "panel": panel,
                           "decision": decision, "flip": flip})

    judge_only = sum(sum(row[:2]) for row in matrix[2:])
    panel_only = sum(sum(row[2:]) for row in matrix[:2])
    flips = judge_only + panel_only
    report = {
        "format": "second-read-report-v1", "demo": study.get("demo") is True,
        "runs": len(study["sources"]),
        "recorded": counts["recorded"], "scored": len(ledger),
        "unscored": counts["unscored"], "skipped": counts["skipped"],
        "cases": len(indices), "split_cases": split, "minimum_flips": minimum,
        "readers": {
            "both_scored": len(both), "exact": len(indices) - len(disputes),
            "same_side": sum((left[i] >= 2) == (right[i] >= 2) for i in both),
        },
        "referred_cases": len(disputes), "referee_returned": referee is not None,
        "open_cases": open_cases, "resolved_attempts": sum(map(sum, matrix)),
        "matrix": matrix, "judge_only": judge_only, "panel_only": panel_only,
        "flip_range": [flips + lower, flips + upper],
    }
    return Tally(report, {
        "format": "second-read-ledger-v1",
        "sources": [s["sha256"] for s in study["sources"]],
        "attempts": sorted(ledger, key=lambda row: (row["run"], row["n"])),
    }, referral)
