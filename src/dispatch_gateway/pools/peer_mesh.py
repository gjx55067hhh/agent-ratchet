"""Peer-agent mesh pool adapter (A2A / NATS / webhook peer delegation)."""

from __future__ import annotations

import os
import uuid
from typing import Any

from dispatch_gateway.models import DispatchHandle, DispatchResult, PoolHealth
from dispatch_gateway.pools.base import PoolAdapter


class PeerMeshPoolAdapter(PoolAdapter):
    """Delegates audits or collaborative tasks to peer agents over an external message bus."""

    pool_name = "peer"

    def __init__(self, *, bus_url: str = "") -> None:
        self.bus_url = bus_url or os.environ.get("DG_PEER_BUS_URL", "")

    def capabilities(self) -> dict[str, Any]:
        return {
            "pool": self.pool_name,
            "kinds": ["audit", "research", "teaching", "data"],
            "caps": ["independent", "audit", "cheap-bulk", "parallel", "synthesis"],
            "cost": 0,
            "latency_s": 180,
        }

    def health(self) -> PoolHealth:
        return PoolHealth(
            pool=self.pool_name,
            healthy=bool(self.bus_url),
            detail=f"bus={self.bus_url}" if self.bus_url else "DG_PEER_BUS_URL not set",
        )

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
            worker_id=f"peer-{model}-{uuid.uuid4().hex[:6]}",
            stage_ref=stage_ref,
            meta={"bus_url": self.bus_url, "peer": model, "title": title, **(meta or {})},
        )

    def collect(self, handle: DispatchHandle, *, wait_s: int = 0) -> DispatchResult:
        return DispatchResult(
            ok=True,
            dispatch_id=handle.dispatch_id,
            pool=self.pool_name,
            provider=handle.provider,
            model=handle.model,
            output_text=f"Peer mesh request queued for {handle.model}",
            evidence=f"peer://{handle.model}/{handle.dispatch_id}",
        )

    def cancel(self, handle: DispatchHandle) -> bool:
        return True
