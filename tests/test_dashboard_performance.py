"""Resource budgets for the Command page, without machine-specific timing thresholds."""
import gzip
import io
import json
import tracemalloc
from types import SimpleNamespace

import pytest

import server


class Request(server.Handler):
    def __init__(self, path, **headers):
        self.path = path
        self.client_address = ("127.0.0.1", 12345)
        self.headers = headers
        self.response = {}
        self.wfile = io.BytesIO()
        self.do_GET()
        self.body = self.wfile.getvalue()

    def send_response(self, status, message=None):
        self.status = status

    def send_header(self, key, value):
        self.response[key] = value

    def end_headers(self):
        pass


@pytest.fixture(autouse=True)
def local(tmp_path, monkeypatch):
    monkeypatch.delenv("PLINY_AUTH_TOKEN", raising=False)
    monkeypatch.setattr(server, "SESSIONS_FILE", tmp_path / "sessions.json")
    monkeypatch.setattr(server, "MISSIONS_FILE", tmp_path / "missions.json")
    monkeypatch.setattr(server, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(server, "active_sessions", {})


def test_session_save_limits_transient_memory_and_preserves_atomicity():
    rows = [{"id": str(i), "prompt": "notes\n" * 500, "tags": ["\u0131", "a,b"]} for i in range(1000)]
    path = server.SESSIONS_FILE
    tracemalloc.start()
    try:
        server.save_json(path, rows)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < path.stat().st_size
    assert json.loads(path.read_bytes()) == rows
    rows[0]["tags"].clear()
    assert server.load_json(path)[0]["tags"] == ["\u0131", "a,b"]
    with pytest.raises(TypeError):
        server.save_json(path, [{"id": "partial"}, object()])
    assert json.loads(path.read_bytes())[0]["id"] == "0"
    assert not list(path.parent.glob("sessions.json.tmp.*"))


def test_session_delta_keeps_live_data_and_invalidates_legacy_names(monkeypatch):
    rows = [{"id": str(i), "prompt": "notes" * 500, "mission_id": "m"} for i in range(101)]
    server.save_json(server.SESSIONS_FILE, rows)
    server.save_json(server.MISSIONS_FILE, [{"id": "m", "title": "Notes"}])
    legacy = json.loads(Request("/api/sessions").body)
    assert set(legacy) == {"active", "history"}
    assert len(legacy["history"]) == 100 and legacy["history"][0]["id"] == "1"
    url = "/api/sessions?history_version="
    first = json.loads(Request(url + "initial").body)
    assert first["history"] == legacy["history"]
    assert first["history"][0]["name"] == "Notes"
    assert server.load_json(server.SESSIONS_FILE) == rows
    version = first["history_version"]
    with monkeypatch.context() as patch:
        patch.setattr(server, "_clone_json", lambda _: pytest.fail("copied unchanged history"))
        idle = Request(url + version)
        assert len(idle.body) < 128
        assert json.loads(idle.body) == {"active": [], "history_version": version}
        server.active_sessions["live"] = SimpleNamespace(to_dict=lambda: {"id": "live"})
        live = json.loads(Request(url + version).body)
        assert live["active"] == [{"id": "live"}] and "history" not in live
    server.save_json(server.MISSIONS_FILE, [{"id": "m", "title": "Other"}])
    changed = json.loads(Request(url + version).body)
    assert changed["history"][0]["name"] == "Other"
    server.save_json(server.SESSIONS_FILE, [])
    assert json.loads(Request(url + changed["history_version"]).body)["history"] == []


def test_page_revalidation_tracks_source_and_prompt(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "BASE_DIR", tmp_path)
    template = tmp_path / "index.html"
    template.write_text("{{SHIP_START_PROMPT_ESCAPED}}" + "hello " * 10000, encoding="utf-8")
    headers = {"Accept-Encoding": "br, gzip"}
    plain = Request("/", **{"Accept-Encoding": "gzip;q=0, *;q=1"})
    assert "Content-Encoding" not in plain.response
    first = Request("/", **headers)
    assert first.response["Content-Encoding"] == "gzip"
    assert "Accept-Encoding" in first.response["Vary"]
    assert len(first.body) < len(plain.body) / 3
    assert gzip.decompress(first.body) == plain.body
    assert b"__plinyPairOverlay" in plain.body
    headers["If-None-Match"] = first.response["ETag"]
    warm = Request("/", **headers)
    assert warm.status == 304 and not warm.body
    (tmp_path / "Prompts").mkdir()
    (tmp_path / "Prompts" / "For DS.txt").write_text("new text", encoding="utf-8")
    edited = Request("/", **headers)
    assert gzip.decompress(edited.body).startswith(b"new text")
    headers["If-None-Match"] = edited.response["ETag"]
    template.write_text("updated", encoding="utf-8")
    assert gzip.decompress(Request("/", **headers).body).startswith(b"updated")


@pytest.mark.parametrize("url", ["/ui-shell.css", "/ui-shell.js", "/log-render.js"])
def test_static_scripts_and_css_revalidate_without_template_substitutions(url):
    plain = Request(url)
    packed = Request(url, **{"Accept-Encoding": "gzip"})
    assert gzip.decompress(packed.body) == plain.body
    assert packed.response["Content-Type"] == plain.response["Content-Type"]
    assert int(packed.response["Content-Length"]) == len(packed.body) < len(plain.body)
    cached = Request(url, **{"Accept-Encoding": "gzip", "If-None-Match": packed.response["ETag"]})
    assert cached.status == 304 and not cached.body


def test_log_preview_memory_and_line_boundaries(tmp_path, monkeypatch):
    path = tmp_path / "saved.log"
    with path.open("wb") as f:
        f.write(b"Session: saved\r\nPrompt: first\r\nsecond \rStarted: now\n")
        for _ in range(6000):
            f.write(b"x" * 1024 + b"\n")
        f.write(b"one\x0btwo\xe2\x80\xa8three\n\nbad\xff")
    url = "/api/session/output?id=saved"
    tracemalloc.start()
    try:
        result = json.loads(Request(url).body)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert result["prompt"] == "first\nsecond"
    assert result["total"] == 6009
    assert result["lines"] == ["x" * 1024] * 495 + ["one", "two", "three", "", "bad\ufffd"]
    assert peak < path.stat().st_size
    # Reopening should read the header and tail, not the 5 MB between them.
    original = type(path).open
    raw = path.read_bytes()
    consumed = 0

    class Counted(io.BytesIO):
        def read(self, n=-1):
            nonlocal consumed
            chunk = super().read(n)
            consumed += len(chunk)
            return chunk

        read1 = read

    def track(p, *args, **kwargs):
        if p != path:
            return original(p, *args, **kwargs)
        return io.TextIOWrapper(Counted(raw), encoding="utf-8", errors="replace")

    with monkeypatch.context() as patch:
        patch.setattr(type(path), "open", track)
        assert json.loads(Request(url).body) == result
        assert 0 < consumed < 1024 * 1024
    path.write_bytes(b"replacement\n")
    assert json.loads(Request(url).body)["lines"] == ["replacement"]
