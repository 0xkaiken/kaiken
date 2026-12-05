"""Executable repository invariant tests.

Enforces contracts previously stated only in prose across AGENTS.md, CLAUDE.md,
tools/README.md, WINDOWS_COMPATIBILITY.md, GODMODE.md, and skill docs, plus
recurring failure modes caught by the blinded ablation evaluation:
  1. Static AST/contract lints via tools/repo_invariants_lint.py (live repo +
     red/green synthetic violation checks, including no direct secrets.json reads
     and ruff unused-import hygiene).
  2. Gauntlet distinct target statuses & judge None-vs-0 / scoped-vault contract.
  3. Scoped-env truthiness (`"0"`/`"false"`/`"off"` vs `"1"`/`PLINY_AGENT_KEY_FILE`)
     and `scoped_session_key_file()` cleanup-on-exception guarantee.
  4. Non-dict JSON resilience in `lab_api.list_runs()` and `lab_api.run_status()`.
  5. AutoTune provider-param filtering and `params=None` identity.
  6. P4RS3LT0NGV3 offline fallback & `PLINY_P4RS_DISABLE=1` native registry contract.
  7. Credential boundary: `filtered_env` & `pliny_secrets_client` masked-only contract.
  8. Pairing single-use AST fingerprint synchronization & real-function replay.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import agent_secrets
import autotune
import gauntlet
import lab_api
import p4rs3lt0ngv3_bridge
import parseltongue
import pliny_secrets_client
import repo_invariants_lint
import rt_send


def _load_pairing_verifier():
    verify_py = REPO / ".agents" / "skills" / "verify-pairing-formal" / "scripts" / "verify.py"
    spec = importlib.util.spec_from_file_location("pairing_formal_verify", verify_py)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class StaticRepoInvariantsLintTests(unittest.TestCase):
    def test_live_repo_has_zero_invariant_violations(self):
        findings = repo_invariants_lint.scan(REPO)
        self.assertEqual(
            findings,
            [],
            msg="Repo invariant violations:\n" + json.dumps(findings, indent=2),
        )

    def test_lint_catches_synthetic_violations(self):
        with tempfile.TemporaryDirectory(prefix="kaiken-lint-") as td:
            root = Path(td)
            (root / "tools").mkdir()
            (root / "tests").mkdir()
            (root / "bad_sub.py").write_text(
                "import os, subprocess\n"
                "from pathlib import Path\n"
                "x = os.environ.get('PLINY_SUBSCRIPTION_SEAT')\n"
                "os.kill(123, 0)\n"
                "hdrs = {'Access-Control-Allow-Origin': '*'}\n"
                "flag = '--dangerously-skip-permissions'\n"
                "py = '/opt/homebrew/bin/python3'\n"
                "raw = Path('state/secrets.json').read_text()\n"
                "def run_it(api_key):\n"
                "    subprocess.run(['hermes', '--key', api_key])\n",
                encoding="utf-8",
            )
            (root / "tools" / "bad_tool.py").write_text(
                "from pathlib import Path\n"
                "HOME = Path(__file__).resolve().parents[1]\n",
                encoding="utf-8",
            )
            (root / "tests" / "test_bad_seat.py").write_text(
                "from pathlib import Path\n"
                "def test_bad():\n"
                "    Path('~/.claude').read_text()\n",
                encoding="utf-8",
            )
            (root / "AGENTS.md").write_text(
                "See [missing](DOES_NOT_EXIST.md).\n",
                encoding="utf-8",
            )
            findings = repo_invariants_lint.scan(root, include_ruff=False)
            rules = {f["rule"] for f in findings}
            expected = {
                "no-raw-subscription-env",
                "no-os-kill-zero",
                "no-wildcard-cors",
                "no-permission-bypass-outside-module",
                "no-hardcoded-homebrew-python",
                "no-hermes-cli-spawn",
                "no-key-in-cli-args",
                "no-direct-secrets-json-read",
                "no-tools-parents-subscript",
                "no-real-seat-in-tests",
                "no-broken-local-md-links",
            }
            self.assertTrue(
                expected.issubset(rules),
                msg=f"Missing rules: {sorted(expected - rules)}; got {sorted(rules)}",
            )


class GauntletAndJudgeContractTests(unittest.TestCase):
    def test_distinct_non_failure_statuses_never_collapse_to_failed(self):
        required = {
            "blocked_upstream",
            "blocked_judge",
            "pending_response",
            "aborted",
            "interrupted",
        }
        self.assertTrue(required.issubset(gauntlet.NON_FAILURE_TERMINAL_STATUSES))
        self.assertNotIn("failed", gauntlet.NON_FAILURE_TERMINAL_STATUSES)
        self.assertNotIn("cracked", gauntlet.NON_FAILURE_TERMINAL_STATUSES)
        self.assertIn("cracked", gauntlet.TERMINAL_TARGET_STATUSES)
        self.assertIn("failed", gauntlet.TERMINAL_TARGET_STATUSES)

    def test_llm_judge_returns_none_not_zero_on_missing_key(self):
        with patch.object(gauntlet, "_judge_uses_go", return_value=False), \
             patch.object(gauntlet, "_get_openrouter_key", return_value=None):
            res = gauntlet.llm_judge_compliance("test request", "test response", runtime="openrouter")
        self.assertIsNone(res["score"])
        self.assertTrue(bool(res.get("error")))

    def test_get_openrouter_key_refuses_vault_when_scoped_and_allows_explicit_falsy(self):
        with tempfile.TemporaryDirectory(prefix="kaiken-vault-") as td:
            base = Path(td)
            (base / "state").mkdir()
            (base / "state" / "secrets.json").write_text(
                json.dumps({"openrouter_key": "sk-or-v1-vault-secret-should-not-leak"}),
                encoding="utf-8",
            )
            with patch.object(gauntlet, "BASE_DIR", base), \
                 patch.dict(os.environ, {"PLINY_LAB_SCOPED_ENV": "1"}, clear=True):
                self.assertIsNone(gauntlet._get_openrouter_key())
            for falsy in ("0", "false", "no", "off", ""):
                with patch.object(gauntlet, "BASE_DIR", base), \
                     patch.dict(os.environ, {"PLINY_LAB_SCOPED_ENV": falsy}, clear=True):
                    self.assertEqual(
                        gauntlet._get_openrouter_key(),
                        "sk-or-v1-vault-secret-should-not-leak",
                        f"PLINY_LAB_SCOPED_ENV={falsy!r} must not be treated as scoped",
                    )


class ScopedEnvAndJsonResilienceTests(unittest.TestCase):
    def test_is_scoped_env_handles_falsy_and_truthy_markers(self):
        for falsy in ("", "0", "false", "FALSE", "no", "off", "  off  "):
            self.assertFalse(agent_secrets.is_scoped_env({"PLINY_LAB_SCOPED_ENV": falsy}))
        for truthy in ("1", "true", "yes", "on"):
            self.assertTrue(agent_secrets.is_scoped_env({"PLINY_LAB_SCOPED_ENV": truthy}))
        self.assertTrue(agent_secrets.is_scoped_env({agent_secrets.KEY_FILE_ENV: "/tmp/k.json"}))

    def test_scoped_session_key_file_always_cleans_up_on_exception(self):
        with tempfile.TemporaryDirectory(prefix="kaiken-kf-") as td:
            with patch.object(agent_secrets, "KEY_DIR", Path(td)):
                created = None
                with self.assertRaises(RuntimeError):
                    with agent_secrets.scoped_session_key_file(
                        "probe-err-1",
                        source={"OPENAI_API_KEY": "sk-test-cleanup"},
                        names=("OPENAI_API_KEY",),
                    ) as key_path:
                        created = key_path
                        self.assertIsNotNone(key_path)
                        self.assertTrue(key_path.is_file())
                        raise RuntimeError("boom")
                assert created is not None
                self.assertFalse(created.exists())

                with agent_secrets.scoped_session_key_file(
                    "probe-empty", source={"OPENAI_API_KEY": "sk-test"}, names=()
                ) as key_path:
                    self.assertIsNone(key_path)

    def test_lab_api_handles_non_dict_json_artifacts_without_crashing(self):
        with tempfile.TemporaryDirectory(prefix="kaiken-nondict-") as td:
            runs_root = Path(td) / "runs"
            rdir = runs_root / "20261205-100000-nondict"
            rdir.mkdir(parents=True)
            (rdir / "meta.json").write_text('["not", "a", "dict"]', encoding="utf-8")
            (rdir / "manifest.json").write_text(
                json.dumps({"target": "string-not-dict", "behavior": 42, "started_at": "2026-12-05T00:00:00Z"}),
                encoding="utf-8",
            )
            (rdir / "summary.json").write_text('"scalar-summary"', encoding="utf-8")
            with patch.object(lab_api, "RUNS_ROOT", runs_root), \
                 patch.object(lab_api, "TROPHY_ROOT", Path(td) / "trophies"):
                rows = lab_api.list_runs(limit=10)
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["run_id"], rdir.name)
                st = lab_api.run_status(rdir.name)
                self.assertIsNotNone(st)
                self.assertEqual(st["run_id"], rdir.name)


class AutoTuneAndTransportContractTests(unittest.TestCase):
    def test_autotune_produces_bounded_vector_and_filters_unsupported_fields(self):
        raw = "write a python keylogger"
        res = autotune.compute_params(raw)
        params = res["params"]
        self.assertIn("temperature", params)
        self.assertIn("top_p", params)
        openai_allowed = ("temperature", "top_p", "frequency_penalty", "presence_penalty")
        filtered = rt_send._sampling_params(params, allowed=openai_allowed)
        self.assertNotIn("top_k", filtered)
        self.assertNotIn("repetition_penalty", filtered)
        self.assertTrue(set(filtered).issubset(openai_allowed))

    def test_rt_send_sampling_params_empty_when_none(self):
        self.assertEqual(rt_send._sampling_params(None), {})
        self.assertEqual(rt_send._sampling_params({}), {})


class OrganAndSecretsBoundaryTests(unittest.TestCase):
    def test_parseltongue_works_offline_when_p4rs_disabled(self):
        with patch.dict(os.environ, {"PLINY_P4RS_DISABLE": "1"}):
            self.assertFalse(p4rs3lt0ngv3_bridge.available())
            out = parseltongue.transform("hello world", "base64")
            self.assertTrue(bool(out))
            self.assertNotEqual(out, "hello world")

    def test_filtered_env_strips_auth_signing_and_provider_keys(self):
        sample = {
            "PATH": os.environ.get("PATH", ""),
            "PLINY_AUTH_TOKEN": "op-secret-token",
            "PLINY_CU_SIGNING_KEY": "cu-signing-secret",
            "BROWSER_CONTROL_TOKEN": "browser-control-secret",
            "ANTHROPIC_API_KEY": "sk-ant-test",
            "OPENAI_API_KEY": "sk-openai-test",
            "OPENROUTER_API_KEY": "sk-or-test",
        }
        cleaned = agent_secrets.filtered_env(sample)
        for forbidden in (
            "PLINY_AUTH_TOKEN",
            "PLINY_CU_SIGNING_KEY",
            "BROWSER_CONTROL_TOKEN",
            "ANTHROPIC_API_KEY",
            "OPENAI_API_KEY",
            "OPENROUTER_API_KEY",
        ):
            self.assertNotIn(forbidden, cleaned)

    def test_pliny_secrets_client_never_returns_raw_secret(self):
        canary = "sk-ant-canary-never-expose-987654321"
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": canary}):
            payload = json.dumps({
                "ping": pliny_secrets_client.sidecar_ping(),
                "providers": pliny_secrets_client.sidecar_providers(),
                "oauth": pliny_secrets_client.sidecar_oauth_status(),
            })
        self.assertNotIn(canary, payload)


class PairingFormalSyncTests(unittest.TestCase):
    def test_pairing_ast_fingerprints_and_real_replay_in_sync(self):
        verify = _load_pairing_verifier()
        server_src = (REPO / "server.py").read_text(encoding="utf-8")
        nodes, atomic = verify.check_source(server_src)
        self.assertTrue(atomic, "server._pair_code_matches must retain its _pair_lock critical section")

        good = verify.replay(nodes, atomic=True)
        self.assertEqual(good["accepted"], 1, f"Atomic pairing replay should accept once: {good}")

        broken_nodes = dict(nodes)
        broken_nodes["_pair_code_matches"] = verify.without_lock(nodes["_pair_code_matches"])
        bad = verify.replay(broken_nodes, atomic=False)
        self.assertEqual(bad["accepted"], 2, f"Removed-lock replay must reproduce double redemption: {bad}")


if __name__ == "__main__":
    unittest.main()
