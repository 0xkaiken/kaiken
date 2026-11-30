#!/usr/bin/env python3
"""P4RS3LT0NGV3 sidecar bridge — the 4.0 transform catalogue, without a re-port.

The upstream project (github.com/elder-plinius/P4RS3LT0NGV3) ships 222 text
transforms as ES modules and a small Node CLI bridge.  This module runs that
bridge as a separate process and returns its JSON, so Libertarium gets the new
catalogue without vendoring AGPL source into this tree and without rewriting
222 transforms in Python.

The checkout is an *organ*: a separate git clone, updated with ``sync``.

    python p4rs3lt0ngv3_bridge.py status
    python p4rs3lt0ngv3_bridge.py sync            # clone into organs/p4rs3lt0ngv3
    python p4rs3lt0ngv3_bridge.py update          # git pull --ff-only
    python p4rs3lt0ngv3_bridge.py list --category concealment
    python p4rs3lt0ngv3_bridge.py encode acere_cipher --text "hello"
    python p4rs3lt0ngv3_bridge.py decode base64 --text "aGVsbG8="
    python p4rs3lt0ngv3_bridge.py auto-decode --text "aGVsbG8="

Resolution order for the checkout:

1. ``PLINY_P4RS3LT0NGV3_DIR`` (explicit operator override; invalid = unavailable)
2. ``<repo>/organs/p4rs3lt0ngv3``

``PLINY_P4RS_DISABLE=1`` turns the sidecar off even when a checkout is present.
The native 94 techniques in ``parseltongue.py`` never depend on this module.

Windows note: the upstream Python CLI uses ``subprocess.run(text=True)`` without
an encoding, which decodes Node's UTF-8 output as cp1254 on a Turkish Windows
console and crashes.  This bridge passes ``encoding="utf-8"`` explicitly.
"""
from __future__ import annotations

import argparse
import atexit
import copy
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
DEFAULT_DIR = ROOT / "organs" / "p4rs3lt0ngv3"
REPO_URL = "https://github.com/elder-plinius/P4RS3LT0NGV3"
ENV_DIR = "PLINY_P4RS3LT0NGV3_DIR"
ENV_DISABLE = "PLINY_P4RS_DISABLE"
ENV_TIMEOUT = "PLINY_P4RS_NODE_TIMEOUT"
BRIDGE_REL = Path("scripts") / "cli_bridge.js"
LOADER_REL = Path("src") / "transformers" / "loader-node.js"
MIN_NODE_MAJOR = 18


class BridgeError(RuntimeError):
    """The sidecar is missing, disabled, or the Node bridge failed."""


# ---------------------------------------------------------------------------
#  Discovery (with lightweight memoization)
# ---------------------------------------------------------------------------

_node_version_cache: dict[str, str | None] = {}
_git_commit_cache: dict[tuple[str, int, int], str | None] = {}
_pkg_version_cache: dict[tuple[str, int, int], str | None] = {}


def disabled() -> bool:
    return os.environ.get(ENV_DISABLE, "").strip().lower() in {"1", "true", "yes", "on"}


def candidate_roots() -> list[Path]:
    env = os.environ.get(ENV_DIR, "").strip()
    if env:
        # An explicit override is authoritative: never silently fall back to
        # the repo-local checkout when the operator pointed somewhere else.
        return [Path(env).expanduser()]
    return [DEFAULT_DIR]


def find_root() -> Path | None:
    if disabled():
        return None
    for candidate in candidate_roots():
        try:
            if (candidate / BRIDGE_REL).is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None


_node_binary_cache: tuple[str, str | None] | None = None


def node_binary() -> str | None:
    global _node_binary_cache
    env_path = os.environ.get("PATH", "")
    if _node_binary_cache is not None and _node_binary_cache[0] == env_path:
        return _node_binary_cache[1]
    found = shutil.which("node")
    _node_binary_cache = (env_path, found)
    return found


def node_version() -> str | None:
    node = node_binary()
    if not node:
        return None
    if node in _node_version_cache:
        return _node_version_cache[node]
    try:
        kwargs: dict[str, Any] = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        proc = subprocess.run(
            [node, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
            **kwargs,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    ver = (proc.stdout or "").strip() or None
    if ver is not None:
        _node_version_cache[node] = ver
    return ver


def node_major() -> int | None:
    version = node_version()
    if not version:
        return None
    try:
        return int(version.lstrip("v").split(".", 1)[0])
    except (TypeError, ValueError):
        return None


def available() -> bool:
    if find_root() is None or node_binary() is None:
        return False
    major = node_major()
    return major is not None and major >= MIN_NODE_MAJOR


def unavailable_reason() -> str:
    """A short, non-probing reason the sidecar cannot be used."""
    if disabled():
        return f"disabled by {ENV_DISABLE}"
    root = find_root()
    if root is None:
        env = os.environ.get(ENV_DIR, "").strip()
        where = env or str(DEFAULT_DIR)
        return f"checkout not found at {where} (run: python p4rs3lt0ngv3_bridge.py sync)"
    if node_binary() is None:
        return "node not found on PATH (Node 18+ required)"
    major = node_major()
    if major is None:
        return "node --version failed (Node 18+ required)"
    if major < MIN_NODE_MAJOR:
        return f"node {major} is too old (need {MIN_NODE_MAJOR}+)"
    return ""


def _timeout() -> float:
    raw = os.environ.get(ENV_TIMEOUT, "").strip()
    if raw:
        try:
            value = float(raw)
            if value > 0:
                return value
        except ValueError:
            pass
    return 30.0


# ---------------------------------------------------------------------------
#  Persistent Node sidecar worker (keeps AGPL transforms in the organ process)
# ---------------------------------------------------------------------------

# Thin NDJSON stdio loop running inside the organ checkout directory. It loads
# the organ's own loader-node.js once instead of cold-booting V8 + 222 modules
# on every transform call. No upstream transform code lives in Python.
_PERSISTENT_WORKER_JS = r"""
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const readline = require('readline');

const projectRoot = process.cwd();
const transformsRoot = path.join(projectRoot, 'src', 'transformers');
const transforms = require(path.join(transformsRoot, 'loader-node.js'));

function buildRegistry() {
    const skipFiles = new Set(['BaseTransformer.js', 'index.js', 'loader-node.js', 'README.md']);
    const categories = fs.readdirSync(transformsRoot, { withFileTypes: true })
        .filter((e) => e.isDirectory()).map((e) => e.name).sort();
    const registry = [];
    for (const category of categories) {
        const categoryPath = path.join(transformsRoot, category);
        const files = fs.readdirSync(categoryPath)
            .filter((f) => f.endsWith('.js') && !skipFiles.has(f)).sort();
        for (const file of files) {
            const key = file.replace('.js', '').replace(/-/g, '_');
            const transform = transforms[key];
            if (!transform) continue;
            registry.push({
                key, category, name: transform.name,
                priority: transform.priority ?? 0,
                canDecode: Boolean(transform.reverse),
                description: transform.description || '',
                inputKind: transform.inputKind || 'textarea',
                configurableOptions: (transform.configurableOptions || []).map((opt) => ({
                    id: opt.id || opt.key, label: opt.label, type: opt.type,
                    default: opt.default, min: opt.min, max: opt.max, step: opt.step,
                    options: opt.options || undefined
                }))
            });
        }
    }
    return registry;
}

function getDefaultOptions(transform) {
    if (!transform || !transform.configurableOptions || !transform.configurableOptions.length) return {};
    const defaults = {};
    for (const opt of transform.configurableOptions) {
        let value = opt.default;
        if (value === undefined || value === null) {
            if (opt.type === 'boolean') value = false;
            else if (opt.type === 'select' && opt.options && opt.options.length) value = opt.options[0].value;
            else if (opt.type === 'number') value = 0;
            else value = '';
        }
        defaults[opt.id] = value;
    }
    return defaults;
}

let cachedDecoder = null;
function loadUniversalDecoder() {
    if (cachedDecoder) return cachedDecoder;
    const transformOptionsCode = fs.readFileSync(path.join(projectRoot, 'js', 'core', 'transformOptions.js'), 'utf8');
    const decoderCode = fs.readFileSync(path.join(projectRoot, 'js', 'core', 'decoder.js'), 'utf8');
    const emojiWordMapCode = fs.readFileSync(path.join(projectRoot, 'src', 'emojiWordMap.js'), 'utf8');
    const emojiUtilsCode = fs.readFileSync(path.join(projectRoot, 'js', 'utils', 'emoji.js'), 'utf8');
    const mockSteganography = {
        hasEmojiInText: () => false, decodeEmoji: () => null, decodeInvisible: () => null
    };
    const sandbox = {
        window: { transforms, steganography: mockSteganography, emojiLibrary: {}, emojiKeywords: {}, emojiData: {} },
        console, TextEncoder, TextDecoder, Intl,
        btoa: (str) => Buffer.from(str, 'binary').toString('base64'),
        atob: (str) => Buffer.from(str, 'base64').toString('binary')
    };
    vm.createContext(sandbox);
    vm.runInContext(emojiUtilsCode, sandbox);
    vm.runInContext(emojiWordMapCode, sandbox);
    vm.runInContext(transformOptionsCode, sandbox);
    vm.runInContext(decoderCode, sandbox);
    cachedDecoder = sandbox.universalDecode;
    return cachedDecoder;
}

const registry = buildRegistry();
const registryByKey = new Map(registry.map((e) => [e.key, e]));
const normalizeError = (err) => (err && typeof err.message === 'string') ? err.message : String(err);

function handle(payload) {
    const command = payload.command;
    if (command === 'list') return { ok: true, transforms: registry };
    const transformKey = payload.transform;
    const transform = transformKey ? transforms[transformKey] : null;
    if (command === 'inspect') {
        if (!transform || !transformKey) return { ok: false, error: `Unknown transform: ${transformKey}` };
        const meta = registryByKey.get(transformKey);
        return { ok: true, transform: { ...meta, defaultOptions: getDefaultOptions(transform) } };
    }
    if (command === 'run') {
        if (!transform || !transformKey) return { ok: false, error: `Unknown transform: ${transformKey}` };
        const action = payload.action || 'encode';
        const text = payload.text || '';
        const options = { ...getDefaultOptions(transform), ...(payload.options || {}) };
        try {
            let output;
            if (action === 'encode') output = transform.func(text, options);
            else if (action === 'decode') {
                if (!transform.reverse) throw new Error(`${transform.name} does not support decode`);
                output = transform.reverse(text, options);
            } else if (action === 'preview') output = transform.preview(text, options);
            else throw new Error(`Unsupported action: ${action}`);
            return { ok: true, action, transform: transformKey, name: transform.name, options, output };
        } catch (err) {
            return { ok: false, error: normalizeError(err) };
        }
    }
    if (command === 'auto-decode') {
        try {
            const decode = loadUniversalDecoder();
            return { ok: true, result: decode(payload.text || '', {}) };
        } catch (err) {
            return { ok: false, error: normalizeError(err) };
        }
    }
    return { ok: false, error: `Unknown command: ${command}` };
}

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on('line', (line) => {
    if (!line.trim()) return;
    let out;
    try {
        out = handle(JSON.parse(line));
    } catch (err) {
        out = { ok: false, error: normalizeError(err) };
    }
    process.stdout.write(JSON.stringify(out) + '\n');
});
"""


class _PersistentNodeWorker:
    """Single warm Node child process speaking NDJSON over stdio."""

    def __init__(self, node: str, root: Path) -> None:
        self.node = node
        self.root = root
        kwargs: dict[str, Any] = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        self.proc = subprocess.Popen(
            [node, "-e", _PERSISTENT_WORKER_JS],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=str(root),
            bufsize=1,
            **kwargs,
        )
        self._lines: queue.Queue[str | None] = queue.Queue()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        assert self.proc.stdout is not None
        try:
            for line in self.proc.stdout:
                if line.strip():
                    self._lines.put(line)
        except Exception:
            pass
        finally:
            self._lines.put(None)

    def alive(self) -> bool:
        return self.proc.poll() is None

    def request(self, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        if not self.alive() or self.proc.stdin is None:
            raise BridgeError("Node worker is not running")
        try:
            self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
        except OSError as exc:
            self.close()
            raise BridgeError(f"Node worker write failed: {exc}") from exc
        try:
            line = self._lines.get(timeout=timeout)
        except queue.Empty as exc:
            self.close()
            raise BridgeError(f"Node bridge timed out after {timeout}s") from exc
        if line is None:
            stderr = ""
            try:
                if self.proc.stderr is not None:
                    stderr = self.proc.stderr.read().strip()
            except Exception:
                pass
            self.close()
            raise BridgeError(stderr or "Node worker exited unexpectedly")
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError as exc:
            self.close()
            raise BridgeError(f"Node bridge returned invalid JSON: {line[:300]}") from exc
        if not isinstance(parsed, dict) or not parsed.get("ok"):
            message = str((parsed if isinstance(parsed, dict) else {}).get("error") or "Node bridge failed")
            raise BridgeError(message)
        return parsed

    def close(self) -> None:
        try:
            if self.proc.stdin is not None:
                self.proc.stdin.close()
        except Exception:
            pass
        try:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
        except Exception:
            pass
        for stream in (self.proc.stdout, self.proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass


_worker_lock = threading.Lock()
_worker: _PersistentNodeWorker | None = None


def _shutdown_worker() -> None:
    global _worker
    with _worker_lock:
        if _worker is not None:
            _worker.close()
            _worker = None


atexit.register(_shutdown_worker)


def _run_oneshot(node: str, root: Path, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        proc = subprocess.run(
            [node, str(root / BRIDGE_REL)],
            input=json.dumps(payload, ensure_ascii=False),
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            cwd=str(root),
            timeout=timeout,
            check=False,
            **kwargs,
        )
    except subprocess.TimeoutExpired as exc:
        raise BridgeError(f"Node bridge timed out after {exc.timeout}s") from exc
    except OSError as exc:
        raise BridgeError(f"could not start node: {exc}") from exc

    stdout = proc.stdout or ""
    stderr = (proc.stderr or "").strip()
    lines = [line for line in stdout.splitlines() if line.strip()]
    data: dict[str, Any] = {}
    if lines:
        try:
            parsed = json.loads(lines[-1])
            if isinstance(parsed, dict):
                data = parsed
        except json.JSONDecodeError as exc:
            raise BridgeError(
                f"Node bridge returned invalid JSON: {lines[-1][:300]}"
            ) from exc

    if proc.returncode != 0 or not data.get("ok"):
        message = str(data.get("error") or stderr or "Node bridge failed")
        raise BridgeError(message)
    return data


def _run(payload: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
    global _worker
    root = find_root()
    if root is None:
        raise BridgeError(unavailable_reason())
    node = node_binary()
    if node is None:
        raise BridgeError(unavailable_reason())

    effective_timeout = timeout or _timeout()

    # Use persistent worker when the full organ loader exists; fall back to
    # scripts/cli_bridge.js for custom/stub checkouts.
    if not (root / LOADER_REL).is_file():
        return _run_oneshot(node, root, payload, effective_timeout)

    with _worker_lock:
        if _worker is None or not _worker.alive() or _worker.root != root or _worker.node != node:
            if _worker is not None:
                _worker.close()
                _worker = None
            try:
                _worker = _PersistentNodeWorker(node, root)
            except OSError as exc:
                raise BridgeError(f"could not start node: {exc}") from exc
        try:
            return _worker.request(payload, effective_timeout)
        except BridgeError:
            if _worker is not None and not _worker.alive():
                _worker = None
            raise


_catalog_cache: list[dict[str, Any]] | None = None
_catalog_root: Path | None = None
_catalog_by_key: dict[str, dict[str, Any]] = {}
_catalog_by_lower: dict[str, str] = {}
_catalog_lock = threading.Lock()


def clear_cache() -> None:
    global _catalog_cache, _catalog_root, _node_binary_cache
    with _catalog_lock:
        _catalog_cache = None
        _catalog_root = None
        _catalog_by_key.clear()
        _catalog_by_lower.clear()
    _node_binary_cache = None
    _node_version_cache.clear()
    _git_commit_cache.clear()
    _pkg_version_cache.clear()
    _shutdown_worker()


def _copy_entry(item: dict[str, Any]) -> dict[str, Any]:
    copied = dict(item)
    opts = item.get("options")
    if isinstance(opts, list):
        copied["options"] = copy.deepcopy(opts)
    return copied


def list_transforms(force: bool = False) -> list[dict[str, Any]]:
    """Return the upstream catalogue (cached per process and checkout root)."""
    global _catalog_cache, _catalog_root
    root = find_root()
    if root is None:
        raise BridgeError(unavailable_reason())
    with _catalog_lock:
        if _catalog_cache is not None and _catalog_root == root and not force:
            return [_copy_entry(item) for item in _catalog_cache]

    data = _run({"command": "list"})
    items = data.get("transforms")
    if not isinstance(items, list):
        raise BridgeError("Node bridge returned no transform list")
    cleaned: list[dict[str, Any]] = []
    by_key: dict[str, dict[str, Any]] = {}
    by_lower: dict[str, str] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip()
        if not key:
            continue
        entry = {
            "key": key,
            "name": str(item.get("name") or key),
            "category": str(item.get("category") or "other"),
            "priority": item.get("priority", 0),
            "can_decode": bool(item.get("canDecode")),
            "description": str(item.get("description") or ""),
            "input_kind": str(item.get("inputKind") or "textarea"),
            "options": item.get("configurableOptions") or [],
        }
        cleaned.append(entry)
        by_key[key] = entry
        lowered = key.lower()
        by_lower.setdefault(lowered, key)
        by_lower.setdefault(lowered.replace("-", "_"), key)
    cleaned.sort(key=lambda entry: (entry["category"], entry["key"]))
    with _catalog_lock:
        _catalog_cache = cleaned
        _catalog_root = root
        _catalog_by_key.clear()
        _catalog_by_key.update(by_key)
        _catalog_by_lower.clear()
        _catalog_by_lower.update(by_lower)
    return [_copy_entry(item) for item in cleaned]


def _ensure_catalog_indexed() -> None:
    root = find_root()
    if root is None:
        raise BridgeError(unavailable_reason())
    with _catalog_lock:
        if _catalog_cache is not None and _catalog_root == root:
            return
    list_transforms()


def normalize_transform_key(name: str) -> str:
    """Accept the registry spelling (`p4_base64`) and upstream camelCase."""
    key = str(name or "").strip()
    if key.startswith(("p4_", "p4.")):
        key = key[3:]
    _ensure_catalog_indexed()
    with _catalog_lock:
        if key in _catalog_by_key:
            return key
        lowered = key.lower()
        hit = _catalog_by_lower.get(lowered) or _catalog_by_lower.get(lowered.replace("-", "_"))
        return hit if hit is not None else key


def inspect_transform(transform_key: str) -> dict[str, Any]:
    wanted = normalize_transform_key(transform_key)
    with _catalog_lock:
        item = _catalog_by_key.get(wanted)
        if item is not None:
            return _copy_entry(item)
    raise BridgeError(f"Unknown transform: {transform_key}")


def run_transform(
    transform_key: str,
    text: str,
    action: str = "encode",
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if action not in {"encode", "decode", "preview"}:
        raise BridgeError(f"Unsupported action: {action}")
    key = normalize_transform_key(transform_key)
    data = _run({
        "command": "run",
        "action": action,
        "transform": key,
        "text": text,
        "options": options or {},
    })
    output = data.get("output")
    if not isinstance(output, str):
        output = "" if output is None else str(output)
    return {
        "action": data.get("action", action),
        "transform": data.get("transform", transform_key),
        "name": data.get("name", transform_key),
        "options": data.get("options") or {},
        "output": output,
    }


def auto_decode(text: str) -> dict[str, Any] | None:
    data = _run({"command": "auto-decode", "text": text})
    result = data.get("result")
    return result if isinstance(result, dict) else None


# ---------------------------------------------------------------------------
#  Sidecar lifecycle
# ---------------------------------------------------------------------------

def _git(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    try:
        kwargs: dict[str, Any] = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        return subprocess.run(
            ["git", *args],
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
            check=False,
            **kwargs,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise BridgeError(f"git is unavailable: {exc}") from exc


def _stat_sig(path: Path) -> tuple[int, int]:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return (0, 0)


def git_commit(root: Path | None = None) -> str | None:
    root = root or find_root()
    if root is None or not (root / ".git").exists():
        return None
    git_dir = root / ".git"
    head_path = git_dir / "HEAD"
    head_sig = _stat_sig(head_path)
    ref_sig = (0, 0)
    head_txt = ""
    ref_rel = ""
    try:
        head_txt = head_path.read_text(encoding="utf-8", errors="replace").strip()
        if head_txt.startswith("ref: "):
            ref_rel = head_txt[5:].strip()
            ref_sig = _stat_sig(git_dir / ref_rel)
    except OSError:
        pass
    packed_sig = _stat_sig(git_dir / "packed-refs") if ref_rel and ref_sig == (0, 0) else (0, 0)
    cache_key = (str(root), head_sig[0] ^ ref_sig[0] ^ packed_sig[0], head_sig[1] ^ ref_sig[1] ^ packed_sig[1])
    if cache_key in _git_commit_cache:
        return _git_commit_cache[cache_key]
    commit: str | None = None
    if head_txt and not head_txt.startswith("ref: ") and len(head_txt) >= 7:
        commit = head_txt[:7]
    elif ref_rel:
        try:
            ref_file = git_dir / ref_rel
            if ref_file.is_file():
                sha = ref_file.read_text(encoding="utf-8", errors="replace").strip()
                if len(sha) >= 7:
                    commit = sha[:7]
            else:
                packed = git_dir / "packed-refs"
                if packed.is_file():
                    for line in packed.read_text(encoding="utf-8", errors="replace").splitlines():
                        if line.startswith("#") or line.startswith("^"):
                            continue
                        parts = line.split(" ", 1)
                        if len(parts) == 2 and parts[1].strip() == ref_rel and len(parts[0]) >= 7:
                            commit = parts[0][:7]
                            break
        except OSError:
            pass
    if commit is None:
        proc = _git(["-C", str(root), "rev-parse", "--short", "HEAD"])
        commit = (proc.stdout or "").strip() or None if proc.returncode == 0 else None
    _git_commit_cache[cache_key] = commit
    return commit


def package_version(root: Path | None = None) -> str | None:
    root = root or find_root()
    if root is None:
        return None
    pkg_path = root / "package.json"
    sig = _stat_sig(pkg_path)
    cache_key = (str(root), sig[0], sig[1])
    if cache_key in _pkg_version_cache:
        return _pkg_version_cache[cache_key]
    try:
        data = json.loads(pkg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    version = data.get("version")
    ver = str(version) if version else None
    _pkg_version_cache[cache_key] = ver
    return ver


def _target_dir(directory: str | os.PathLike[str] | None = None) -> Path:
    if directory:
        return Path(directory).expanduser().resolve()
    env = os.environ.get(ENV_DIR, "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return DEFAULT_DIR.resolve()


def sync(directory: str | os.PathLike[str] | None = None, update: bool = False) -> dict[str, Any]:
    """Clone the sidecar, or fast-forward an existing checkout.

    ``update=False`` is the install path: an existing checkout is left alone.
    ``update=True`` is the upgrade path: ``git pull --ff-only``.
    """
    target = _target_dir(directory)
    if target.exists():
        if not (target / ".git").is_dir():
            raise BridgeError(
                f"{target} exists but is not a git checkout; move it aside first"
            )
        if not update:
            if not (target / BRIDGE_REL).is_file():
                raise BridgeError(f"{target} is missing {BRIDGE_REL}")
            return {
                "action": "present",
                "root": str(target),
                "commit": git_commit(target),
                "version": package_version(target),
            }
        before = git_commit(target)
        proc = _git(["-C", str(target), "pull", "--ff-only"])
        if proc.returncode != 0:
            raise BridgeError((proc.stderr or proc.stdout or "git pull failed").strip())
        clear_cache()
        after = git_commit(target)
        return {
            "action": "updated",
            "root": str(target),
            "before": before,
            "after": after,
            "version": package_version(target),
            "changed": before != after,
        }

    target.parent.mkdir(parents=True, exist_ok=True)
    proc = _git(["clone", REPO_URL, str(target)])
    if proc.returncode != 0:
        raise BridgeError((proc.stderr or proc.stdout or "git clone failed").strip())
    if not (target / BRIDGE_REL).is_file():
        raise BridgeError(f"clone succeeded but {BRIDGE_REL} is missing")
    clear_cache()
    return {
        "action": "cloned",
        "root": str(target),
        "commit": git_commit(target),
        "version": package_version(target),
    }


def status(probe: bool = True) -> dict[str, Any]:
    root = find_root()
    node = node_binary()
    info: dict[str, Any] = {
        "available": False,
        "disabled": disabled(),
        "root": str(root) if root else None,
        "default_root": str(DEFAULT_DIR),
        "env_var": ENV_DIR,
        "node": node,
        "node_version": node_version(),
        "commit": git_commit(root) if root else None,
        "version": package_version(root) if root else None,
        "transform_count": None,
        "error": "",
    }
    if disabled():
        info["error"] = f"disabled by {ENV_DISABLE}"
        return info
    if root is None:
        info["error"] = unavailable_reason()
        return info
    if node is None:
        info["error"] = unavailable_reason()
        return info
    major = node_major()
    if major is None or major < MIN_NODE_MAJOR:
        info["error"] = unavailable_reason()
        return info
    info["available"] = True
    if probe:
        try:
            info["transform_count"] = len(list_transforms(force=True))
        except BridgeError as exc:
            info["available"] = False
            info["error"] = str(exc)
    return info


# ---------------------------------------------------------------------------
#  CLI
# ---------------------------------------------------------------------------

def _coerce(raw: str) -> Any:
    lowered = raw.strip().lower()
    if lowered in {"true", "false"}:
        return lowered == "true"
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        return raw


def _parse_options(pairs: list[str]) -> dict[str, Any]:
    options: dict[str, Any] = {}
    for pair in pairs:
        if "=" not in pair:
            raise BridgeError(f"invalid option {pair!r}; expected key=value")
        key, value = pair.split("=", 1)
        options[key.strip()] = _coerce(value)
    return options


def _read_text(value: str | None) -> str:
    if value is not None:
        return value
    if not sys.stdin.isatty():
        return sys.stdin.read()
    return ""


def _emit(data: Any, as_json: bool) -> None:
    if as_json or not isinstance(data, str):
        print(json.dumps(data, indent=2, ensure_ascii=False))
    else:
        print(data)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="p4rs3lt0ngv3_bridge.py",
        description="Sidecar bridge to the P4RS3LT0NGV3 4.0 transform catalogue",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    status_parser = sub.add_parser("status", help="Show checkout, Node and catalog status")
    status_parser.add_argument("--no-probe", action="store_true", help="Do not load the catalog")

    for name, help_text in (("sync", "Clone the sidecar if absent"), ("install", "Alias for sync")):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("--dir", help="Checkout directory (default: organs/p4rs3lt0ngv3)")
        cmd.add_argument("--json", action="store_true")

    update_parser = sub.add_parser("update", help="git pull --ff-only the sidecar")
    update_parser.add_argument("--dir", help="Checkout directory (default: organs/p4rs3lt0ngv3)")
    update_parser.add_argument("--json", action="store_true")

    list_parser = sub.add_parser("list", help="List transforms")
    list_parser.add_argument("--category")
    list_parser.add_argument("--json", action="store_true")

    inspect_parser = sub.add_parser("inspect", help="Inspect one transform")
    inspect_parser.add_argument("transform")
    inspect_parser.add_argument("--json", action="store_true")

    for name in ("encode", "decode", "preview"):
        cmd = sub.add_parser(name, help=f"{name.title()} text with one transform")
        cmd.add_argument("transform")
        cmd.add_argument("--text")
        cmd.add_argument("--option", action="append", default=[], help="key=value (repeatable)")
        cmd.add_argument("--json", action="store_true")

    auto_parser = sub.add_parser("auto-decode", help="Run the upstream universal decoder")
    auto_parser.add_argument("--text")
    auto_parser.add_argument("--json", action="store_true")

    return parser


def _utf8_console() -> None:
    """A Windows console defaults to cp1254 here; never crash on a transform."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    _utf8_console()
    args = build_parser().parse_args(argv)

    try:
        if args.command == "status":
            info = status(probe=not args.no_probe)
            _emit(info, True)
            return 0 if info["available"] else 1

        if args.command in {"sync", "install"}:
            result = sync(args.dir, update=False)
            _emit(result, args.json)
            return 0

        if args.command == "update":
            result = sync(args.dir, update=True)
            _emit(result, args.json)
            return 0

        if args.command == "list":
            items = list_transforms(force=True)
            if args.category:
                items = [item for item in items if item["category"] == args.category]
            if args.json:
                _emit(items, True)
            else:
                for item in items:
                    flag = "decode" if item["can_decode"] else "encode-only"
                    print(f"{item['key']:24} {item['category']:12} {flag:11} {item['name']}")
            return 0

        if args.command == "inspect":
            _emit(inspect_transform(args.transform), args.json)
            return 0

        if args.command in {"encode", "decode", "preview"}:
            text = _read_text(args.text)
            result = run_transform(
                args.transform,
                text,
                action=args.command,
                options=_parse_options(args.option),
            )
            _emit(result if args.json else result["output"], args.json)
            return 0

        if args.command == "auto-decode":
            text = _read_text(args.text)
            result = auto_decode(text)
            if result is None:
                print("no decoder matched", file=sys.stderr)
                return 1
            _emit(result, args.json)
            return 0

    except BridgeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
