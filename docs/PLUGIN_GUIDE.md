# PoolAdapter Plugin Guide

Agent Gateway separates its zero-dependency core (`router`, `gates`, `ledger`, `manifest`) from execution transports via the `PoolAdapter` interface in `src/dispatch_gateway/pools/base.py`.

## The `PoolAdapter` Contract

Every pool plugin implements five methods:

```python
class PoolAdapter(ABC):
    pool_name: str

    def capabilities(self) -> dict[str, Any]: ...
    def health(self) -> PoolHealth: ...
    def dispatch(
        self,
        *,
        dispatch_id: str,
        title: str,
        taskbook_text: str,
        model: str,
        provider: str,
        stage_ref: str = "",
        meta: dict[str, Any] | None = None,
    ) -> DispatchHandle: ...
    def collect(self, handle: DispatchHandle, *, wait_s: int = 0) -> DispatchResult: ...
    def cancel(self, handle: DispatchHandle) -> bool: ...
```

## Reference Adapters Included (Not Production-Grade Out of the Box)

> **Important Scope Notice**: The 6 built-in pool adapters (`remote_ssh.py`, `api_pool.py`, `worktree.py`, `browser_cdp.py`, `peer_mesh.py`, `subagent.py`, ~60–150 LOC each) are **Reference Implementations / Reference Adapters** illustrating the `PoolAdapter` contract. They are **not** production-grade full pool implementations out of the box.

> **Mock Safety Guard**: `MockPoolAdapter` (`pools/mock.py`) always reports `healthy=True`. To prevent it from silently breaking `OverrideVerifier`, it is **disabled by default** in non-demo/production modes and requires explicit opt-in via `allow_mock=True`, `--allow-mock`, or `DISPATCH_GATEWAY_ALLOW_MOCK=1` (which emits a `RuntimeWarning` + `stderr` warning).

| Module | Pool | Environment Configuration | Operational Notes |
| :--- | :--- | :--- | :--- |
| `pools/mock.py` | any | None (zero keys) | Deterministic offline testing, demo simulation, fault injection |
| `pools/subagent.py` | `subagent` | None | Prepends mandatory `dispatch_id=...` first-line envelope |
| `pools/api_pool.py` | `api` | Custom env var per `ApiEndpoint` | Stdlib `urllib`; 1 retry on transient error, immediate failover on HTTP 429/402 |
| `pools/remote_ssh.py` | `remote` | `DG_REMOTE_SSH_TARGET` | Batch SSH health check + UTF-8 stage artifact collection |
| `pools/worktree.py` | `worktree` | `DG_WORKTREE_REPO` | Isolated branch `dg/<dispatch_id>` per task |
| `pools/browser_cdp.py` | `browser` | `DG_BROWSER_CDP_URL` | Authenticated browser sessions only; blocked from generic fallback |
| `pools/peer_mesh.py` | `peer` | `DG_PEER_BUS_URL` | Peer-agent delegation over A2A / NATS / webhook |

## Production Integration Checklist

When hardening reference adapters for real production deployments, wire in:
- **SSH (`remote_ssh.py`)**: controller-to-worker stage path mapping, file/directory permissions (`0600`/`0700`), SSH host key verification, and remote memory/disk pre-checks.
- **External API (`api_pool.py`)**: credential rotation & token expiry handling, provider-specific quota/429 backoff, and structured timeout/retry budgets.
- **Peer Mesh (`peer_mesh.py`)**: polling with exponential backoff, delivery acknowledgements, correlation/idempotency keys, and dead-letter handling.
- **Browser CDP (`browser_cdp.py`)**: browser process & session lifecycle management, authenticated cookie/session health probes, tab cleanup, and screenshot/DOM artifact capture.

## Writing a Custom Pool Plugin

See `examples/custom_pool_plugin.py` for a complete ~45-line example (`ContainerJobPoolAdapter`).
To enable a new pool in routing:
1. Implement your `PoolAdapter` subclass and register it with `PoolRegistry`.
2. Add one or more deployments to your `deployments.json` (modeled on `config/deployments.example.json`).
3. Optionally add a WIP cap bucket in `wip.json`.
