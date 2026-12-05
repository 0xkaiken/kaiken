# AGENTS.md

Live-session guardrails (code-level contracts are enforced by `python -X utf8 tools/repo_invariants_lint.py` and `python -X utf8 -m pytest tests/`):

- **Subscription seats:** Never spend a user's Anthropic or OpenAI consumer subscription (`~/.claude/`, `~/.codex/auth.json`, or `claude.ai`/`chatgpt.com` browser cookies) without an explicit one-time operator request. Use metered API keys (`agent_secrets.resolve_key()`) or mocks.
- **Live secret hygiene:** Never read, print, or copy raw values from `.env` or `state/secrets.json` into output or diffs.
- **Isolation honesty:** Same-OS-user file permissions and `agent_permissions` denies are deterrence, not an OS sandbox. Never present them as isolation.
- **Verification:** Prove fixes and claims with targeted tests or reproducible failures rather than speculative review loops.

Read [CLAUDE.md](CLAUDE.md) before changing auth/pairing, Computer Use capabilities, red-team/gauntlet scoring, `tools/` path resolution, or the `p4rs3lt0ngv3` sidecar.
