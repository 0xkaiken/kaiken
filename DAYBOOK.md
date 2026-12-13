# Daybook

Use **Command > Sessions** to review live work and up to 100 saved sessions.
Use the **File reader** for a longer history or to try the sample without
running Kaiken. Opening either view starts no agents.

## Try a sample night

Open `daybook.html` in a browser from the checkout. Keep its neighboring CSS,
JavaScript and `vendor/fonts/` files in place. No Python, account or network
connection is needed. If Kaiken is already running, `/daybook` opens the same
reader.

1. Choose **Last night**. Three sessions appear. One ended in an error.
2. Choose **Session brief**. The three durations add up to 71 minutes, but
   the nine-minute proof check ran entirely inside the 37-minute design
   session. That leaves **62 minutes of wall time**, with **two** sessions
   open at peak.
3. Close the brief and select the **18** bar. It shows the two starts between
   18:00 and 20:00. Select it again to remove just that filter.
4. Search for `"print order"`, including the quotes. Open the matching row
   to see the saved details. **Clear filters** returns to the sample week.

![Daybook showing three sample sessions, nine minutes in parallel and a peak of two](assets/daybook.png)

## Pick up where you left off

- From Command, choose **Jump** (`Alt+K`) and type `last night` or `starred`.
  Press **Enter** to navigate. Use **Focus workspace** on desktop for more
  room. On smaller screens, switch panels using the bottom bar.
- Search names, request previews, IDs, agents, engines, models and statuses.
  Words can match different fields. Double quotes keep a phrase together.
  Search covers all loaded records, not just the first 30 displayed.
- Select a star to bookmark a session. Command stores only the starred IDs
  in this browser when local storage is available. A star does not keep a
  session in the server's latest 100 or preserve its log.
- Select a row to open that session's log. Command requests up to the last
  500 lines and follows that session's output. **Find** (`Ctrl+F` or `Cmd+F`
  with the log focused) pauses auto-scroll and searches rendered entries,
  including the prompt. Use **Enter** and **Shift+Enter** to move between
  matching entries. **Esc** closes Find and restores the prior scroll mode.
- **All live output** clears the preview and shows incoming output from all
  sessions. It does **not** select all agents as message recipients. Check
  the recipient before sending: a follow-up can resume a saved session.

## Read your own file

Choose **Open sessions.json** or drop one copy of `state/sessions.json` onto
the reader. It accepts a JSON array up to 32 MiB, with a unique nonempty
string `id` (up to 256 characters) and string `status` per record. Invalid
files leave the previous view intact.

The reader processes the file in this tab without uploading it, changing
the original or fetching separate logs. Unlike Command, it shows saved
details when you open a row. Reload or choose **Back to sample** to clear
the file and its temporary stars. Keep the source file private.

## Interpret a brief

Filters use **local start time**. Last night runs from 18:00 yesterday
up to, but not including, 06:00 today. A date range includes both dates.
Last 24 hours is a rolling duration, even when the clocks change.

The brief covers all matching records at the moment you open it. It counts
live and incomplete records but computes timing only from complete saved
intervals with valid, ordered start and end times. It uses each full interval,
even when it ends outside the filter window. **Wall time** counts time with
at least one session open, **In parallel** counts time with at least two,
and **Peak open** is the maximum simultaneous count. None measures CPU time,
model cost or time spent at the keyboard.

Download Markdown to read or JSON for exact millisecond values. Both contain
only fixed labels, counts and durations, not names, IDs, dates, queries,
requests or log text. Unknown statuses count as `other`. Check small groups
before sharing: even one error count can tell a story.
