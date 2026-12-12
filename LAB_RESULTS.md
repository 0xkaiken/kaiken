# Check a saved Carrier Lab run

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
