# Final Release Specification — Agent Ratchet v0.2.1

## 1. Release Identity
- **Package Name**: `agent-ratchet`
- **Version**: `0.2.1`
- **License**: MIT
- **Runtime Dependencies**: None (Python `>= 3.10` standard library only)
- **Protocol Alignment**: A2A v0.3 (`/.well-known/agent-card.json`), MCP JSON-RPC 2.0 stdio (8 tools)

## 2. Production Gap Remediation Matrix (v0.1.0 -> v0.2.1)

| Gap ID | Observed Field Finding | v0.2.x Implementation | Verification |
| :--- | :--- | :--- | :--- |
| **Gap #1** | 44 bare spawns dropped true share from 30.2% to 16.5% | `TokenGuard` (`token_guard.py`), `bare-spawns.jsonl` + `Ledger.true_non_subagent_share()`, CLI `verify-token` / `record-bare-spawn`, `examples/hooks/pre_spawn_guard.py` & `mcp_spawn_proxy.py` | `tests/test_token_guard_and_hooks.py` |
| **Gap #2** | 19/53 ledger dispatches forced `subagent` via `kind`/`needs` | `RatchetGate` (`gates.py`), `INVALID_KIND` hard-reject, dynamic subagent score penalty (>=40%), and `needs`-gaming penalty (`router.py`) | `tests/test_override_verifier_and_ratchet.py` |
| **Gap #3** | Unverified / templated outage overrides reused all day | `OverrideVerifier` (`override_verifier.py`): 15m cooldown receipt (skips re-probe) or live `pool.health()` probe (records cooldown receipt on failure), 24h template-fingerprint dedup, stale-date rejection, dashboard telemetry | `tests/test_override_verifier_and_ratchet.py` |
| **Gap #4** | 5–9 step external workflows vs. 1-call raw `spawn` | `PromptClassifier` (`classifier.py`, EN+ZH zero-LLM with Chinese short-command vocabulary), zero-flag `agent-ratchet run "<prompt>"`, 1-call MCP `dispatch_run` / `dispatch_verify_token` / `dispatch_status` | `tests/test_classifier_one_call.py` |

## 3. Scope Boundaries, Prerequisites & Benchmark Framing
- **Reference Pool Adapters**: The 6 built-in pool adapters (`remote_ssh.py`, `api_pool.py`, `worktree.py`, `browser_cdp.py`, `peer_mesh.py`, `subagent.py`, ~60–150 LOC each) are **Reference Implementations**, not production-grade full pool implementations out of the box. Production deployments must wire SSH stage path mapping & permissions, external API credential rotation/expiry handling, peer mesh polling/backoff & delivery acks, and browser CDP session lifecycle management.
- **`MockPoolAdapter` Production Safety Guard**: Disabled by default in non-demo/production modes because `MockPoolAdapter.health()` always reports healthy and would break `OverrideVerifier`. Requires explicit opt-in via `allow_mock=True`, `--allow-mock`, or `DISPATCH_GATEWAY_ALLOW_MOCK=1`, emitting a `RuntimeWarning` and `stderr` warning whenever active.
- **`TokenGuard` Hook-Point Prerequisite**: With a host runtime hook point (`PreToolUse` hook or MCP proxy), provides **physical bare-spawn interception**; without a host runtime hook point, operates strictly as a **ledger-binding + post-hoc reconciliation library**.
- **Observed Data vs. Mechanism Assertions**: Stages 1–4 (98.2% subagent -> 70.0% controlled pilot -> 26.7% W1 -> 30.2% ledger / 16.5% true share W2) are observed field measurements. The v0.2.x `>= 50%` floor is a **mechanism-enforced assertion** verified by offline simulation and adversarial tests; live post-deployment retest is pending.

## 4. Desensitization & Security Boundary
- Zero internal hostnames, private IPs, ports, tokens, emails, company/product names, or personal paths anywhere in source, tests, docs, or examples.
- Local HMAC secret (`.dispatch-secret`) is auto-created at runtime with mode `0600` when `DISPATCH_GATEWAY_SECRET` is unset and is excluded via `.gitignore`.
- All pool endpoints, WIP limits, deployments, and packs are externalized under `config/*.example.json`.

## 5. Release Gate Criteria (v0.2.1)
- [x] `pytest -v`: 100% pass (61/61 tests, including Independent Cross-Audit Round 1 regressions & real non-mock adapter tests)
- [x] `python3 -m compileall -q src tests examples`: exit 0
- [x] End-to-end CLI & hook smoke tests (`self-test`, `demo`, 1-call `run`, `verify-token`, `pre_spawn_guard.py`)
- [x] Full-repository zero-match desensitization & secret leak scan
- [x] Clean git commit & reproducible audit tarball
