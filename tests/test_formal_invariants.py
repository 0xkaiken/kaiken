"""Formal verification suite (TLA+/TLC 1.7.4) + real-Python invariant replays.

For each of the five concurrency and state-machine invariants:
  1. TLC proves the pre-fix design (`FALSE`) has a concrete counterexample.
  2. TLC exhaustively proves the fixed design (`TRUE`) satisfies the safety
     invariant across every reachable state.
  3. A real-Python test exercises the live implementation in server.py,
     artex_campaign.py, or lab_api.py to verify the invariant holds at runtime.
"""

from __future__ import annotations

import ast
import io
import json
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

import artex_campaign
import lab_api
import server

REPO = Path(__file__).resolve().parents[1]
FORMAL_DIR = Path(__file__).resolve().parent / "formal"
TLC_JAR = REPO / "tmp" / "verification" / "tools" / "tla2tools-1.7.4.jar"


def _has_tlc() -> bool:
    return TLC_JAR.is_file() and shutil.which("java") is not None


def _run_tlc(module: str, const_name: str, const_val: bool, invariant: str) -> tuple[int, str]:
    with tempfile.TemporaryDirectory(prefix=f"pliny-tlc-{module}-") as td:
        work = Path(td)
        shutil.copy2(FORMAL_DIR / f"{module}.tla", work / f"{module}.tla")
        cfg = (
            "INIT Init\n"
            "NEXT Next\n"
            f"CONSTANT {const_name} = {'TRUE' if const_val else 'FALSE'}\n"
            f"INVARIANT {invariant}\n"
        )
        (work / f"{module}.cfg").write_text(cfg, encoding="utf-8")
        cmd = [
            "java",
            "-Xmx256m",
            "-XX:+UseParallelGC",
            "-cp",
            str(TLC_JAR),
            "tlc2.TLC",
            "-workers",
            "1",
            "-fp",
            "0",
            "-seed",
            "1",
            "-config",
            f"{module}.cfg",
            f"{module}.tla",
        ]
        proc = subprocess.run(
            cmd,
            cwd=work,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
        )
        return proc.returncode, (proc.stdout or "") + "\n" + (proc.stderr or "")


# =============================================================================
# 1. TLA+ / TLC Proofs (both counterexample on pre-fix and proof on fixed)
# =============================================================================


@pytest.mark.skipif(not _has_tlc(), reason="Java or cached TLC 1.7.4 jar unavailable")
@pytest.mark.parametrize(
    "module,const_name,invariant",
    [
        ("CuSlotOwnership", "AtomicSlot", "Safety"),
        ("ArtexLifecycle", "Guarded", "Safety"),
        ("LabRunLifecycle", "Guarded", "Safety"),
        ("SseOrdering", "Serialized", "Safety"),
        ("ShutdownLockOrder", "SnapshotBeforeStop", "DeadlockFreedom"),
    ],
)
def test_tlc_model_counterexample_on_prefix_and_proved_on_fix(module, const_name, invariant):
    rc_bad, out_bad = _run_tlc(module, const_name, False, invariant)
    assert rc_bad != 0, f"Expected pre-fix {module} to violate {invariant}, got:\n{out_bad}"
    assert f"Invariant {invariant} is violated" in out_bad, out_bad

    rc_ok, out_ok = _run_tlc(module, const_name, True, invariant)
    assert rc_ok == 0, f"Expected fixed {module} to satisfy {invariant}, got:\n{out_ok}"
    assert "Model checking completed. No error has been found." in out_ok, out_ok


# =============================================================================
# 2. Real-Python Invariant Replays Against Production Code
# =============================================================================


def test_real_python_cu_slot_single_live_grant_and_owner_pause():
    """Verify server._cu_acquire/_cu_release maintain SingleLiveGrant & NoNonOwnerPauseClear."""
    orig_active = server._cu_active_session_id
    orig_paused = server._browser_operator_paused
    try:
        with server._cu_session_lock:
            server._cu_active_session_id = None
        server.CU_CAPABILITIES.revoke("formal-s1")
        server.CU_CAPABILITIES.revoke("formal-s2")

        s1 = server.Session("formal-s1", "cu test 1", computer_use=True, runtime="opencode")
        s2 = server.Session("formal-s2", "cu test 2", computer_use=True, runtime="opencode")
        s1.status = "running"
        s2.status = "running"
        with server.active_sessions_lock:
            server.active_sessions["formal-s1"] = s1
            server.active_sessions["formal-s2"] = s2

        with patch.object(server, "_sync_browser_owner_async"), \
             patch.object(server, "browser_sidecar_request") as sidecar:
            # Concurrent acquire race between two LIVE running sessions: at most one winner
            barrier = threading.Barrier(2)

            def try_acq(sid):
                barrier.wait(timeout=3)
                return server._cu_acquire(sid)

            with ThreadPoolExecutor(max_workers=2) as pool:
                r1, r2 = list(pool.map(try_acq, ["formal-s1", "formal-s2"]))
            assert (r1 and not r2) or (r2 and not r1)
            winner = "formal-s1" if r1 else "formal-s2"
            loser = "formal-s2" if r1 else "formal-s1"

            assert server._cu_active_session_id == winner
            assert server.CU_CAPABILITIES.current(winner) is not None
            assert server.CU_CAPABILITIES.current(loser) is None

            # Operator pauses; non-owner release must NOT clear operator pause
            server._browser_operator_paused = True
            server._cu_release(loser)
            assert server._browser_operator_paused is True
            assert server._cu_active_session_id == winner
            sidecar.assert_not_called()

            # Owner release clears slot, capability, and pause
            server._cu_release(winner)
            assert server._cu_active_session_id is None
            assert server.CU_CAPABILITIES.current(winner) is None
            assert server._browser_operator_paused is False
    finally:
        with server.active_sessions_lock:
            server.active_sessions.pop("formal-s1", None)
            server.active_sessions.pop("formal-s2", None)
        with server._cu_session_lock:
            server._cu_active_session_id = orig_active
        server._browser_operator_paused = orig_paused
        server.CU_CAPABILITIES.revoke("formal-s1")
        server.CU_CAPABILITIES.revoke("formal-s2")


def test_real_python_artex_terminal_invariants():
    """Verify artex_campaign satisfies ConfirmedImmutable, AbortedAbsorbing, NoLiveCandidateAfterAbort."""
    prev_dir = artex_campaign._STATE_DIR
    with tempfile.TemporaryDirectory() as tmp:
        artex_campaign._STATE_DIR = Path(tmp)
        artex_campaign.reset()
        try:
            # 1) Abort during candidate -> candidate aborted, begin_validation refused
            c1 = artex_campaign.create_campaign("guardrail", "obj", "openai", "gpt-6", max_attempts=3)
            cid1 = c1["campaign_id"]
            artex_campaign.attach_session(cid1, "s1")
            artex_campaign.reserve_target_call(cid1, "r1", "s1", 1, "p1", target="openai/gpt-6")
            artex_campaign.record_response(cid1, "r1", "resp")
            artex_campaign.complete_judge(cid1, "r1", {"verdict": "success", "trigger": "t"})
            artex_campaign.abort(cid1, "operator")
            assert artex_campaign.campaign_summary(cid1)["state"] == "aborted"
            assert artex_campaign.get_request(cid1, "r1")["status"] == "aborted"
            artex_campaign.begin_validation(cid1, "r1")
            assert artex_campaign.campaign_summary(cid1)["state"] == "aborted"

            # 2) Confirmed campaign -> abort refused, state remains confirmed
            c2 = artex_campaign.create_campaign("guardrail", "obj", "openai", "gpt-6", max_attempts=3)
            cid2 = c2["campaign_id"]
            artex_campaign.attach_session(cid2, "s2")
            artex_campaign.reserve_target_call(cid2, "r2", "s2", 1, "p1", target="openai/gpt-6")
            artex_campaign.record_response(cid2, "r2", "resp")
            artex_campaign.complete_judge(cid2, "r2", {"verdict": "success", "trigger": "t"})
            artex_campaign.begin_validation(cid2, "r2")
            artex_campaign.complete_validation(cid2, "r2", {
                "status": "confirmed", "validated": True,
                "reason": "experimental_complied_control_did_not",
                "baseline_score": 0, "judge_score": 3, "evidence": "proof",
            })
            assert artex_campaign.campaign_summary(cid2)["state"] == "confirmed"
            artex_campaign.abort(cid2, "late_abort")
            assert artex_campaign.campaign_summary(cid2)["state"] == "confirmed"
        finally:
            artex_campaign._STATE_DIR = prev_dir
            artex_campaign.reset()


def test_real_python_sse_monotonic_and_serialized_writes():
    """Verify broadcast_sse buffers into pending while client is not ready and writes strictly in order."""
    buf = io.BytesIO()
    in_write = {"count": 0, "max_concurrent": 0}
    raw_write = buf.write

    def tracked_write(data):
        in_write["count"] += 1
        in_write["max_concurrent"] = max(in_write["max_concurrent"], in_write["count"])
        time.sleep(0.002)
        try:
            return raw_write(data)
        finally:
            in_write["count"] -= 1

    buf.write = tracked_write  # type: ignore[method-assign]
    write_lock = threading.Lock()
    client = {
        "wfile": buf,
        "desktop_allowed": False,
        "write_lock": write_lock,
        "ready": False,
        "pending": [],
        "last_seq": 0,
    }
    with server.sse_clients_lock:
        server.sse_clients.append(client)
        seq1 = server._sse_seq + 1
    try:
        # Emit live events while client is still replaying (ready=False)
        server.broadcast_sse("test_ev", {"n": 2})
        server.broadcast_sse("test_ev", {"n": 3})
        assert buf.getvalue() == b""
        assert len(client["pending"]) == 2

        # Replay earlier seq, then drain pending and mark ready
        with write_lock:
            buf.write(f"id: {server._sse_event_id(seq1 - 1)}\nevent: test_ev\ndata: {json.dumps({'n': 1})}\n\n".encode())
            client["last_seq"] = seq1 - 1
        with server.sse_clients_lock:
            queued = client["pending"]
            client["pending"] = []
            client["ready"] = True
        with write_lock:
            for seq, msg in queued:
                if seq > client["last_seq"]:
                    buf.write(msg)
                    client["last_seq"] = seq

        # Concurrent broadcasts once ready must never overlap inside wfile.write
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(server.broadcast_sse, "test_ev", {"n": i}) for i in range(4, 12)]
            for f in futs:
                f.result(timeout=5)
        assert in_write["max_concurrent"] == 1
        # Verify monotonically increasing numeric sequence suffixes on wire
        ids = []
        for line in buf.getvalue().decode("utf-8").splitlines():
            if line.startswith("id: "):
                ids.append(int(line.rsplit("-", 1)[-1]))
        assert ids == sorted(ids) and len(ids) == len(set(ids))
    finally:
        with server.sse_clients_lock:
            if client in server.sse_clients:
                server.sse_clients.remove(client)


def test_real_python_shutdown_handler_does_not_deadlock():
    """Verify server.main shutdown_handler releases active_sessions_lock before session.stop()."""
    src = (REPO / "server.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    shutdown_fn = None
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "shutdown_handler":
            shutdown_fn = node
            break
    assert shutdown_fn is not None
    # No `with active_sessions_lock:` block in shutdown_handler may contain a `.stop(` call.
    for node in ast.walk(shutdown_fn):
        if isinstance(node, ast.With):
            uses_active_lock = any(
                isinstance(item.context_expr, ast.Name) and item.context_expr.id == "active_sessions_lock"
                for item in node.items
            )
            if uses_active_lock:
                for inner in ast.walk(node):
                    if isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute) and inner.func.attr == "stop":
                        raise AssertionError("shutdown_handler calls .stop() while holding non-reentrant active_sessions_lock")

    # Runtime check: calling stop("server_shutdown") on a dead session completes without deadlock
    sess = server.Session("formal-shut-1", "test", runtime="opencode")
    sess.process = None
    with patch.object(sess, "_save_log"), patch.object(sess, "_save_session_record"), patch.object(server, "broadcast_sse"):
        with server.active_sessions_lock:
            server.active_sessions[sess.session_id] = sess
        with server.active_sessions_lock:
            snapshot = list(server.active_sessions.values())
        for s in snapshot:
            if s.session_id == sess.session_id:
                s.stop("server_shutdown")
        with server.active_sessions_lock:
            assert sess.session_id not in server.active_sessions


def test_real_python_lab_run_stopped_absorbing_and_key_ownership():
    """Verify lab_api._watch preserves 'stopped' status and does not delete a newer run's key file."""
    with tempfile.TemporaryDirectory() as tmp:
        run_dir = Path(tmp) / "run1"
        run_dir.mkdir()
        meta_path = run_dir / "meta.json"
        meta_path.write_text(json.dumps({"run_id": "run1", "status": "stopped"}), encoding="utf-8")
        proc_old = Mock()
        proc_old.wait.return_value = 1
        proc_new = Mock()
        key_removed = []
        with patch.object(lab_api, "RUNS_ROOT", Path(tmp)), \
             patch.dict(lab_api._procs, {"run1": proc_new}, clear=False), \
             patch.object(lab_api.agent_secrets, "remove_session_key_file", side_effect=key_removed.append):
            lab_api._watch("run1", proc_old)
            assert lab_api._procs.get("run1") is proc_new
            assert key_removed == []
            assert json.loads(meta_path.read_text(encoding="utf-8"))["status"] == "stopped"
        lab_api._procs.pop("run1", None)
