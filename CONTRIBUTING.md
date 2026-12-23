# Contributing to Agent Ratchet

Thank you for your interest in contributing to **Agent Ratchet**!

## Core Engineering Principles

1. **Zero external runtime dependencies**: `src/dispatch_gateway/` must remain pure Python 3.10+ standard library so any agent host can drop it in with zero dependency conflicts.
2. **Friction reversal over soft rules**: If an agent keeps misrouting or bypassing a workflow, reduce friction on the right path or add a code-enforced hard gate — do not add another paragraph of prose instructions.
3. **Every gate needs a red test**: Any new hard gate in `src/dispatch_gateway/gates.py` must ship with at least one red test (proving the bad dispatch is blocked) and one green test (proving legitimate work passes).
4. **Honest boundaries**: Document what is mechanically enforced vs. what is audited post-hoc (e.g., bare spawns without a host-level spawn interceptor).

## Local Development

```bash
git clone https://github.com/gjx55067hhh/agent-ratchet.git
cd agent-ratchet
pip install -e ".[dev]"
pytest -v
agent-ratchet self-test
agent-ratchet demo --out /tmp/demo.html
```

## Adding a New Pool Plugin

1. Implement a subclass of `PoolAdapter` in `src/dispatch_gateway/pools/<your_pool>.py`.
2. Add a corresponding deployment entry in `config/deployments.example.json`.
3. Add unit tests in `tests/` using mocked transport (no live API keys required in CI).
4. Document configuration environment variables in `docs/PLUGIN_GUIDE.md`.

## Pull Request Checklist

- [ ] `pytest -v` passes with 100% green tests
- [ ] `agent-ratchet self-test` exits 0
- [ ] No hardcoded IPs, credentials, private URLs, or personal paths
- [ ] Docs updated (`README.md`, `README.zh-CN.md`, or `docs/`) where relevant
