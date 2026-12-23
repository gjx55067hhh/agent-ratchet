# Agent Communication Protocol Knowledge Base

This document aligns Agent Gateway's five-pool architecture with current open agent interoperability standards (reviewed December 2026).

## Six Practical Connection Mechanisms

1. **Asynchronous Inbox / Queue**: Mailbox-style delivery; high reliability, minute-level latency; suited for loosely coupled peer collaboration.
2. **Host Subagent Spawn**: Synchronous host-native delegation; lowest friction, high context fidelity; one of the five pools.
3. **Direct External Model REST API**: Multi-provider HTTP/JSON calls; second-level latency, quota-metered; ideal for cross-vendor independent audits.
4. **Peer Mesh / Event Bus**: Low-latency pub/sub or webhook invocation across networked peer agents.
5. **Cron + Event Hooks**: Scheduled or event-triggered wakeups (e.g., silence watchdogs on open ledger entries).
6. **Cross-Session Worker Bus**: SSH / worktree / bridge orchestration for long-running remote repository workers.

## Open Protocol Landscape (Primary Sources)

| Protocol | Steward | Scope | Transport & Primitives | Alignment in Agent Gateway |
| :--- | :--- | :--- | :--- | :--- |
| **A2A** (Agent2Agent, v1.0) | Linux Foundation (orig. Google) | Agent-to-agent opaque peer delegation | `/.well-known/agent-card.json`, `Task` / `Message` / `Part` / `Artifact`, JSON-RPC / gRPC / HTTP+JSON | **Adopted**: `ledger.py` maps directly to A2A Task states (`SUBMITTED` -> `WORKING` -> `COMPLETED` + `Artifact`); `adapters/a2a.py` exports Agent Card |
| **MCP** (Model Context Protocol) | AAIF (orig. Anthropic) | Host-to-tool / resource / prompt connectivity | JSON-RPC 2.0 over stdio or Streamable HTTP | **Adopted**: `adapters/mcp_server.py` exposes 5 gateway operations as stateless MCP tools; complementary to A2A |
| **ACP** (Agent Communication Protocol) | IBM BeeAI (archived) | Async-first REST agent protocol | Merged into A2A in Aug 2025 | **Not needed separately**: covered by A2A alignment |
| **ADP** (Agent Discovery / Description drafts) | IETF drafts | DNS TXT/SRV + well-known discovery | Draft stage | **Watch only**: not yet standardized |

## Weekly Utilization Acceptance Standard

A healthy multi-pool agent deployment is audited weekly on five mechanical checks:
1. **Pool distribution**: Non-subagent share `>= 50%` and no single pool `> 80%`.
2. **Bare-spawn rate**: `diff_bare_spawns` empty (zero unbound active workers).
3. **Manifest freshness**: Auto-generated manifest passes `validate_manifest()` with zero errors.
4. **Pack compliance**: `pack_gate` pass rate 100% on dispatched taskbooks.
5. **Closure hygiene**: All closed entries carry verifiable evidence (`>= 8` chars, artifact path or exit 0 output).
