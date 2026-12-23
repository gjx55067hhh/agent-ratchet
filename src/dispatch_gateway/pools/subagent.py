"""Host subagent pool adapter (generates gate-verified spawn envelope with dispatch_id header)."""

from __future__ import annotations

import uuid
from typing import Any

from dispatch_gateway.models import DispatchHandle, DispatchResult, PoolHealth
from dispatch_gateway.pools.base import PoolAdapter


class SubagentPoolAdapter(PoolAdapter):
    """Wraps host-native subagent spawning with mandatory dispatch_id first-line envelope."""

    pool_name = "subagent"

    def capabilities(self) -> dict[str, Any]:
        return {
            "pool": self.pool_name,
            "kinds": ["research", "teaching", "synthesis", "design"],
            "caps": ["context-heavy", "synthesis", "parallel", "research", "teaching"],
            "cost": 2,
            "latency_s": 60,
        }

    def health(self) -> PoolHealth:
        return PoolHealth(pool=self.pool_name, healthy=True, detail="host-native spawn ready")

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
        envelope = f"dispatch_id={dispatch_id} | pool=subagent | model={model}\n\n{taskbook_text}"
        return DispatchHandle(
            dispatch_id=dispatch_id,
            pool=self.pool_name,
            provider=provider,
            model=model,
            worker_id=f"subagent-{uuid.uuid4().hex[:8]}",
            stage_ref=stage_ref,
            meta={"spawn_envelope": envelope, "title": title, **(meta or {})},
        )

    def collect(self, handle: DispatchHandle, *, wait_s: int = 0) -> DispatchResult:
        return DispatchResult(
            ok=True,
            dispatch_id=handle.dispatch_id,
            pool=self.pool_name,
            provider=handle.provider,
            model=handle.model,
            output_text=handle.meta.get("spawn_envelope", ""),
            evidence=f"subagent://{handle.worker_id} envelope prepared (close via ledger close)",
        )

    def cancel(self, handle: DispatchHandle) -> bool:
        return False
