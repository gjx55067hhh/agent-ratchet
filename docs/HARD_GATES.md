# Hard Gates & Security Invariants (v0.2.1)

Every hard gate in Agent Gateway exists because soft written rules failed in real production runs.

| # | Gate / Mechanism | Module | Trigger Condition | Rejection Code / Behavior |
| :-: | :--- | :--- | :--- | :--- |
| 1 | **`TokenGuard` Spawn Gate** | `token_guard.py`, `examples/hooks/` | Raw `spawn`/`subagent` tool call lacks a valid, unexpired, single-use HMAC-SHA256 `dispatch_token` bound to a `subagent` ledger entry | `BARE_SPAWN_BLOCKED` / `TOKEN_INVALID_SIGNATURE` / `TOKEN_EXPIRED` / `TOKEN_REPLAYED` / `TOKEN_POOL_MISMATCH` (exit 2 + logged in `bare-spawns.jsonl`) |
| 2 | **50% `RatchetGate`** | `gates.py` | `pool == "subagent"` when rolling `true_non_subagent_share` (including `bare_spawns`) < 50% (with >= 4 samples) and no mechanically verified override | `RATCHET_GATE_BLOCKED` |
| 3 | **Mechanical `OverrideVerifier`** | `override_verifier.py` | Override claims external pool outage, but live `pool.health()` probes healthy and no active cooldown receipt exists within 15m TTL | `OVERRIDE_POOL_ACTUALLY_HEALTHY` |
| 4 | **Template-Dedup Gate** | `override_verifier.py` | Canonicalized override reason fingerprint reused > 2 times within 24 hours | `OVERRIDE_TEMPLATE_REUSE_BLOCKED` |
| 5 | **Stale-Reason Gate** | `override_verifier.py`, `gates.py` | Override references a past date, `yesterday`/`last week`, or `unverified` after closed external runs exist | `OVERRIDE_STALE_REASON` / `stale_override_gate` |
| 6 | **Kind Reality Gate** | `router.py`, `gates.py` | Empty or unknown `kind` not in `VALID_KINDS` | `INVALID_KIND` / `kind_gate` |
| 7 | **Anti-Gaming Router Weights** | `router.py` | Rolling subagent share >= 40% OR vague `local_context`/`context-heavy` attached to external-first/bulk tasks | Dynamic subagent score penalty + needs-gaming penalty; healthy external pool wins |
| 8 | **Manual Subagent Blocker** | `gates.py` | Opening `subagent` outside gateway with `override_reason < 12` chars | `manual_subagent_gate` |
| 9 | **Independent Audit Block** | `router.py`, `gates.py` | `kind == "audit"` or `"independent" in needs` routed to host `subagent` | `HARD_IGNORE` + `independent_audit_gate` |
| 10 | **Five-Consecutive-Subagent Gate** | `gates.py` | Last 5 ledger entries were all `subagent` without verified override | `consecutive_subagent_gate` |
| 11 | **Little's Law WIP Cap Gate** | `router.py`, `gates.py` | In-flight `open` count for capacity bucket >= configured limit | `wip_cap_gate` (router automatically skips full bucket) |
| 12 | **Taskbook Preflight + `pack_gate`** | `gates.py` | Missing 4-element sections, placeholders (`TBD`/`TODO`), missing verifiable done criteria, missing `PACK:<kind>`, or frontend UI disguised as `code` | `check_taskbook_preflight` / `pack_gate` |

---

## `TokenGuard` Deployment Prerequisite

`TokenGuard`'s enforcement level depends directly on whether the host agent runtime exposes an interception hook point before `spawn` executes:

- **With a host runtime hook point** (`PreToolUse` hook `examples/hooks/pre_spawn_guard.py` or MCP proxy `examples/hooks/mcp_spawn_proxy.py`): enforces **physical bare-spawn interception**, blocking unapproved `spawn` calls before execution (exit code `2` / JSON-RPC `-32010`) and logging them to `bare-spawns.jsonl`.
- **Without a host runtime hook point**: operates strictly as a **ledger-binding + post-hoc reconciliation library**. It cannot physically prevent a bare `spawn`, but binds approved tokens to ledger entries and penalizes detected bare spawns in `Ledger.true_non_subagent_share()` so `RatchetGate` engages immediately.
