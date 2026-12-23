"""Example custom PoolAdapter plugin (e.g., Kubernetes / Modal / Docker job pool)."""

from __future__ import annotations

import uuid
from typing import Any

from dispatch_gateway.models import DispatchHandle, DispatchResult, PoolHealth
from dispatch_gateway.pools.base import PoolAdapter, PoolRegistry


class ContainerJobPoolAdapter(PoolAdapter):
    """Minimal example showing how to add a new execution pool in ~45 lines."""

    pool_name = "container-job"

    def capabilities(self) -> dict[str, Any]:
        return {
            "pool": self.pool_name,
            "kinds": ["data", "code", "ops"],
            "caps": ["cheap-bulk", "long-running", "isolated"],
            "cost": 0,
            "latency_s": 45,
        }

    def health(self) -> PoolHealth:
        return PoolHealth(pool=self.pool_name, healthy=True, detail="container-runtime ready")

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
    ) -> DispatchHandle:
        return DispatchHandle(
            dispatch_id=dispatch_id,
            pool=self.pool_name,
            provider=provider,
            model=model,
            worker_id=f"job-{uuid.uuid4().hex[:8]}",
            stage_ref=stage_ref,
            meta={"title": title, **(meta or {})},
        )

    def collect(self, handle: DispatchHandle, *, wait_s: int = 0) -> DispatchResult:
        return DispatchResult(
            ok=True,
            dispatch_id=handle.dispatch_id,
            pool=self.pool_name,
            provider=handle.provider,
            model=handle.model,
            output_text="Container job completed cleanly.",
            evidence=f"container://{handle.worker_id} exit 0",
        )

    def cancel(self, handle: DispatchHandle) -> bool:
        return True


if __name__ == "__main__":
    reg = PoolRegistry()
    reg.register(ContainerJobPoolAdapter())
    print("Registered pools:", reg.list_pools())
