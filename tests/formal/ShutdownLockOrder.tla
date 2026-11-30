-------------------------- MODULE ShutdownLockOrder -------------------------
(*
  Formal model of server.py main.shutdown_handler() calling session.stop()
  against the non-reentrant threading.Lock() active_sessions_lock.

  SnapshotBeforeStop = FALSE models the pre-fix code:
    - shutdown_handler acquired active_sessions_lock and called session.stop()
      while holding it.
    - When the session's process had already exited, session.stop() attempted
      to acquire active_sessions_lock again on the same thread -> self-deadlock.

  SnapshotBeforeStop = TRUE models the fixed code:
    - shutdown_handler snapshots list(active_sessions.values()) under
      active_sessions_lock, releases active_sessions_lock, and then calls
      session.stop() outside the lock.
*)
EXTENDS Naturals

CONSTANTS SnapshotBeforeStop

VARIABLES
    lock_owner,    \* "none" or "shutdown_thread"
    pc,            \* "start", "holding_lock", "calling_stop", "stopping_need_lock", "done"
    deadlocked     \* BOOLEAN

vars == <<lock_owner, pc, deadlocked>>

Init ==
    /\ lock_owner = "none"
    /\ pc = "start"
    /\ deadlocked = FALSE

AcquireInShutdown ==
    /\ pc = "start"
    /\ lock_owner = "none"
    /\ lock_owner' = "shutdown_thread"
    /\ pc' = "holding_lock"
    /\ UNCHANGED deadlocked

SnapshotAndRelease ==
    /\ SnapshotBeforeStop = TRUE
    /\ pc = "holding_lock"
    /\ lock_owner = "shutdown_thread"
    /\ lock_owner' = "none"
    /\ pc' = "calling_stop"
    /\ UNCHANGED deadlocked

CallStopWhileHolding ==
    /\ SnapshotBeforeStop = FALSE
    /\ pc = "holding_lock"
    /\ pc' = "calling_stop"
    /\ UNCHANGED <<lock_owner, deadlocked>>

StopNeedsLock ==
    /\ pc = "calling_stop"
    /\ pc' = "stopping_need_lock"
    /\ UNCHANGED <<lock_owner, deadlocked>>

\* Non-reentrant threading.Lock: if already held by shutdown_thread, blocks forever!
StopAcquireLock ==
    /\ pc = "stopping_need_lock"
    /\ IF lock_owner = "none"
          THEN /\ lock_owner' = "shutdown_thread"
               /\ pc' = "releasing_stop"
               /\ UNCHANGED deadlocked
          ELSE /\ deadlocked' = TRUE
               /\ UNCHANGED <<lock_owner, pc>>

StopReleaseLock ==
    /\ pc = "releasing_stop"
    /\ lock_owner' = "none"
    /\ pc' = "done"
    /\ UNCHANGED deadlocked

Stutter ==
    /\ pc = "done"
    /\ UNCHANGED vars

Next ==
    \/ AcquireInShutdown
    \/ SnapshotAndRelease
    \/ CallStopWhileHolding
    \/ StopNeedsLock
    \/ StopAcquireLock
    \/ StopReleaseLock
    \/ Stutter

DeadlockFreedom == deadlocked = FALSE
=============================================================================
