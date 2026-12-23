# Multi-Layer Audit Report — Agent Gateway v0.2.1

**Audit Date**: 2026-12-23 (UTC+8)
**Target Version**: `0.2.1`
**Overall Verdict**: **PASS (4 / 4 Automated Gates Green + All 6 Independent Cross-Audit Round 1 Findings Resolved)**

---

## 1. Automated Verification Summary

| Layer | Command / Check | Result | Details |
| :--- | :--- | :---: | :--- |
| **Layer 1: Unit & Adversarial Red-Tests** | `pytest -v` | **PASS** | **61 passed, 0 failed** (covering all 12 hard gates, `TokenGuard`, `PreToolUse` hook, MCP proxy, `RatchetGate`, anti-gaming router, `OverrideVerifier` including real non-mock TCP/SSH/API probes, `MockPoolAdapter` safety guard, `PromptClassifier` EN+ZH short-command regressions, 1-call CLI/MCP, A2A ledger, dashboard, manifest) |
| **Layer 2: Bytecode & Syntax Compilation** | `python3 -m compileall -q src tests examples` | **PASS** | Exit code `0` across all source, test, and hook modules |
| **Layer 3: End-to-End CLI & Hook Smoke** | `self-test`, `demo`, 1-call `run "修这个bug"` (default refusal + `--allow-mock`), `pre_spawn_guard.py` | **PASS** | Default `run` refuses mock pool (`MOCK_POOL_DISABLED`); `run --allow-mock "修这个bug"` routes to `remote/model-flash` (`kind=code`) with stderr warning; bare `spawn` hook returns exit `2` + `BARE_SPAWN_BLOCKED` |
| **Layer 4: Full-Repo Desensitization & Secret Scan** | Regex scan across all tracked text/code/doc files | **PASS** | **0 matches** for internal hostnames, private IPs, emails, API tokens, or Windows drive paths |

---

## 2. Independent Cross-Audit (Round 1) Findings & v0.2.1 Resolutions

| # | Round 1 Finding | v0.2.1 Resolution | Verification |
| :-: | :--- | :--- | :--- |
| **1** | `PromptClassifier` misclassified Chinese short command `"修这个bug"` as `research/external-model` instead of `code` | Expanded Chinese & English short-command rules in `classifier.py` (covering `修这个bug`, `修复登录报错`, `修bug`, `改一下这个函数`, `帮我加个单测`, `写个脚本批量重命名`, plus `写文档`/`总结`/`调研`/`查一下`/`打开网页`/`截图`/`并发跑`/`批量处理`) | 17 new parametrized regression tests in `tests/test_classifier_one_call.py` |
| **2** | Built-in pool adapters (~60–150 LOC) should be framed honestly as Reference Implementations rather than production-grade full pools | Labeled all 6 built-in pool adapters as **Reference Implementations / Reference Adapters** and added a **Production Integration Checklist** across `README.md`, `README.zh-CN.md`, `docs/ARCHITECTURE.md`, `docs/PLUGIN_GUIDE.md`, and `docs/FINAL_RELEASE_SPEC.md` | Documentation review |
| **3** | `MockPoolAdapter.health()` always reports healthy; accidental production use silently breaks `OverrideVerifier` | Disabled `MockPoolAdapter` by default in non-demo/production modes (requires `allow_mock=True`, `--allow-mock`, or `DISPATCH_GATEWAY_ALLOW_MOCK=1`); emits `RuntimeWarning` + `stderr` notice whenever active; `demo` and `self-test` opt in explicitly | `test_mock_pool_disabled_by_default_and_warns_when_opted_in`, `test_cli_run_refuses_mock_by_default` |
| **4** | Benchmark table wording (`"Enforced >= 50% PASS"`) could be misread as an observed live field metric rather than a mechanism assertion | Clearly separated **Observed Field Measurements** (Stages 1–4) from **v0.2.x Mechanism-Enforced Floor** (verified offline; live post-deployment retest pending) across docs and regenerated `assets/benchmark-friction.png` | Docs + regenerated chart inspection |
| **5** | `OverrideVerifier` needed real non-mock adapter failure-receipt & live-probe failure tests | Updated `OverrideVerifier` to record a 15m cooldown receipt on `OK_LIVE_PROBE_FAILED` and skip re-probing on `OK_COOLDOWN_RECEIPT`; added real local TCP probe & built-in `RemoteSshPoolAdapter`/`ApiPoolAdapter` tests covering failure -> cached receipt -> recovery rejection | `test_override_verifier_real_non_mock_probe_failure_receipt_and_recovery`, `test_override_verifier_with_builtin_reference_adapters_no_mock` |
| **6** | `TokenGuard` physical interception requires a host runtime hook point; without one it is a library | Explicitly documented both deployment modes (with hook point = physical interception; without hook point = ledger-binding + post-hoc reconciliation library) in `README.md`, `README.zh-CN.md`, `docs/HARD_GATES.md`, and `docs/FINAL_RELEASE_SPEC.md` | Documentation review |

---

## 3. Adversarial Red-Test Coverage Summary

- **Bare spawn without token**: Blocked by `examples/hooks/pre_spawn_guard.py` (exit code `2`) and `examples/hooks/mcp_spawn_proxy.py` (JSON-RPC `-32010`), persisted to `bare-spawns.jsonl`, and immediately lowers `Ledger.true_non_subagent_share()`.
- **Forged / expired / replayed `dispatch_token`**: Rejected with `TOKEN_INVALID_SIGNATURE`, `TOKEN_EXPIRED`, `TOKEN_REPLAYED`, `TOKEN_LEDGER_MISMATCH`, and `TOKEN_POOL_MISMATCH`.
- **True non-subagent share < 50%**: `RatchetGate` hard-blocks new `subagent` dispatches with `RATCHET_GATE_BLOCKED` (accounting for both ledger rows and persisted `bare_spawns`).
- **`kind` / `needs` gaming**: Empty/invalid `kind` rejected with `INVALID_KIND`; dynamic subagent penalty above 40% and `needs`-gaming penalty shift tasks to healthy external pools.
- **Fake / templated / stale overrides**: Healthy external pool rejects fake outage excuse with `OVERRIDE_POOL_ACTUALLY_HEALTHY`; 3rd reuse of normalized template in 24h rejected with `OVERRIDE_TEMPLATE_REUSE_BLOCKED`; past-date excuse rejected with `OVERRIDE_STALE_REASON`.
- **Real non-mock outage & recovery**: Live TCP / SSH / API probe failure triggers `OK_LIVE_PROBE_FAILED` and records a 15m cooldown receipt; subsequent override within TTL succeeds via `OK_COOLDOWN_RECEIPT` without re-probing; after recovery and TTL expiry, override is rejected with `OVERRIDE_POOL_ACTUALLY_HEALTHY`.
