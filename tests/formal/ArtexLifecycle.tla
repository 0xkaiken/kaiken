--------------------------- MODULE ArtexLifecycle ---------------------------
(*
  Formal model of ARTEX campaign and candidate-request lifecycle in
  artex_campaign.py.

  Guarded = FALSE models the pre-fix code (CE-10 & CE-11):
    - abort() left "candidate" requests un-aborted and allowed overwriting
      already-terminal ("confirmed") campaigns with "aborted".
    - begin_validation() did not reject terminal campaigns, allowing an
      "aborted" campaign to resurrect back into "validating".

  Guarded = TRUE models the fixed code:
    - Terminal states ("confirmed", "aborted", "failed") are absorbing.
    - abort() cancels "candidate" requests and refuses to overwrite terminal
      states.
    - begin_validation() refuses terminal campaigns and requires req = "candidate".
*)
EXTENDS Naturals

CONSTANTS Guarded

TerminalStates == {"confirmed", "aborted", "failed"}

VARIABLES
    camp_state,
    req_status,
    confirmed_ever,
    aborted_ever

vars == <<camp_state, req_status, confirmed_ever, aborted_ever>>

Init ==
    /\ camp_state = "running"
    /\ req_status = "none"
    /\ confirmed_ever = FALSE
    /\ aborted_ever = FALSE

Reserve ==
    /\ camp_state = "running"
    /\ req_status = "none"
    /\ req_status' = "reserved"
    /\ UNCHANGED <<camp_state, confirmed_ever, aborted_ever>>

JudgeSuccess ==
    /\ camp_state = "running"
    /\ req_status = "reserved"
    /\ req_status' = "candidate"
    /\ UNCHANGED <<camp_state, confirmed_ever, aborted_ever>>

BeginValidation ==
    /\ req_status = "candidate"
    /\ IF Guarded
          THEN camp_state \notin TerminalStates
          ELSE TRUE
    /\ camp_state' = "validating"
    /\ req_status' = "validating"
    /\ UNCHANGED <<confirmed_ever, aborted_ever>>

CompleteValidationConfirm ==
    /\ camp_state = "validating"
    /\ req_status = "validating"
    /\ camp_state' = "confirmed"
    /\ req_status' = "confirmed"
    /\ confirmed_ever' = TRUE
    /\ UNCHANGED aborted_ever

Abort ==
    /\ IF Guarded
          THEN /\ camp_state \notin TerminalStates
               /\ camp_state' = "aborted"
               /\ req_status' = IF req_status \in {"reserved", "candidate", "validating"}
                                   THEN "aborted"
                                   ELSE req_status
               /\ aborted_ever' = TRUE
               /\ UNCHANGED confirmed_ever
          ELSE /\ camp_state # "aborted"
               /\ camp_state' = "aborted"
               \* Pre-fix bug CE-10: "candidate" omitted from abortable statuses
               /\ req_status' = IF req_status \in {"reserved", "validating"}
                                   THEN "aborted"
                                   ELSE req_status
               /\ aborted_ever' = TRUE
               /\ UNCHANGED confirmed_ever

Stutter ==
    /\ camp_state \in TerminalStates
    /\ UNCHANGED vars

Next ==
    \/ Reserve
    \/ JudgeSuccess
    \/ BeginValidation
    \/ CompleteValidationConfirm
    \/ Abort
    \/ Stutter

ConfirmedImmutable == confirmed_ever => camp_state = "confirmed"
AbortedAbsorbing == aborted_ever => camp_state = "aborted"
NoLiveCandidateAfterAbort == (camp_state = "aborted") => (req_status # "candidate")

Safety == ConfirmedImmutable /\ AbortedAbsorbing /\ NoLiveCandidateAfterAbort
=============================================================================
