# Verify a copy of saved Lab results

Use this when moving Carrier Lab results to another disk or checking a
restored collection. The archive preserves the evidence used by the
[single-run reader](LAB_RESULTS.md). It does not resume or repeat evaluations.
Python 3.11+ is enough. No server, keys or installed packages are required.

## Try a restore

From a clean checkout, use the three fixed color-question examples. Skip
`mkdir tmp` if that directory already exists. Pick new output names if
you repeat the demo.

```sh
mkdir tmp
python -X utf8 lab_archive.py save examples/lab-results tmp/lab-backup
python -X utf8 lab_archive.py verify tmp/lab-backup
python -X utf8 lab_archive.py restore tmp/lab-backup tmp/lab-restored
python -X utf8 lab_evidence.py tmp/lab-restored/interrupted
```

The archive commands each exit `0` and report **3 run folders, 8 files**.
The copy is exact. The underlying runs are still one consistent, one partial
and one conflicting. The final command exits `1` because the interrupted run
still has only two of four planned observations. The restore did not invent
a summary or fill the gaps.

Now make a second copy with just the complete run. This leaves both the
archive and the restored tree untouched.

```sh
python -c "from shutil import copytree; copytree('examples/lab-results/complete', 'tmp/short-copy/complete')"
python -X utf8 lab_archive.py verify tmp/lab-backup --runs tmp/short-copy
```

Expect exit `3` and two `missing_run` entries, `interrupted` and `reused-id`.
The one remaining run is consistent. Checking only that run would miss
both omissions.

## Moving real evidence

1. Stop writers first. Point `save` at the directory containing the run
   folders, normally `state/jailbreak_lab/runs`. Use a new destination on
   private storage outside the collection. Its parent must exist.
2. Record the printed index SHA-256 separately from the archive. The index
   lists run folder names and file hashes, without timestamps or absolute
   paths. Copy the whole archive, including `index.json` and `runs/`.
3. Run `verify` on the other disk. Add `--pin` followed by the 64 digits
   recorded in step 2. Without an independent pin the check only establishes
   agreement with the current index. The pin is not a signature.
4. Use `restore` with the same `--pin` and a new results directory. Inspect
   any partial or conflicting runs there. Use `verify` with `--runs` to
   check a separate collection against the index instead of checking the
   archive's own payload. Keep the original until you have verified the copy.

**Keep archives private.** The three evidence files can contain raw prompts,
responses and local paths. They are not encrypted. The index and local
reports include folder names. Use an individual evidence receipt instead
if you only need a content-free fingerprint. Never commit private archives.

## What the check covers

Every immediate child directory counts, even one with no surviving files.
Folder names identify runs, so a rename is one missing and one extra folder.
The tool copies only `manifest.json`, `attempts.jsonl` and `summary.json`
when present, preserving their bytes. It ignores timestamps, root files
and unrelated run files. This is not a full workspace backup. It excludes
process metadata, keys stored elsewhere, logs, separate prompt files,
Markdown reports, trophies and other labs. It does not follow links or
Windows junctions in place of run directories or evidence files.

Save and restore stage the copy beside the destination, reread it, compare
its bytes against the index and check the source inventory again before
publishing. Neither operation merges into an existing directory. The check
detects ordinary concurrent changes but does not lock the source. Use a
quiet collection. A hard kill can leave a private `.lab-transfer-*` staging
directory, which is not a completed backup. Retry to a new destination.

| Exit | Meaning |
| --- | --- |
| `0` | Verified transfer. Check the separate evidence counts for run quality. |
| `2` | Usage, file, invalid index, unstable source or destination error. |
| `3` | Different index pin, missing or extra run, or missing, extra or changed evidence file. |

Add `--json` after any command for a local report. `differences` identifies
transfer problems. `attention` lists run evidence issues independently.
On a pin mismatch the tool stops before it reads the run payload.

## Why a collection check

On `5a24e08` I made 105 fixed local runs and copied all but the oldest.
The dashboard's 12 rows and the history API's maximum 100 rows were
identical before and after. Every remaining single-run receipt matched.
The identity backup does not include Carrier Lab results. A longer history
list would still not say which runs belonged in yesterday's backup.

On those same inputs, `verify --runs` reported `missing_run: "entry-000"`
and exited `3`. A fresh restore of the full archive matched all 315 original
files in an independent byte-hash comparison. To repeat the regression
checks, including the 105-run case, run:

```sh
python -X utf8 -m unittest discover -s tests -p test_lab_archive.py
```
