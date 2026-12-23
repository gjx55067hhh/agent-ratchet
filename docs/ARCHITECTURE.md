# Architecture Overview (v0.2.1)

Agent Gateway is structured as a zero-dependency Python package that reverses operational friction between host subagents and external resource pools while physically closing every bypass vector observed in production.

## End-to-End Request Lifecycle

```
Plain Prompt ("Fetch 20 product pages and extract pricing")
   │
   ▼
1. PromptClassifier (classifier.py) ──► Zero-LLM EN/ZH inference of kind, needs, pack, candidate pools
   │
   ▼
2. Router (router.py)
   ├── Kind reality check (INVALID_KIND hard-reject)
   ├── HARD_ONLY / HARD_IGNORE / Browser guard / Cooldowns / Little's Law WIP caps
   ├── Dynamic subagent score penalty (scales up when rolling subagent share >= 40%)
   └── Needs-gaming penalty (strips vague local_context tags on external-first tasks)
   │
   ▼
3. OverrideVerifier (override_verifier.py) [if override supplied for subagent]
   ├── Stale-date rejection (OVERRIDE_STALE_REASON)
   ├── 24h canonical template-fingerprint dedup (OVERRIDE_TEMPLATE_REUSE_BLOCKED)
   └── Mechanical outage proof: recent cooldown receipt (15m TTL) OR live pool.health() probe
       └── If alternative pool probes healthy -> OVERRIDE_POOL_ACTUALLY_HEALTHY
   │
   ▼
4. Hard Gates & RatchetGate (gates.py)
   ├── 50% RatchetGate (RATCHET_GATE_BLOCKED when true non-subagent share < 50%)
   ├── Manual subagent, independent audit, 5-consecutive-subagent, WIP cap gates
   └── Auto taskbook assembly + preflight + domain pack_gate (10 kinds)
   │
   ▼
5. A2A Ledger & TokenGuard (ledger.py + token_guard.py)
   ├── open (SUBMITTED) -> bind (WORKING) -> report -> close (COMPLETED + evidence)
   ├── If pool == "subagent": issue single-use HMAC-SHA256 dispatch_token (TTL 300s)
   └── PreToolUse hook / MCP proxy verifies & consumes token; bare spawns exit 2 -> bare-spawns.jsonl
   │
   ▼
6. PoolAdapter Execution + Manifest & Telemetry (pools/, manifest.py, dashboard.py)
   └── Collects verifiable evidence, records cooldown on failure, updates live manifest & HTML dashboard
```

## Module Map

| Module | Responsibility |
| :--- | :--- |
| `models.py` | Immutable `Deployment`, `TaskSpec`, `RouteDecision`, `GateResult`, `PoolHealth`, `DispatchHandle`, `DispatchResult`. |
| `config.py` | Externalized JSON loader (`deployments.json`, `wip.json`, `packs.json`) with safe built-in defaults. |
| `classifier.py` | Zero-LLM deterministic EN+ZH `PromptClassifier` with `explain()` trace for 1-call zero-flag UX. |
| `router.py` | Equal-weight multi-pool router with `INVALID_KIND`, dynamic subagent penalty, needs-gaming defense, cooldowns, and WIP avoidance. |
| `gates.py` | 8 hard gates including 50% `RatchetGate`, taskbook preflight, `pack_gate`, and automatic taskbook scaffolding. |
| `override_verifier.py` | Mechanical outage verifier (cooldown receipt + live `pool.health()` probe), 24h template dedup, and stale-date blocker. |
| `token_guard.py` | HMAC-SHA256 signed, ledger-bound, single-use `dispatch_token` issuer/verifier for physical spawn interception. |
| `ledger.py` | Append-friendly JSONL A2A Task ledger + `bare-spawns.jsonl` + `override-events.jsonl` + true denominator accounting. |
| `manifest.py` | Ledger-driven live manifest generator & validator (eliminates stale manual manifests). |
| `dashboard.py` | Standalone zero-CDN dark-mode HTML telemetry report (true share, ratchet state, overrides, bare spawns, WIP). |
| `adapters/mcp_server.py` | Zero-dependency JSON-RPC 2.0 MCP stdio server exposing 8 tools including 1-call `dispatch_run`. |
| `adapters/a2a.py` | A2A v0.3 Agent Card exporter (`/.well-known/agent-card.json`). |
| `examples/hooks/` | Drop-in `pre_spawn_guard.py` (`PreToolUse` hook) and `mcp_spawn_proxy.py` enforcing `TokenGuard` when the host runtime supports hook points. |
| `pools/*.py` | **Reference Implementations / Reference Adapters** (~60–150 LOC each) for `remote_ssh`, `api_pool`, `worktree`, `browser_cdp`, `peer_mesh`, and `subagent`, plus opt-in `mock.py`. |

## Reference Adapter Scope & Production Integration Checklist

The 6 built-in pool adapters in `src/dispatch_gateway/pools/` (`remote_ssh.py`, `api_pool.py`, `worktree.py`, `browser_cdp.py`, `peer_mesh.py`, `subagent.py`) are **Reference Implementations**, not production-grade full pool implementations out of the box. Production deployments should implement hardened subclasses covering:
1. **SSH (`remote_ssh.py`)**: stage path mapping, file permissions, host-key pinning, and remote resource guards.
2. **External API (`api_pool.py`)**: credential rotation/expiry handling, quota-aware backoff, and provider-specific error mapping.
3. **Peer Mesh (`peer_mesh.py`)**: polling/backoff loops, delivery acknowledgements, and idempotent retries.
4. **Browser CDP (`browser_cdp.py`)**: session lifecycle management, auth-cookie health checks, and tab cleanup.
5. **Mock Safety (`mock.py`)**: `MockPoolAdapter` is disabled by default outside `demo`/`self-test` and emits a startup warning when explicitly opted in via `--allow-mock` or `DISPATCH_GATEWAY_ALLOW_MOCK=1`.
