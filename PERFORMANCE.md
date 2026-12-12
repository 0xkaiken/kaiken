# Command dashboard performance

Run from the repository root with Python 3.11 or newer:

```sh
python -X utf8 tests/benchmark_dashboard.py --sessions 100
python -X utf8 tests/benchmark_dashboard.py --sessions 5000
python -X utf8 -m pytest -q tests/test_dashboard_performance.py tests/test_command_loading.py
node tests/test_dashboard_polling_ui.js
```

The benchmark copies application code into a temporary installation, generates
session records and a 20,000-line log, and calls `Handler.do_GET` with an
in-memory response stream. It does not import the working installation, read
operator history, start agents or contact providers. To compare a different
revision, run the same benchmark script in its `tests` directory.

## Measurements

Windows, Python 3.12.8, baseline `c1bffed`, 5,000 generated records. Each
record has a roughly 2 KB prompt. The log is 21,982,017 bytes. These are
handler costs, not browser load times or model latency.

| Warm request | Median ms before / after | Mean CPU ms before / after | Peak allocation bytes before / after | Body bytes before / after |
| --- | ---: | ---: | ---: | ---: |
| Command HTML reload | 11.123 / 0.058 | 11.009 / 0.066 | 9,169,989 / 2,527 | 778,671 / 0 |
| Idle session poll | 5.021 / 0.035 | 4.849 / 0.037 | 2,358,250 / 1,834 | 221,627 / 53 |
| One live session | 4.676 / 0.041 | 4.808 / 0.047 | 2,358,250 / 6,807 | 223,838 / 2,264 |
| Full session list, one live | 4.179 / 0.528 | 4.237 / 0.560 | 2,358,062 / 491,272 | 223,838 / 223,838 |
| Reopen saved log | 56.972 / 3.682 | 53.819 / 3.704 | 65,961,550 / 1,697,452 | 560,505 / 560,505 |

The script times the first request separately, then repeats each operation
for at least 0.5 seconds and seven samples. It measures peak Python allocations
with `tracemalloc` on a separate warm request. The JSON cache starts populated
by the fixture writer. The live session is a stub returning a fixed record.
Smaller histories save less CPU: at 100 records the median idle poll fell
from 0.678 to 0.062 ms. Do not use wall-clock ratios as CI thresholds.

- **First load:** gzip reduced Command HTML from 778,671 to 235,093 bytes but
  raised first-response work from 11.465 to 13.048 ms. A matching validator
  returns HTTP 304. The server retains up to eight compressed assets in RAM.
- **RAM:** a separate Windows `GetProcessMemoryInfo` run without allocation
  tracing during requests measured 106.6 vs 84.8 MiB peak process working set
  through the saved-log step, including imports and fixture setup. Per-request
  allocation reductions do not describe total RAM savings.
- **Storage:** session history fell from 11,418,893 to 10,958,891 bytes.
  Streaming records reduced peak allocations per save from 34,198,560 to
  2,358,688 bytes. Two runs with three saves each gave medians of 67-162 ms
  before and 48-55 ms after. Writes still replace the complete JSON array
  atomically. No records or logs are pruned. Existing files change only on save.
- **Logs:** the first preview still scans the file for an exact line count.
  A 64-entry index retains offsets and counts, not log bodies. Reopens still
  read the prompt and return the same last 500 lines. Long lines and prompts
  can dominate memory. File cache invalidation uses size, timestamps and inode.

## Browser checks

The checkout had no real session archive. The browser run used the repository's
disposable `verify-pliny` server, headless Edge, and 5,000 generated completed
sessions. After the Guide flow, a 10.6-second idle window produced four
`/api/sessions` requests before and two after. Resource Timing reported 874,508
vs 106 encoded body bytes, or 875,708 vs 706 transfer bytes including estimated
headers, for those requests only. The first history card stayed mounted.

Dispatching 100 `file_change` events together on the page's EventSource
produced 100 vs one `/api/files` requests and 100 feed entries in both cases.
The refresh window adds up to 100 ms before a tree read. An expanded chat
kept its draft across a counter refresh and requested messages once instead
of three times. The browser regression test lives in
`tests/test_dashboard_dragdrop_e2e.py`.

Plain `/api/sessions` still returns `active` and the latest 100 `history`
records. Command starts with `?history_version=initial` and echoes the returned
opaque version on later reads. A missing `history` means keep the current
cards; an empty array means clear them. Active sessions always come from the
current request. A restart or JSON cache eviction may cause a full refresh.
