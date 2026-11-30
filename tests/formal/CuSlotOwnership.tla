-------------------------- MODULE CuSlotOwnership --------------------------
(*
  Formal model of Computer-Use slot ownership, capability grants, and
  operator browser-pause protection in server.py (_cu_acquire / _cu_release).

  AtomicSlot = FALSE models the pre-fix code:
    - _cu_acquire unlocked _cu_session_lock before _cu_revoke / _cu_grant,
      allowing dual live grants or granting to a session that already lost
      the slot.
    - _cu_release called _clear_browser_operator_pause() unconditionally,
      even when the releasing session was not the slot owner (CE-13).

  AtomicSlot = TRUE models the fixed code:
    - Slot transfer, old-owner revocation, and new-owner grant happen inside
      one _cu_session_lock critical section.
    - _clear_browser_operator_pause() runs only when held = TRUE.
*)
EXTENDS FiniteSets, Naturals

CONSTANTS AtomicSlot

Sessions == {"s1", "s2"}
NONE == "none"

VARIABLES
    slot_owner,                 \* NONE or a session in Sessions
    live_grants,                \* subset of Sessions currently holding a live capability
    operator_paused,            \* BOOLEAN: operator clicked Take Control
    pause_cleared_by_non_owner, \* BOOLEAN: latched TRUE if a non-owner clears pause
    pc                          \* program counter per session

vars == <<slot_owner, live_grants, operator_paused, pause_cleared_by_non_owner, pc>>

Init ==
    /\ slot_owner = NONE
    /\ live_grants = {}
    /\ operator_paused = FALSE
    /\ pause_cleared_by_non_owner = FALSE
    /\ pc = [s \in Sessions |-> "idle"]

\* Operator pauses the browser while some session owns the slot.
OperatorPause ==
    /\ slot_owner # NONE
    /\ operator_paused = FALSE
    /\ operator_paused' = TRUE
    /\ UNCHANGED <<slot_owner, live_grants, pause_cleared_by_non_owner, pc>>

\* ---- Fixed atomic acquire ----
AcquireAtomic(s) ==
    /\ AtomicSlot = TRUE
    /\ pc[s] = "idle"
    /\ (slot_owner = NONE \/ slot_owner = s)
    /\ slot_owner' = s
    /\ live_grants' = {s}
    /\ pc' = [pc EXCEPT ![s] = "holding"]
    /\ UNCHANGED <<operator_paused, pause_cleared_by_non_owner>>

\* ---- Pre-fix non-atomic acquire (unlocks between slot claim and grant) ----
AcquireClaimUnlocked(s) ==
    /\ AtomicSlot = FALSE
    /\ pc[s] = "idle"
    /\ (slot_owner = NONE \/ slot_owner = s)
    /\ slot_owner' = s
    /\ pc' = [pc EXCEPT ![s] = "need_grant"]
    /\ UNCHANGED <<live_grants, operator_paused, pause_cleared_by_non_owner>>

AcquireFinishGrant(s) ==
    /\ AtomicSlot = FALSE
    /\ pc[s] = "need_grant"
    /\ live_grants' = live_grants \cup {s}
    /\ pc' = [pc EXCEPT ![s] = "holding"]
    /\ UNCHANGED <<slot_owner, operator_paused, pause_cleared_by_non_owner>>

\* ---- Release (from either holding or idle/non-owner cleanup path) ----
ReleaseAtomic(s) ==
    /\ AtomicSlot = TRUE
    /\ pc[s] \in {"idle", "holding"}
    /\ LET held == (slot_owner = s) IN
       /\ slot_owner' = IF held THEN NONE ELSE slot_owner
       /\ live_grants' = live_grants \ {s}
       /\ operator_paused' = IF held THEN FALSE ELSE operator_paused
       /\ pc' = [pc EXCEPT ![s] = "idle"]
       /\ UNCHANGED pause_cleared_by_non_owner

ReleaseBuggy(s) ==
    /\ AtomicSlot = FALSE
    /\ pc[s] \in {"idle", "holding"}
    /\ LET held == (slot_owner = s) IN
       /\ slot_owner' = IF held THEN NONE ELSE slot_owner
       /\ live_grants' = live_grants \ {s}
       /\ IF operator_paused /\ ~held
             THEN /\ operator_paused' = FALSE
                  /\ pause_cleared_by_non_owner' = TRUE
             ELSE /\ operator_paused' = FALSE
                  /\ UNCHANGED pause_cleared_by_non_owner
       /\ pc' = [pc EXCEPT ![s] = "idle"]

Next ==
    \/ OperatorPause
    \/ \E s \in Sessions :
        \/ AcquireAtomic(s)
        \/ AcquireClaimUnlocked(s)
        \/ AcquireFinishGrant(s)
        \/ ReleaseAtomic(s)
        \/ ReleaseBuggy(s)

SingleLiveGrant == Cardinality(live_grants) <= 1
GrantMatchesSlot == \A s \in live_grants : slot_owner = s
NoNonOwnerPauseClear == pause_cleared_by_non_owner = FALSE

Safety == SingleLiveGrant /\ GrantMatchesSlot /\ NoNonOwnerPauseClear
=============================================================================
