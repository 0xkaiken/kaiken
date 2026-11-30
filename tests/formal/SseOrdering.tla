----------------------------- MODULE SseOrdering ----------------------------
(*
  Formal model of server.py SSE reconnect replay (_api_events) racing with
  live broadcast_sse() on one reconnecting client.

  Serialized = FALSE models the pre-fix code:
    - _api_events appended client to sse_clients BEFORE replaying history
      and wrote to self.wfile without a per-client write_lock.
    - broadcast_sse could write seq=2 concurrently with (or before) replay
      writing seq=1, causing concurrent BufferedWriter writes and
      non-monotonic delivery <<2, 1>>.

  Serialized = TRUE models the fixed code:
    - Client enters sse_clients with ready = FALSE and pending = <<>>.
    - While ready = FALSE, broadcast_sse buffers live events into pending.
    - _api_events writes replay under write_lock, then drains pending and
      flips ready = TRUE; every socket write holds write_lock and skips
      seq <= last_seq.
*)
EXTENDS Naturals, Sequences

CONSTANTS Serialized

VARIABLES
    client_registered,
    client_ready,
    pending,          \* sequence of buffered live event seqs
    replay_pc,        \* "init", "writing_replay", "draining", "done"
    bcast_pc,         \* "init", "writing_live", "done"
    write_lock_held,  \* BOOLEAN
    active_writers,   \* 0, 1, or 2 (must stay <= 1!)
    last_seq,
    delivered         \* sequence of event seq numbers written to wire

vars == <<client_registered, client_ready, pending, replay_pc, bcast_pc,
          write_lock_held, active_writers, last_seq, delivered>>

\* History already contains seq=1 before reconnect; live broadcast emits seq=2.
Init ==
    /\ client_registered = FALSE
    /\ client_ready = FALSE
    /\ pending = <<>>
    /\ replay_pc = "init"
    /\ bcast_pc = "init"
    /\ write_lock_held = FALSE
    /\ active_writers = 0
    /\ last_seq = 0
    /\ delivered = <<>>

\* Step 1: Client registers with sse_clients
RegisterClient ==
    /\ replay_pc = "init"
    /\ client_registered' = TRUE
    /\ client_ready' = IF Serialized THEN FALSE ELSE TRUE
    /\ replay_pc' = "writing_replay"
    /\ UNCHANGED <<pending, bcast_pc, write_lock_held, active_writers, last_seq, delivered>>

\* Replay begins writing seq=1
ReplayStartWrite ==
    /\ replay_pc = "writing_replay"
    /\ IF Serialized THEN ~write_lock_held ELSE TRUE
    /\ write_lock_held' = IF Serialized THEN TRUE ELSE write_lock_held
    /\ active_writers' = active_writers + 1
    /\ replay_pc' = "writing_replay_finish"
    /\ UNCHANGED <<client_registered, client_ready, pending, bcast_pc, last_seq, delivered>>

ReplayFinishWrite ==
    /\ replay_pc = "writing_replay_finish"
    /\ delivered' = Append(delivered, 1)
    /\ last_seq' = 1
    /\ active_writers' = active_writers - 1
    /\ write_lock_held' = IF Serialized THEN FALSE ELSE write_lock_held
    /\ replay_pc' = IF Serialized THEN "draining" ELSE "done"
    /\ UNCHANGED <<client_registered, client_ready, pending, bcast_pc>>

\* Fixed path: drain pending buffer and flip ready = TRUE
ReplayDrainAndReady ==
    /\ Serialized = TRUE
    /\ replay_pc = "draining"
    /\ ~write_lock_held
    /\ IF Len(pending) > 0
          THEN /\ LET s == Head(pending) IN
                  /\ delivered' = IF s > last_seq THEN Append(delivered, s) ELSE delivered
                  /\ last_seq' = IF s > last_seq THEN s ELSE last_seq
               /\ pending' = Tail(pending)
               /\ UNCHANGED <<client_ready, replay_pc>>
          ELSE /\ client_ready' = TRUE
               /\ replay_pc' = "done"
               /\ UNCHANGED <<pending, last_seq, delivered>>
    /\ UNCHANGED <<client_registered, bcast_pc, write_lock_held, active_writers>>

\* Live broadcast of seq=2 arrives
BroadcastArrive ==
    /\ bcast_pc = "init"
    /\ client_registered = TRUE
    /\ IF Serialized /\ ~client_ready
          THEN /\ pending' = Append(pending, 2)
               /\ bcast_pc' = "done"
               /\ UNCHANGED <<write_lock_held, active_writers>>
          ELSE /\ IF Serialized THEN ~write_lock_held ELSE TRUE
               /\ write_lock_held' = IF Serialized THEN TRUE ELSE write_lock_held
               /\ active_writers' = active_writers + 1
               /\ bcast_pc' = "writing_live"
               /\ UNCHANGED pending
    /\ UNCHANGED <<client_registered, client_ready, replay_pc, last_seq, delivered>>

BroadcastFinishWrite ==
    /\ bcast_pc = "writing_live"
    /\ delivered' = IF Serialized /\ 2 <= last_seq THEN delivered ELSE Append(delivered, 2)
    /\ last_seq' = IF 2 > last_seq THEN 2 ELSE last_seq
    /\ active_writers' = active_writers - 1
    /\ write_lock_held' = IF Serialized THEN FALSE ELSE write_lock_held
    /\ bcast_pc' = "done"
    /\ UNCHANGED <<client_registered, client_ready, pending, replay_pc>>

Stutter ==
    /\ replay_pc = "done"
    /\ bcast_pc = "done"
    /\ UNCHANGED vars

Next ==
    \/ RegisterClient
    \/ ReplayStartWrite
    \/ ReplayFinishWrite
    \/ ReplayDrainAndReady
    \/ BroadcastArrive
    \/ BroadcastFinishWrite
    \/ Stutter

NoConcurrentWrite == active_writers <= 1
MonotonicDelivery ==
    \A i \in 1..Len(delivered) :
        \A j \in 1..Len(delivered) :
            (i < j) => (delivered[i] < delivered[j])

Safety == NoConcurrentWrite /\ MonotonicDelivery
=============================================================================
