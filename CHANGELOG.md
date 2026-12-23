# Changelog

All notable changes to Agent Ratchet are documented in this file.

## [0.2.1] - 2026-12-23

### Changed & Fixed (Independent Cross-Audit Round 1)
- **Chinese Short-Command Classification (`PromptClassifier`)**:
  - Expanded Chinese and English short-command rules in `src/dispatch_gateway/classifier.py` so code-fix prompts like `"修这个bug"`, `"修复登录报错"`, `"修bug"`, `"改一下这个函数"`, `"帮我加个单测"`, and `"写个脚本批量重命名"` reliably route to `code` (`remote`/`worktree`) instead of falling through to `research`.
  - Added 17 parametrized Chinese short-command regression tests in `tests/test_classifier_one_call.py`.
- **`MockPoolAdapter` Production Safety Guard**:
  - Disabled `MockPoolAdapter` by default in non-demo/production modes (`MockPoolDisabledError` / `MOCK_POOL_DISABLED`) so an always-healthy mock pool cannot silently break `OverrideVerifier`.
  - Added explicit opt-in via `allow_mock=True`, CLI `--allow-mock`, or `DISPATCH_GATEWAY_ALLOW_MOCK=1` (while `demo` and `self-test` opt in explicitly) and emit both `RuntimeWarning` and `stderr` notice whenever mock pools are active.
- **Real Non-Mock `OverrideVerifier` Probe & Receipt Lifecycle**:
  - `OverrideVerifier` now records a 15m cooldown receipt upon `OK_LIVE_PROBE_FAILED` and skips re-probing on subsequent overrides within TTL (`OK_COOLDOWN_RECEIPT`), then rejects overrides with `OVERRIDE_POOL_ACTUALLY_HEALTHY` once the pool recovers and cooldown expires.
  - Added real local TCP probe and built-in `RemoteSshPoolAdapter` / `ApiPoolAdapter` tests with `allow_mock=False`.
- **Honest Scope, Prerequisite & Benchmark Documentation**:
  - Explicitly framed the 6 built-in pool adapters as **Reference Implementations / Reference Adapters** with a **Production Integration Checklist**.
  - Explicitly documented the `TokenGuard` host runtime hook-point prerequisite (physical interception with hook point vs. ledger-binding + post-hoc reconciliation library without hook point).
  - Clearly separated **Observed Field Measurements** (Stages 1–4) from **v0.2.x Mechanism-Enforced Floor** across all docs and regenerated `assets/benchmark-friction.png`.

## [0.2.0] - 2026-12-23

### Added
- **Physical Spawn Interception (`TokenGuard` + Hooks)**:
  - Added `src/dispatch_gateway/token_guard.py` issuing HMAC-SHA256 signed, ledger-bound, single-use `dispatch_token`s (`dg_tok_<payload>.<sig>`) exclusively for gateway-approved `subagent` routes (using `DISPATCH_GATEWAY_SECRET` or auto-created `0600` local secret file).
  - Added `bare_spawns` persistence (`bare-spawns.jsonl`) and `Ledger.true_non_subagent_share(window=...)` so every bare spawn immediately penalizes the rolling denominator.
  - Added CLI commands `agent-ratchet verify-token` and `agent-ratchet record-bare-spawn`.
  - Added drop-in enforcement shims `examples/hooks/pre_spawn_guard.py` (`PreToolUse` hook exiting with code `2`) and `examples/hooks/mcp_spawn_proxy.py` (JSON-RPC 2.0 MCP proxy).
- **Anti-Gaming Routing Weights & 50% `RatchetGate`**:
  - Added `RatchetGate` in `gates.py` hard-blocking new `subagent` dispatches (`RATCHET_GATE_BLOCKED`) whenever `true_non_subagent_share` drops below 50% without a mechanically verified override.
  - Upgraded `Router.route()` with `INVALID_KIND` hard-rejection, dynamic subagent score penalties above 40% rolling share, and `needs` gaming penalties against vague `local_context`/`context-heavy` tags on external-first tasks.
- **Mechanical Override Verification (`OverrideVerifier`)**:
  - Added `src/dispatch_gateway/override_verifier.py` verifying outage claims against recent cooldown/failure receipts (15m TTL) or live `pool.health()` probes (`OVERRIDE_POOL_ACTUALLY_HEALTHY` if external pool is healthy).
  - Added canonical template-fingerprint deduplication (`OVERRIDE_TEMPLATE_REUSE_BLOCKED` after >2 reuses in 24h) and stale-date rejection (`OVERRIDE_STALE_REASON`), surfaced in `dashboard.py`.
- **Zero-Friction 1-Call UX (`PromptClassifier` + MCP `dispatch_run`)**:
  - Added `src/dispatch_gateway/classifier.py` (zero-LLM deterministic EN+ZH prompt classifier with `explain()` trace).
  - Upgraded `agent-ratchet run "<prompt>"` to require zero flags (`--kind`, `--needs`, `--title` all auto-inferred).
  - Upgraded MCP server with 1-call `dispatch_run`, `dispatch_verify_token`, and `dispatch_status` tools (8 tools total).
- **4-Stage Empirical Benchmarks & Red-Tests**:
  - Expanded `benchmarks/PILOT_REPORT.md` and `assets/benchmark-friction.png` to cover all 4 empirical field stages (98.2% -> 70.0% -> 26.7% -> 16.5% true share -> v0.2.0 fixes).
  - Added 13 adversarial red/green tests across `test_token_guard_and_hooks.py`, `test_override_verifier_and_ratchet.py`, and `test_classifier_one_call.py` (40 tests total).

## [0.1.0] - 2026-12-23

### Added
- Equal-weight multi-pool `Router` with hard constraints (`HARD_ONLY` / `HARD_IGNORE`), browser guard, cooldown persistence, cross-pool-first fallbacks, and Little's Law WIP avoidance.
- Hard gates (`kind_gate`, `manual_subagent_gate`, `independent_audit_gate`, `consecutive_subagent_gate`, `stale_override_gate`, `wip_cap_gate`, taskbook preflight, and `pack_gate` across 10 task kinds).
- A2A Task state machine JSONL `Ledger` with verifiable evidence close, silence alarms, and bare-spawn denominator audit.
- `PoolAdapter` plugin interface with 6 built-in pool implementations + zero-key `MockPoolAdapter`.
- Standalone static HTML telemetry dashboard, live manifest generator/validator, A2A v0.3 Agent Card exporter, and zero-dependency JSON-RPC 2.0 MCP stdio server.
- Zero-key 10-task `demo` and `self-test` CLI commands, 27 `pytest` tests, CI workflow, and bilingual documentation.
