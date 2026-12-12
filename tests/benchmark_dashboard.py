"""Offline Command dashboard benchmark. Run with python -X utf8 tests/benchmark_dashboard.py."""
import argparse
import io
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
from types import SimpleNamespace


def measure(name, operation):
    start = time.perf_counter()
    first_size = len(operation())
    first = time.perf_counter() - start
    timings = []
    cpu = time.process_time()
    start = time.perf_counter()
    while len(timings) < 7 or time.perf_counter() - start < 0.5:
        t = time.perf_counter()
        size = len(operation())
        timings.append(time.perf_counter() - t)
    cpu = (time.process_time() - cpu) / len(timings)
    tracemalloc.start()
    operation()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    print(f"{name:18} {first*1000:10.3f} {statistics.median(timings)*1000:10.3f}"
          f" {cpu*1000:10.3f} {peak:12} {first_size:12} {size:12}")


def run(count):
    import server

    class Request(server.Handler):
        def __init__(self, path, headers):
            self.path = path
            self.headers = headers
            self.wfile = io.BytesIO()
            self.response = {}
            self.client_address = ("127.0.0.1", 12345)
            self.do_GET()
            assert self.status in (200, 304), self.status

        def send_response(self, status, message=None):
            self.status = status

        def send_header(self, key, value):
            self.response[key] = value

        def end_headers(self):
            pass

    prompt = "Summarize the project notes.\n" + ("Weekly progress and next steps. " * 60)
    rows = [dict(id=f"s{i}", runtime="codex", model="fixture", status="completed",
                 name="Notes", kind="Custom", prompt=prompt, computer_use=False,
                 start_time="2026-05-01T10:00:00", end_time="2026-05-01T10:20:00",
                 log_lines_count=20000, target=None) for i in range(count)]
    server.save_json(server.SESSIONS_FILE, rows)
    session_id = rows[-1]["id"]
    log = server.SESSIONS_DIR / f"{session_id}.log"
    line = json.dumps({"type": "assistant", "message": {"content": [{"type": "text",
                       "text": "Completed a section of the notes. " * 30}]}})
    with log.open("w", encoding="utf-8") as stream:
        stream.write(f"Session: {session_id}\nPrompt: {prompt}\nStarted: today\nStatus: completed\n====\n")
        for _ in range(20000):
            stream.write(line + "\n")

    revision = "initial"

    def poll():
        nonlocal revision
        body = Request("/api/sessions?history_version=" + revision, {}).wfile.getvalue()
        if revision == "initial":
            data = json.loads(body)
            assert len(data["history"]) == min(100, count)
            revision = data.get("history_version", "legacy")
        return body

    headers = {"Accept-Encoding": "gzip"}

    def reload_page():
        req = Request("/", headers)
        if "ETag" in req.response:
            headers["If-None-Match"] = req.response["ETag"]
        return req.wfile.getvalue()

    print("rows:", count, "sessions.json bytes:", server.SESSIONS_FILE.stat().st_size, "log bytes:", log.stat().st_size)
    print("operation            first_ms  median_ms     cpu_ms   peak_alloc  first_bytes   warm_bytes")
    measure("Command reload", reload_page)
    measure("idle sessions", poll)
    server.active_sessions["live"] = SimpleNamespace(to_dict=lambda: dict(rows[-1], id="live", status="running"))
    measure("one live session", poll)
    measure("legacy sessions", lambda: Request("/api/sessions", {}).wfile.getvalue())
    measure("saved log", lambda: Request("/api/session/output?id=" + session_id, {}).wfile.getvalue())
    writes = []
    for _ in range(3):
        start = time.perf_counter()
        server.save_json(server.SESSIONS_FILE, rows)
        writes.append(time.perf_counter() - start)
    tracemalloc.start()
    server.save_json(server.SESSIONS_FILE, rows)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    print(f"history save: {statistics.median(writes)*1000:.3f} ms median, {peak} peak allocation bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sessions", type=int, default=5000)
    args = parser.parse_args()
    if args.sessions < 1:
        parser.error("--sessions must be positive")
    # Copy only code into a fresh install before importing server, which loads .env on import.
    repo = Path(__file__).resolve().parent.parent
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for source in repo.iterdir():
            if source.suffix in {".py", ".html", ".js", ".css"} or source.name == "VERSION":
                shutil.copy2(source, root)
        env = {k: v for k, v in os.environ.items()
               if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP"}}
        env.update(HOME=tmp, USERPROFILE=tmp, PLINY_HOME=tmp, PLINY_OPERATOR_TOKEN_FILE="off",
                   PLINY_WORKSHOP=str(root / "state/workshop"))
        shutil.copy2(__file__, root / "benchmark_dashboard.py")
        subprocess.run([sys.executable, "-X", "utf8", "-c",
                        "import benchmark_dashboard as b, sys; b.run(int(sys.argv[1]))", str(args.sessions)],
                       cwd=root, env=env, check=True)
