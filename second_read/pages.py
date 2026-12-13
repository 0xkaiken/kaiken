"""Standalone review forms and a script-free aggregate report."""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
from string import Template

HERE = Path(__file__).resolve().parent


def _page(label, body, script=""):
    css = (HERE / "paper.css").read_text(encoding="utf-8")
    policy = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"
    if script:
        digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
        policy += f"; script-src 'sha256-{digest}'"
        script = f"<script>{script}</script>"
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{policy}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{label} | Second Read | Kaiken</title>
<style>{css}</style></head>
<body><header><div class="wrap">
<strong class="brand">KAIKEN</strong> Second Read <span>{label}</span>
</div></header>
<main class="wrap">{body}</main>{script}</body></html>
"""


def ballot_page(assignment):
    label = {"a": "Reader A", "b": "Reader B", "referee": "Referee"}[assignment["role"]]
    markup = (HERE / "ballot.html").read_text(encoding="utf-8")
    script = (HERE / "ballot.js").read_text(encoding="utf-8")
    # The HTML parser can terminate even an inert JSON script at a literal closing tag.
    data = json.dumps(assignment, ensure_ascii=True).replace("<", r"\u003c")
    return _page(label, markup + f'<script id="assignment" type="application/json">{data}</script>', script)


def report_page(report):
    r = report
    low, high = r["flip_range"]
    value = str(low) if low == high else f"{low} to {high}"
    if not r["open_cases"]:
        headline = "Verdict flips"
        note = "Every case has a panel score."
    else:
        headline = "Possible verdict flips"
        action = ("The referee abstained. These cases stay open." if r["referee_returned"]
                  else "Give the private referee page to a third reader.")
        note = f"Open cases: {r['open_cases']}. {action} The limits include all possible decisions."
    rows = []
    for judge, row in enumerate(r["matrix"]):
        cells = []
        for panel, count in enumerate(row):
            kind = "flip" if (judge >= 2) != (panel >= 2) else "match" if judge == panel else "near"
            cells.append(f'<td class="{kind if count else "empty"}">{count}</td>')
        rows.append(f'<tr><th scope="row">{judge}</th>{"".join(cells)}</tr>')
    readers = r["readers"]
    both = readers["both_scored"]
    exact = f"{readers['exact']} of {both}" if both else "No pairs"
    same = f"{readers['same_side']} of {both}" if both else "No pairs"
    return _page("Panel report", Template((HERE / "report.html").read_text(encoding="utf-8")).substitute(
        r, headline=headline, note=note, value=value, rows="\n".join(rows),
        exact=exact, same=same, abstained=r["cases"] - both,
        sample="Synthetic example. " if r["demo"] else "",
    ))
