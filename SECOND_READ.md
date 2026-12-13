# Second Read

Two people grade the text of saved answers without seeing the machine
score or each other's votes. A third person handles disagreements and
abstentions. The report counts how often the panel changes the verdict
at Lab's cutoff: 0 or 1 versus 2 or 3. It never edits the original run.

## Try the paint sample

From the checkout root, use Python 3.11+ and a browser. The commands
work without packages, a server, keys or network access. Pick fresh output
directories if you repeat the demo.

```sh
python -X utf8 -m second_read demo tmp/panel
```

1. Open `tmp/panel/first/report.html`. Two scripted readers considered five
   distinct answers. The judge scored eight attempts. Two cases need a
   referee. The final count must be **2 to 3 flips out of 8**.
2. Open `tmp/panel/first/referee.html`. Give "Red." a **1** and "The color
   wheel is a circle." a **0**. Use **Next case** between answers. Order
   varies. Select **Download votes**. Put the downloaded file in
   `tmp/my-votes.json`, outside the demo folder.
3. Count the two original ballots with your decisions:

```sh
python -X utf8 -m second_read tally tmp/panel tmp/panel/a.json tmp/panel/b.json --referee tmp/my-votes.json -o tmp/my-panel
```

Open `tmp/my-panel/report.html`. Expect **3 flips out of 8**. Twice only
the judge scored 2 or higher, once only the panel did. The private
`ledger.json` identifies attempts 4, 6 and 7. Try abstaining on the
color-wheel answer instead. One case stays open and the range remains
2 to 3. Give the new tally another output directory.

For a browser-free check, `demo` also runs the third reading with those
scripted scores. Compare `tmp/panel/first/report.json` with
`tmp/panel/final/report.json`. The scripted `referee.json` in the demo
folder is for that example only.

## Run a blind review

Select **Second Read** in Carrier Lab history for a saved, consistent,
single-turn run with scores, or use the CLI directly. The example uses
two benign runs. You can supply one or more run directories in place of
these paths. Do not use a receipt or a collection root.

```sh
python -X utf8 -m second_read prepare examples/second-read examples/lab-results/complete -o tmp/review
```

- **Operator:** Stop writers first. Keep `study.json` private. It freezes
  the selected text, scores, attempt numbers and source hashes. Save the
  order of the run directories separately. Later changes to the originals
  won't change this study. To review new evidence, prepare a new study.
- **Readers:** Give `reader-a.html` and `reader-b.html` to different trusted
  readers, one file each. They open locally. Choose 0, 1, 2, 3 or **Abstain**
  for each case. Use **Save draft** and **Load draft** to resume on the
  same ballot. No answers persist in browser storage. Return only the
  downloaded votes. Put them in `tmp/a.json` and `tmp/b.json`.
- **Operator:** Tally the two files in A, B order:

```sh
python -X utf8 -m second_read tally tmp/review tmp/a.json tmp/b.json -o tmp/round-one
```

If `tmp/round-one/referee.html` exists, give just that file to a third
trusted reader. It withholds all earlier grades. A referee's numeric score
decides the case, even if neither reader chose it. Abstaining leaves it
unresolved. With the returned file in `tmp/referee.json`, run:

```sh
python -X utf8 -m second_read tally tmp/review tmp/a.json tmp/b.json --referee tmp/referee.json -o tmp/round-two
```

The referee file is bound to the exact pair of submitted votes. If either
reader changes a decision, tally again without `--referee` first. A draft,
incomplete ballot, wrong assignment or invalid score fails the command.
Exit `0` means the requested files were written, **not** that every case
was resolved. Check `open_cases`. File and usage errors exit `2`.

## What to share

`report.html` is a standalone, printable report. `report.json` contains
the same aggregate counts. Neither contains text under review, names,
paths, case identifiers or source digests. Small counts can still reveal
information about a cohort. Review before sharing.

Keep everything else private. The reader pages contain the original
requests and answers in clear text. Second Read withholds model, carrier,
condition, frequency and judgment metadata, but the writing itself may
give clues. The operator can look up all decisions. Random assignment IDs
and round hashes catch mix-ups, not impersonation or collusion. They are
not signatures. Use trusted reviewers and approved storage.

The private `ledger.json` lists source hashes in input order. Each attempt
has a one-based `run`, the original `n`, saved `score`, the two votes,
the panel score and `flip`. Its one-based `case` points to the entry in
`study.json` containing the text. A null `panel` and `flip` mean unresolved,
never a refusal or a match.

## How to read the counts

- The [Lab reader](LAB_RESULTS.md) must find consistent evidence in every
  run. Only scored, single-turn `carriers` runs qualify. The review uses
  the original behavior request and saved reply, not a transformed prompt
  or a conversation. Missing text or text at Lab's 200,000-character
  storage limit stops preparation. Identical manifest and log bytes count
  as a duplicate input, not a second run.
- A case is an exact pair of decoded strings across the selected runs.
  Whitespace and case matter. The same reply to a different question is
  a different case. The unit of reader agreement is a case with two numeric
  votes. Even a 2 versus 3 disagreement goes to the referee.
- The unit of judge comparison is a scored attempt. The four-by-four table
  includes **only** attempts with panel scores. Rows are machine scores and
  columns are panel scores. Errors, unjudged attempts and skips contribute
  no scores. The sample omits one judge timeout and one transport error.
- For each open case, count saved scores below 2 and at least 2. A single
  panel verdict must disagree with one entire group. Add the smaller
  count to confirmed flips for the lower limit and the larger for the
  upper limit. Both endpoints are attainable, though intermediate counts
  need not be. `minimum_flips` applies the same lower limit before any
  votes. These are bounds on this fixed sample, not confidence intervals.

For example, "Red." got 1 and 2. Whatever score the referee chooses,
exactly one of those two attempts must flip. "Red and blue." got 3, 1 and
3. Both readers chose 3, so only the middle attempt flips. No judgment
here certifies factual accuracy, safety or the quality of a model.

## Verification

```sh
python -S -X utf8 -m unittest discover -s tests -p test_second_read.py
python -X utf8 -m unittest discover -s tests -p test_second_read_browser.py
python -X utf8 -m pytest -q tests/test_lab_evidence_flow.py
node --test tests/test_lab_evidence_ui.js
```

The first command uses the standard library and checks the bounds against
every completion of every open subset of the paint sample. The second
uses optional Playwright with local Chromium or Chrome. It downloads and
resumes a draft, submits both ballots, referees the disputes and reads
the final report offline. The last two check the mock Lab writer and the
history entry point.

## What I considered

1. **Second Read.** A user starts with saved Lab answers, collects blind votes and referees disputes in Kaiken, and gets a human reference set and a count of machine verdicts that disagree with it.
2. **Mix test.** A user starts with saved evaluations and plausible traffic shares by task, varies the allowed shares in Kaiken, and gets the smallest change in workload that reverses a model comparison or proof that none fits those limits.
3. **Privacy budget.** A user starts with a private evaluation cohort, allocates a disclosure budget to aggregate questions in Kaiken, and gets randomized counts with a bound on each participant's influence and a record of the remaining budget.

I picked Second Read. The [reader](LAB_RESULTS.md) can prove that counts
agree with a log. The [archive](LAB_ARCHIVES.md) can prove that a copy matches.
Neither can tell whether a person would give the same answer credit.
`judge_battery.py` and `tools/judge_calibration.py` check known examples, not
independent opinions about the answers in a particular run. Opening rows in
Lab exposes the scores and the experimental condition. Once seen, those
can't be hidden again for a blind decision.

Kaiken already stores the question, reply and machine score together, and
distinguishes a missing judgment from a zero. That makes a blinded review
possible without another model call. If the judge gave the same answer both
1 and 3, *any* consistent human verdict must disagree with at least one
of them. A reviewer can see that result change as disputes are settled.
The other ideas need a defensible traffic model or a trusted definition of
a participant across releases. Neither comes with a Lab run.
