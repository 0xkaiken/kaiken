# Check a saved Carrier Lab run

Use Python 3.11+ from the repository root. The reader uses the standard library
only. It does not import the runner, read environment files, start a server,
send requests, judge responses or modify a run.

For a collection, [save and verify a Lab archive](LAB_ARCHIVES.md). A
single-run receipt cannot tell you if an entire run folder went missing.

## Try it

The samples contain a fixed question about colors and scripted observations.
Run each command separately. The last two deliberately exit `1`.

```sh
python -X utf8 lab_evidence.py examples/lab-results/complete --save lab-receipt.json
python -X utf8 lab_evidence.py examples/lab-results/complete --check lab-receipt.json
python -X utf8 lab_evidence.py examples/lab-results/interrupted
python -X utf8 lab_evidence.py examples/lab-results/reused-id
```

1. `consistent`: four recorded, two scored, one judge error and one transport
   error. Only scores 0 and 1 contribute to the mean of 0.5. The second
   command prints `Receipt matches.` Keep the receipt outside the run.
   `--save` creates a new file and refuses to overwrite one. On repeat visits
   use `--check`, or choose another filename.
2. `partial`: two of four recorded, one scored refusal and one judge error.
   The log explains what survived even though there is no summary.
3. `conflict`: the fourth line repeats attempt 1. Both copies are ambiguous.
   Attempts 2 and 3 fall outside the new one-attempt plan. The saved summary
   reports one attempt, but none can be attributed with confidence.

To test a change that preserves every total, run the standalone checks:

```sh
python -X utf8 -m unittest discover -s tests -p test_lab_evidence.py
```

The receipt test changes `Blue.` to `Pink.` in a temporary copy. `--check`
identifies `attempts.jsonl` and exits `3` even though the file size is unchanged.

## Use your own results

Point the command at an `ab` run directory, usually under
`state/jailbreak_lab/runs/`, or a copy from another machine. Copy the original
bytes, including line endings. In Carrier Lab, select the run in **History**.
The process badge describes the worker. The integrity panel uses the whole
log. The table is a preview of up to 200 recent accepted rows. Once the
worker exits, **Download evidence JSON** saves the same receipt for `--check`.
**Check offline** shows the local command. The history list does not scan
every log to validate its saved summary.

| Exit | Meaning |
| --- | --- |
| `0` | The checked counts and plan agree. This can include a dry run with no scores. |
| `1` | Evidence is partial or conflicting. Even a matching receipt cannot turn partial evidence into a complete run. |
| `2` | Invalid invocation, missing directory or receipt file error. |
| `3` | The receipt differs. Compare the named files with the original snapshot. |

`--json` prints the versioned receipt on stdout. It includes SHA-256 hashes
of the available `manifest.json`, `attempts.jsonl` and `summary.json` files,
counts and issue codes with the first affected line where applicable. It
omits prompts, responses, provider and model names, paths, free-form errors
and run IDs. Keep receipts private too: identical files produce linkable
hashes. A receipt is not a signature. Store a trusted copy separately.

`recorded = scored + unscored + skipped`. Only integer scores 0 through 3
count as judgements. A skip is separate from a dry run, disabled judge,
transport error or failed judge. An invalid line never becomes a zero.
The reader rejects conflicting scores, mismatched identities and out-of-plan
positions. Duplicate numbers have no detail view. Keep the original files
and inspect the indicated lines on a copy. If the log is changing, check
again after the writer exits.

New runs record `planned_attempts` after the attempt cap. `omitted` counts
turns intentionally left out after a recorded campaign stop, not missing
observations. Older short logs can have an unrecorded cap. In that case
`legacy_cap_unknown` leaves the plan and shortfall unknown. No migration or
rewrite is required. New summaries also record `evidence_sha256` for the
manifest and log. For older files, the first receipt pins only what exists
today, not what the original writer saw.

The check reconciles overall counts, score statistics and saved verdict
totals. It also flags unsupported clean campaigns with no judgements. It
does not certify the judge's decisions, rankings, Markdown, console logs,
prompt files, trophies or process metadata. Status and detail reads scan
the full log to detect late duplicates. They retain a small entry per number,
not a full transcript per attempt. There is no automatic repair or replay.

## Why this release

At `e52dc23` I ran the Lab CLI with a fixed question, a local mock returning
"blue" and a scripted judge. The first five judgements timed out. The other
200 had score zero. The summary counted 205 attempts and five judge errors,
but the dashboard calculated progress and unscored counts from its 200-row
preview. It showed 200/205 and zero unscored.

I also interrupted a four-attempt run on the third call. The log kept two
rows, but no summary existed. Reusing a CLI run ID after a three-row dry run
produced row numbers `1, 2, 3, 1`, a one-row summary and a detail view that
opened the first attempt 1 for both entries.

I chose to reconcile saved evidence before comparing runs. A comparison
would inherit the wrong denominators. Raising the preview limit would move
the cutoff and still lose interrupted results. Restarting a run would create
new observations rather than explain what the operator already has. The
dashboard already tracks process exits, and Gauntlet has separate recovery
and reporting. This change concerns only Carrier Lab's `ab` results.

I replayed the same saved files through the new reader. The dashboard showed
205/205, five unscored and a separate 200-row preview. The interrupted log
yielded two accepted rows without inventing a final summary. The mixed log
returned `conflict`, and attempt 1 no longer opened an arbitrary copy.
New CLI runs refuse an occupied result ID before writing prompts or rows.

For the writer-to-dashboard regression checks, use an empty checkout with
the project's test dependencies installed. These tests use temporary
directories and mock both the provider and the judge.

```sh
python -X utf8 -m pytest -q tests/test_lab_evidence_flow.py
node --test tests/test_lab_evidence_ui.js
```
