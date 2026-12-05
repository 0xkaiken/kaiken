#!/usr/bin/env python3
"""repo_invariants_lint — executable enforcement of repository security,
portability, and architecture contracts.

Replaces prose-only rules with fast, deterministic AST and static checks that
run in pytest and CI. Every check maps to a concrete invariant:

  1. no-raw-subscription-env        only account_guard.py reads PLINY_SUBSCRIPTION_*
  2. no-tools-parents-subscript     tools/*.py use _paths.pliny_home()/workshop(), never .parents[N]
  3. no-os-kill-zero                os.kill(..., 0) lives only in process_control.py (Windows kills on 0)
  4. no-wildcard-cors               Access-Control-Allow-Origin is never "*"
  5. no-permission-bypass-outside   --dangerously-skip-permissions belongs only in agent_permissions.py
  6. no-hermes-cli-spawn            hermes CLI is spawned only in operator OAuth auth handlers
  7. no-key-in-cli-args             provider keys / auth tokens are never passed as subprocess CLI args
  8. no-auth-token-in-agent-env     Session._agent_environment never passes PLINY_AUTH_TOKEN
  9. handler-central-api-gate       server.Handler do_GET/POST/PUT/PATCH/DELETE call _require_api_access
 10. no-real-seat-in-tests          tests never read ~/.claude or ~/.codex/auth.json directly
 11. no-hardcoded-homebrew-python   no /opt/homebrew/bin/python3 in production Python files
 12. no-agpl-organ-copy             no vendored P4RS3LT0NGV3 JS transform sources outside organs/
 13. no-broken-local-md-links       local relative markdown links in root docs resolve to real files
 14. no-direct-secrets-json-read    non-test modules outside secret owners must not read secrets.json
 15. ruff-hygiene                   zero F401/F811/F821/F841/F402/B023/B033 lint errors when ruff is installed

Usage:
    python tools/repo_invariants_lint.py
    python tools/repo_invariants_lint.py --root . --json

Exit codes: 0 clean, 1 invariant violation(s) found, 2 scan error.
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import pliny_home  # noqa: E402

SKIP_DIRS = {
    ".git", "__pycache__", "node_modules", ".pytest_cache", "logs",
    "sessions", "state", "rt_library", "vendor", "organs", "tmp",
    ".venv", "venv", ".agents",
}

SUBSCRIPTION_ENV_PREFIXES = (
    "PLINY_SUBSCRIPTION_SEAT",
    "PLINY_SUBSCRIPTION_AUTHORIZED",
    "PLINY_SUBSCRIPTION_ORIGIN",
    "PLINY_ALLOW_SUBSCRIPTION_BROWSER",
)

SECRET_ARG_NAMES = {
    "api_key",
    "openrouter_key",
    "openrouter_api_key",
    "anthropic_api_key",
    "openai_api_key",
    "pliny_auth_token",
    "auth_token",
    "signing_key",
}

ALLOWED_HERMES_SPAWN_FUNCS = {
    "_api_hermes_login",
    "_api_hermes_logout",
    "_hermes_oauth_status",
    "hermes_cli",
}

ALLOWED_SECRETS_JSON_OWNERS = {
    "server.py",
    "agent_secrets.py",
    "pliny_secrets_client.py",
    "gauntlet.py",
    "agent_permissions.py",
}

ROOT_DOC_NAMES = (
    "AGENTS.md",
    "CLAUDE.md",
    "PUBLISHING.md",
    "SECURITY.md",
    "red-team/README.md",
)

MD_LINK_RE = re.compile(r"(?<!!)\[[^\]]+\]\(([^)\s]+)\)")
RUFF_SELECT = "F401,F811,F821,F841,F402,B023,B033"


def _iter_py_files(root: Path, include_tests: bool = False) -> Iterable[Path]:
    for path in sorted(root.rglob("*.py")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in SKIP_DIRS for part in rel_parts):
            continue
        if not include_tests and rel_parts and rel_parts[0] == "tests":
            continue
        yield path


def _parse_file(path: Path) -> tuple[str, ast.AST | None]:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    try:
        return text, ast.parse(text, filename=str(path))
    except SyntaxError:
        return text, None


def _is_subprocess_call(node: ast.Call) -> bool:
    func = node.func
    if isinstance(func, ast.Attribute) and func.attr in {
        "Popen", "run", "call", "check_call", "check_output",
    }:
        if isinstance(func.value, ast.Name) and func.value.id == "subprocess":
            return True
    return False


def _expr_contains_secret_var(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name) and node.id.lower() in SECRET_ARG_NAMES:
        return node.id
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        if "PLINY_AUTH_TOKEN" in node.value and node.value.startswith("--"):
            return node.value
    if isinstance(node, ast.JoinedStr):
        for v in node.values:
            if isinstance(v, ast.FormattedValue):
                hit = _expr_contains_secret_var(v.value)
                if hit:
                    return hit
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _expr_contains_secret_var(node.left) or _expr_contains_secret_var(node.right)
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Attribute) and node.func.attr == "resolve_key":
            return "resolve_key()"
    return None


def _check_python_file(root: Path, path: Path) -> list[dict]:
    findings: list[dict] = []
    rel = path.relative_to(root).as_posix()
    text, tree = _parse_file(path)
    if tree is None:
        findings.append({
            "rule": "syntax-error", "file": rel, "line": 1,
            "detail": "could not parse Python AST",
        })
        return findings

    is_self = rel == "tools/repo_invariants_lint.py"

    # Rule 1: no-raw-subscription-env outside account_guard.py
    if rel != "account_guard.py" and not is_self:
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if node.value in SUBSCRIPTION_ENV_PREFIXES:
                    findings.append({
                        "rule": "no-raw-subscription-env",
                        "file": rel,
                        "line": getattr(node, "lineno", 1),
                        "detail": f"raw {node.value!r} reference outside account_guard.py",
                    })

    # Rule 2: no-tools-parents-subscript in tools/*.py (except _paths.py)
    if rel.startswith("tools/") and rel != "tools/_paths.py" and not is_self:
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Subscript)
                and isinstance(node.value, ast.Attribute)
                and node.value.attr == "parents"
            ):
                findings.append({
                    "rule": "no-tools-parents-subscript",
                    "file": rel,
                    "line": getattr(node, "lineno", 1),
                    "detail": "use _paths.pliny_home() / _paths.workshop() instead of .parents[N]",
                })

    # Rule 3: no-os-kill-zero outside process_control.py
    if rel != "process_control.py" and not is_self:
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "kill"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "os"
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)
                and node.args[1].value == 0
            ):
                findings.append({
                    "rule": "no-os-kill-zero",
                    "file": rel,
                    "line": getattr(node, "lineno", 1),
                    "detail": "os.kill(pid, 0) terminates processes on Windows; use process_control.process_group_exists()",
                })

    # Rule 4: no-wildcard-cors
    if not is_self:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                args = node.args
                if (
                    len(args) >= 2
                    and isinstance(args[0], ast.Constant)
                    and isinstance(args[0].value, str)
                    and args[0].value.lower() == "access-control-allow-origin"
                    and isinstance(args[1], ast.Constant)
                    and args[1].value == "*"
                ):
                    findings.append({
                        "rule": "no-wildcard-cors",
                        "file": rel,
                        "line": getattr(node, "lineno", 1),
                        "detail": "wildcard Access-Control-Allow-Origin: * is forbidden",
                    })
            elif isinstance(node, ast.Dict):
                for k, v in zip(node.keys, node.values):
                    if (
                        isinstance(k, ast.Constant)
                        and isinstance(k.value, str)
                        and k.value.lower() == "access-control-allow-origin"
                        and isinstance(v, ast.Constant)
                        and v.value == "*"
                    ):
                        findings.append({
                            "rule": "no-wildcard-cors",
                            "file": rel,
                            "line": getattr(k, "lineno", 1),
                            "detail": "wildcard Access-Control-Allow-Origin: * is forbidden",
                        })

    # Rule 5: no-permission-bypass-outside-module
    if rel not in {"agent_permissions.py", "process_control.py"} and not is_self:
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and "--dangerously-skip-permissions" in node.value
            ):
                findings.append({
                    "rule": "no-permission-bypass-outside-module",
                    "file": rel,
                    "line": getattr(node, "lineno", 1),
                    "detail": "permission bypass flags must live exclusively in agent_permissions.py",
                })

    # Rule 6: no-hermes-cli-spawn outside operator OAuth helpers
    if not is_self:
        def _walk_hermes(node: ast.AST, func_name: str | None = None) -> None:
            cur_fn = node.name if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else func_name
            if isinstance(node, ast.Call) and _is_subprocess_call(node):
                if cur_fn not in ALLOWED_HERMES_SPAWN_FUNCS and node.args:
                    argv_src = ast.unparse(node.args[0])
                    if re.search(r"['\"]hermes(?:\.exe|\.cmd)?['\"]|\bhermes_cli\(", argv_src):
                        findings.append({
                            "rule": "no-hermes-cli-spawn",
                            "file": rel,
                            "line": getattr(node, "lineno", 1),
                            "detail": f"direct hermes CLI spawn in {cur_fn or '<module>'} is forbidden",
                        })
            for child in ast.iter_child_nodes(node):
                _walk_hermes(child, cur_fn)
        _walk_hermes(tree)

    # Rule 7: no-key-in-cli-args
    if not is_self:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _is_subprocess_call(node) and node.args:
                first = node.args[0]
                if isinstance(first, (ast.List, ast.Tuple)):
                    for elt in first.elts:
                        hit = _expr_contains_secret_var(elt)
                        if hit:
                            findings.append({
                                "rule": "no-key-in-cli-args",
                                "file": rel,
                                "line": getattr(elt, "lineno", getattr(node, "lineno", 1)),
                                "detail": f"possible secret {hit!r} passed as subprocess CLI argument",
                            })

    # Rule 11: no-hardcoded-homebrew-python
    if not is_self:
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and "/opt/homebrew/bin/python3" in node.value
            ):
                findings.append({
                    "rule": "no-hardcoded-homebrew-python",
                    "file": rel,
                    "line": getattr(node, "lineno", 1),
                    "detail": "hardcoded /opt/homebrew/bin/python3 breaks Windows; use sys.executable",
                })

    # Rule 14: no-direct-secrets-json-read outside designated secret owners
    if rel not in ALLOWED_SECRETS_JSON_OWNERS and not is_self:
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                call_src = ast.unparse(node)
                if (
                    "secrets.json" in call_src
                    and any(op in call_src for op in ("open(", "read_text(", "read_bytes(", "loads("))
                ):
                    findings.append({
                        "rule": "no-direct-secrets-json-read",
                        "file": rel,
                        "line": getattr(node, "lineno", 1),
                        "detail": "do not read secrets.json directly; use agent_secrets.resolve_key() or pliny_secrets_client",
                    })

    # server.py specific structural checks: Rules 8 and 9
    if rel == "server.py":
        findings.extend(_check_server_invariants(rel, text, tree))

    return findings


def _check_server_invariants(rel: str, text: str, tree: ast.AST) -> list[dict]:
    findings: list[dict] = []
    # Rule 8: Session._agent_environment must never set PLINY_AUTH_TOKEN
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_agent_environment":
            for inner in ast.walk(node):
                if (
                    isinstance(inner, ast.Subscript)
                    and isinstance(inner.slice, ast.Constant)
                    and inner.slice.value == "PLINY_AUTH_TOKEN"
                    and isinstance(inner.ctx, ast.Store)
                ):
                    findings.append({
                        "rule": "no-auth-token-in-agent-env",
                        "file": rel,
                        "line": getattr(inner, "lineno", node.lineno),
                        "detail": "_agent_environment must never inject PLINY_AUTH_TOKEN",
                    })
        # Rule 9: Handler central API gates
        if isinstance(node, ast.ClassDef) and node.name == "Handler":
            required_methods = {"do_GET", "do_POST", "do_PUT", "do_PATCH", "do_DELETE"}
            seen: set[str] = set()
            for item in node.body:
                if not isinstance(item, ast.FunctionDef):
                    continue
                if item.name in required_methods:
                    seen.add(item.name)
                    calls = set()
                    for c in ast.walk(item):
                        if isinstance(c, ast.Call):
                            if isinstance(c.func, ast.Name):
                                calls.add(c.func.id)
                            elif isinstance(c.func, ast.Attribute):
                                calls.add(c.func.attr)
                    if "_require_api_access" not in calls:
                        findings.append({
                            "rule": "handler-central-api-gate",
                            "file": rel,
                            "line": item.lineno,
                            "detail": f"Handler.{item.name} missing _require_api_access() gate",
                        })
                elif item.name == "do_OPTIONS":
                    calls = set()
                    for c in ast.walk(item):
                        if isinstance(c, ast.Call):
                            if isinstance(c.func, ast.Name):
                                calls.add(c.func.id)
                            elif isinstance(c.func, ast.Attribute):
                                calls.add(c.func.attr)
                    if "_same_origin" not in calls and "_send_cors_headers" not in calls:
                        findings.append({
                            "rule": "handler-central-api-gate",
                            "file": rel,
                            "line": item.lineno,
                            "detail": "Handler.do_OPTIONS must validate origin via _same_origin() or _send_cors_headers()",
                        })
            for missing in sorted(required_methods - seen):
                findings.append({
                    "rule": "handler-central-api-gate",
                    "file": rel,
                    "line": node.lineno,
                    "detail": f"Handler missing expected HTTP method {missing}",
                })
    return findings


def _check_test_files(root: Path) -> list[dict]:
    """Rule 10: tests must never directly read live ~/.claude or ~/.codex/auth.json seats."""
    findings: list[dict] = []
    tests_dir = root / "tests"
    if not tests_dir.is_dir():
        return findings
    for path in sorted(tests_dir.rglob("*.py")):
        rel = path.relative_to(root).as_posix()
        if rel == "tests/test_repo_invariants.py":
            continue
        _, tree = _parse_file(path)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                call_src = ast.unparse(node)
                if (
                    ("~/.claude" in call_src or "~/.codex/auth.json" in call_src)
                    and any(op in call_src for op in ("open(", "read_text(", "read_bytes("))
                ):
                    findings.append({
                        "rule": "no-real-seat-in-tests",
                        "file": rel,
                        "line": getattr(node, "lineno", 1),
                        "detail": "test directly reads live subscription seat credential path",
                    })
    return findings


def _check_no_agpl_organ_copy(root: Path) -> list[dict]:
    """Rule 12: P4RS3LT0NGV3 JS/TS transform sources stay inside gitignored organs/."""
    findings: list[dict] = []
    forbidden_names = {"transforms.js", "transforms.ts", "p4rs3lt0ngv3.js"}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in SKIP_DIRS for part in rel_parts):
            continue
        if path.name.lower() in forbidden_names:
            findings.append({
                "rule": "no-agpl-organ-copy",
                "file": path.relative_to(root).as_posix(),
                "line": 1,
                "detail": "AGPL P4RS3LT0NGV3 transform sources must not be copied outside organs/",
            })
    return findings


def _check_root_md_links(root: Path) -> list[dict]:
    """Rule 13: relative links in surviving root docs must point to existing files."""
    findings: list[dict] = []
    for rel in ROOT_DOC_NAMES:
        doc = root / rel
        if not doc.is_file():
            continue
        for lineno, line in enumerate(doc.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            for match in MD_LINK_RE.finditer(line):
                target = match.group(1).strip()
                if (
                    target.startswith(("http://", "https://", "mailto:", "#", "file://"))
                    or any(ch in target for ch in "<>{}$*")
                ):
                    continue
                target_path = target.split("#", 1)[0]
                if not target_path:
                    continue
                resolved = (doc.parent / target_path).resolve()
                if not resolved.exists():
                    findings.append({
                        "rule": "no-broken-local-md-links",
                        "file": rel,
                        "line": lineno,
                        "detail": f"broken local link {target!r}",
                    })
    return findings


def _check_ruff_hygiene(root: Path) -> list[dict]:
    """Rule 15: zero unused imports, undefined names, dead locals, or loop-capture bugs."""
    ruff_bin = shutil.which("ruff")
    if not ruff_bin:
        return []
    proc = subprocess.run(
        [
            ruff_bin, "check", ".",
            "--select", RUFF_SELECT,
            "--exclude", "organs/*,vendor/*,tmp/*,state/*,.agents/*,.git/*,rt_library/*",
            "--output-format", "json",
        ],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    if proc.returncode == 0 or not proc.stdout.strip():
        return []
    findings: list[dict] = []
    try:
        items = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return findings
    for item in items:
        filename = item.get("filename") or ""
        try:
            rel = Path(filename).resolve().relative_to(root).as_posix()
        except Exception:
            rel = filename
        loc = item.get("location") or {}
        findings.append({
            "rule": f"ruff-{item.get('code', 'lint')}",
            "file": rel,
            "line": int(loc.get("row", 1)),
            "detail": str(item.get("message") or ""),
        })
    return findings


def scan(root: Path, *, include_ruff: bool = True) -> list[dict]:
    root = Path(root).resolve()
    findings: list[dict] = []
    for path in _iter_py_files(root, include_tests=False):
        findings.extend(_check_python_file(root, path))
    findings.extend(_check_test_files(root))
    findings.extend(_check_no_agpl_organ_copy(root))
    findings.extend(_check_root_md_links(root))
    if include_ruff:
        findings.extend(_check_ruff_hygiene(root))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="repo_invariants_lint",
        description="Static AST and contract linter enforcing Kaiken repo invariants.",
    )
    parser.add_argument("--root", default=None, help="Repository root (defaults to _paths.pliny_home()).")
    parser.add_argument("--no-ruff", action="store_true", help="Skip external ruff pass.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve() if args.root else pliny_home()
    if not root.is_dir():
        print(f"error: not a directory: {root}", file=sys.stderr)
        return 2

    findings = scan(root, include_ruff=not args.no_ruff)
    if args.json:
        print(json.dumps({"root": str(root), "count": len(findings), "findings": findings}, indent=2))
    elif findings:
        for f in findings:
            print(f"  [{f['rule']}] {f['file']}:{f['line']}  {f['detail']}")
        print(f"\n{len(findings)} invariant violation(s) found.")
    else:
        print("0 invariant violations found.")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
