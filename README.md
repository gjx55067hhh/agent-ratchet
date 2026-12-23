<p align="center">
  <img src="assets/banner.png" alt="Agent Ratchet Banner" width="100%" />
</p>

<h1 align="center">Agent Ratchet</h1>

<p align="center">
  <strong>Friction-reversing multi-pool dispatch gateway for AI agents — <code>TokenGuard</code> spawn gating, 50% <code>RatchetGate</code>, mechanical <code>OverrideVerifier</code>, Little's Law WIP caps, A2A ledger, and 1-call zero-flag UX.</strong>
</p>

<p align="center">
  <a href="README.zh-CN.md">简体中文</a> ·
  <a href="benchmarks/PILOT_REPORT.md">4-Stage Field Report</a> ·
  <a href="docs/ARCHITECTURE.md">Architecture</a> ·
  <a href="docs/HARD_GATES.md">Hard Gates</a> ·
  <a href="docs/PLUGIN_GUIDE.md">Plugin Guide</a>
</p>

---

## Why Agent Ratchet?

When an AI agent can call a raw `spawn` tool in **1 step**, while calling an external API, remote SSH worker, git worktree, browser, or peer agent takes **5–9 steps**, **friction beats written rules every time**.

### Observed Field Measurements vs. v0.2.x Mechanism-Enforced Floor

**Observed Field Measurements (Dec 2026):**
1. **Stage 1 (Pre-gateway baseline)**: **110/112 = 98.2%** of dispatches went to `subagent` (**1.8%** non-subagent), even with explicit written policies.
2. **Stage 2 (Controlled pilot)**: Auto-routing jumped non-subagent utilization to **7/10 = 70.0%**.
3. **Stage 3 (50% Retest W1)**: Direct ledger opens + an 8× reused *"channel unverified"* excuse dropped non-subagent share to **4/15 = 26.7%**.
4. **Stage 4 (50% Retest W2)**: **44 bare spawns** bypassed the gateway alongside 53 ledger dispatches (97 true total), collapsing true non-subagent share from **30.2%** (ledger-only) to **16.5% (real)** — while 19/53 ledger calls still forced `subagent` via `kind`/`needs` gaming and templated outage excuses.

**v0.2.x Mechanism-Enforced Floor (Offline / Adversarial Verification — Live Post-Deployment Retest Pending):**
- **v0.2.1** enforces a **>= 50% non-subagent floor** mechanically via `TokenGuard`, `RatchetGate`, `OverrideVerifier`, and 1-call `PromptClassifier`. This floor is verified by the adversarial test suite (61/61 tests) and offline simulation; it is a **mechanism assertion, not yet a live post-deployment field measurement**.

<p align="center">
  <img src="assets/benchmark-friction.png" alt="Observed Field Progression vs v0.2.x Mechanism-Enforced Floor" width="100%" />
</p>

---

## The 4 Structural Fixes in v0.2.x

| Field Failure Mode | v0.2.x Structural Solution | Key Modules |
| :--- | :--- | :--- |
| **44 bare spawns** bypassed raw `spawn` | **`TokenGuard` Spawn Gating**: HMAC-SHA256 signed, ledger-bound, single-use `dispatch_token` (`dg_tok_<payload>.<sig>`) issued ONLY for approved `subagent` routes; drop-in `PreToolUse` hook (exit `2`) & MCP proxy block bare spawns and record them in `bare-spawns.jsonl` *(see Deployment Prerequisite below)* | `token_guard.py`, `ledger.py`, `examples/hooks/pre_spawn_guard.py`, `examples/hooks/mcp_spawn_proxy.py` |
| **19/53 forced `subagent`** via `kind`/`needs` gaming | **50% `RatchetGate` + Anti-Gaming Router**: hard-blocks new `subagent` dispatches (`RATCHET_GATE_BLOCKED`) whenever `true_non_subagent_share` < 50%; dynamic subagent score penalty above 40%; `INVALID_KIND` & `needs`-gaming penalties | `gates.py`, `router.py` |
| **Templated / fake outage overrides** reused all day | **Mechanical `OverrideVerifier`**: verifies outage claims against a recent cooldown receipt (15m TTL) or live `pool.health()` probe (`OVERRIDE_POOL_ACTUALLY_HEALTHY` if healthy); 24h canonical template dedup (`OVERRIDE_TEMPLATE_REUSE_BLOCKED`) & stale-date block | `override_verifier.py`, `dashboard.py` |
| **5–9 step external pool friction** vs. 1-call `spawn` | **Zero-Flag 1-Call UX**: zero-LLM deterministic EN+ZH `PromptClassifier` (including Chinese short commands like `修这个bug` / `修复登录报错`) powers `agent-ratchet run "<prompt>"` and 1-call MCP `dispatch_run(prompt="...")` | `classifier.py`, `cli.py`, `adapters/mcp_server.py` |

### `TokenGuard` Deployment Prerequisite

- **With a host runtime hook point** (`PreToolUse` hook `examples/hooks/pre_spawn_guard.py` or MCP proxy `examples/hooks/mcp_spawn_proxy.py`): provides **physical bare-spawn interception** (blocks unapproved spawns before execution with exit code `2` / JSON-RPC `-32010`).
- **Without a host runtime hook point**: operates strictly as a **ledger-binding + post-hoc reconciliation library** (cannot physically prevent a bare spawn; detects and penalizes it in the rolling `true_non_subagent_share` denominator instead).

---

## 10-Second Zero-Key Quickstart

```bash
# 1. Install (Python >= 3.10, zero runtime dependencies)
pip install agent-ratchet

# 2. Run the 10-task zero-key simulation + generate standalone HTML dashboard
agent-ratchet demo --out examples/demo_report.html

# 3. Run the 1-call zero-flag CLI in demo/mock mode (explicit --allow-mock opt-in required)
agent-ratchet run --allow-mock "Fetch 20 product pages and extract pricing" --json
agent-ratchet run --allow-mock "修这个bug" --json

# 4. Run the built-in end-to-end self-test
agent-ratchet self-test
```

> **Production Safety Guard (`MockPoolAdapter`)**: `MockPoolAdapter.health()` always reports healthy. In v0.2.1, `MockPoolAdapter` is **disabled by default** in non-demo / production runtime modes so it cannot silently break `OverrideVerifier`. Opt in explicitly only for offline demos or tests via `allow_mock=True`, `--allow-mock`, or `DISPATCH_GATEWAY_ALLOW_MOCK=1` (which emits a `RuntimeWarning` and `stderr` notice).

### Physical Spawn Interception Hook (`PreToolUse`)

```bash
# Bare spawn without dispatch_token -> exits with code 2 & records in bare-spawns.jsonl
echo '{"tool_name": "spawn", "tool_input": {"prompt": "bypass gateway"}}' | \
  DISPATCH_GATEWAY_STATE_DIR=.dg-state python3 examples/hooks/pre_spawn_guard.py
```

### 1-Call MCP Server (8 Tools)

```bash
agent-ratchet mcp-serve --state-dir .dg-state
```

Exposed MCP tools: `dispatch_run`, `dispatch_verify_token`, `dispatch_status`, `gateway_route`, `gateway_run`, `gateway_manifest`, `gateway_audit`, `gateway_wip`.

---

## Built-In Pool Adapters (Reference Implementations)

The 6 built-in pool adapters under `src/dispatch_gateway/pools/` (`remote_ssh.py`, `api_pool.py`, `worktree.py`, `browser_cdp.py`, `peer_mesh.py`, `subagent.py`, ~60–150 LOC each) are **Reference Implementations / Reference Adapters** demonstrating the `PoolAdapter` contract — **not** production-grade full pool implementations out of the box.

### Production Integration Checklist

Before deploying real pools in production, wire in the following environment-specific logic in your `PoolAdapter` subclasses (see [`docs/PLUGIN_GUIDE.md`](docs/PLUGIN_GUIDE.md)):
- **Remote SSH (`remote_ssh.py`)**: stage path mapping between controller and remote worker, file/directory permissions, host key verification, and remote memory/CPU guardrails.
- **External API (`api_pool.py`)**: credential rotation & expiry handling, provider-specific rate-limit/quota backoff, and structured error classification.
- **Peer Mesh (`peer_mesh.py`)**: polling/backoff strategy, delivery acknowledgements, idempotency keys, and dead-letter recovery.
- **Browser CDP (`browser_cdp.py`)**: browser session lifecycle management, auth-cookie health validation, tab cleanup, and timeout recovery.

---

## Live Telemetry Dashboard

<p align="center">
  <img src="assets/dashboard-preview.png" alt="Agent Ratchet Telemetry Dashboard" width="100%" />
</p>

See `examples/demo_report.html` for an interactive standalone static report (zero external CDN or JS dependencies), surfacing true non-subagent share, 50% `RatchetGate` state, `OverrideVerifier` audit counts, bare-spawn blocks, Little's Law WIP watermarks, and A2A Task state transitions.

---

## Documentation

- [`benchmarks/PILOT_REPORT.md`](benchmarks/PILOT_REPORT.md) — 4-stage observed field report vs. v0.2.x mechanism assertions
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — End-to-end v0.2.1 architecture, module map & reference adapter boundary
- [`docs/HARD_GATES.md`](docs/HARD_GATES.md) — Complete 12-gate security & governance reference (including `TokenGuard` hook prerequisite)
- [`docs/PLUGIN_GUIDE.md`](docs/PLUGIN_GUIDE.md) — `PoolAdapter` contract, reference adapters & production integration checklist
- [`docs/AUDIT_REPORT.md`](docs/AUDIT_REPORT.md) — Multi-layer automated audit & Independent Cross-Audit (Round 1) resolutions
- [`docs/FINAL_RELEASE_SPEC.md`](docs/FINAL_RELEASE_SPEC.md) — v0.2.1 release specification & verification gates
