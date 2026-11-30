--------------------------- MODULE LabRunLifecycle --------------------------
(*
  Formal model of lab_api.py run lifecycle: start_run / stop_run / _watch
  concurrent access to run status and per-run scoped key files.

  Guarded = FALSE models the pre-fix race:
    - _watch unconditionally wrote status = "failed" even if stop_run had
      already set status = "stopped".
    - _watch deleted the key file and popped _procs[run_id] without checking
      that its process still owned that run_id slot.

  Guarded = TRUE models the fixed code:
    - _watch preserves "stopped" status and only pops _procs / deletes the
      key file when it is still the registered process for run_id.
*)
EXTENDS Naturals

CONSTANTS Guarded

VARIABLES
    run_status,      \* "idle", "running", "stopped", "done", "failed"
    active_gen,      \* 0 = none, 1 = first run, 2 = restarted run
    watcher1_pc,     \* "idle", "watching", "exited", "done"
    key_present,     \* BOOLEAN: current run's key file exists
    stopped_ever     \* BOOLEAN: stop_run marked gen 1 stopped before gen 2

vars == <<run_status, active_gen, watcher1_pc, key_present, stopped_ever>>

Init ==
    /\ run_status = "running"
    /\ active_gen = 1
    /\ watcher1_pc = "watching"
    /\ key_present = TRUE
    /\ stopped_ever = FALSE

StopGen1 ==
    /\ active_gen = 1
    /\ run_status = "running"
    /\ run_status' = "stopped"
    /\ active_gen' = 0
    /\ stopped_ever' = TRUE
    /\ key_present' = FALSE
    /\ UNCHANGED watcher1_pc

Watcher1ObserveExit ==
    /\ watcher1_pc = "watching"
    /\ watcher1_pc' = "exited"
    /\ UNCHANGED <<run_status, active_gen, key_present, stopped_ever>>

\* A new run reusing the same slot starts after StopGen1
StartGen2 ==
    /\ active_gen = 0
    /\ run_status = "stopped"
    /\ active_gen' = 2
    /\ run_status' = "running"
    /\ key_present' = TRUE
    /\ stopped_ever' = FALSE
    /\ UNCHANGED watcher1_pc

Watcher1Cleanup ==
    /\ watcher1_pc = "exited"
    /\ watcher1_pc' = "done"
    /\ IF Guarded
          THEN IF active_gen = 1
                  THEN /\ run_status' = IF run_status = "stopped" THEN "stopped" ELSE "failed"
                       /\ active_gen' = 0
                       /\ key_present' = FALSE
                       /\ UNCHANGED stopped_ever
                  ELSE UNCHANGED <<run_status, active_gen, key_present, stopped_ever>>
          ELSE /\ run_status' = "failed"
               /\ active_gen' = 0
               /\ key_present' = FALSE
               /\ UNCHANGED stopped_ever

Stutter ==
    /\ watcher1_pc = "done"
    /\ UNCHANGED vars

Next ==
    \/ StopGen1
    \/ Watcher1ObserveExit
    \/ StartGen2
    \/ Watcher1Cleanup
    \/ Stutter

StoppedAbsorbing == stopped_ever => (run_status = "stopped")
ActiveRunKeepsKey == (active_gen > 0) => key_present

Safety == StoppedAbsorbing /\ ActiveRunKeepsKey
=============================================================================
