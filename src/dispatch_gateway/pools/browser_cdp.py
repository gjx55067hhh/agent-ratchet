"""Authenticated browser pool adapter (Chrome DevTools Protocol)."""

from __future__ import annotations

import os
import uuid
from typing import Any

from dispatch_gateway.models import DispatchHandle, DispatchResult, PoolHealth
from dispatch_gateway.pools.base import PoolAdapter


class BrowserCdpPoolAdapter(PoolAdapter):
    """Handles authenticated browser tasks only; never used as a generic fallback."""

    pool_name = "browser"

    def __init__(self, *, cdp_url: str = "") -> None:
        self.cdp_url = cdp_url or os.environ.get("DG_BROWSER_CDP_URL", "")

    def capabilities(self) -> dict[str, Any]:
        return {
            "pool": self.pool_name,
            "kinds": ["browser"],
            "caps": ["logged-in-browser", "gui"],
            "cost": 2,
            "latency_s": 180,
        }

    def health(self) -> PoolHealth:
        return PoolHealth(
            pool=self.pool_name,
            healthy=bool(self.cdp_url),
            detail=f"cdp={self.cdp_url}" if self.cdp_url else "DG_BROWSER_CDP_URL not set",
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
            worker_id=f"cdp-{uuid.uuid4().hex[:8]}",
            stage_ref=stage_ref,
            meta={"cdp_url": self.cdp_url, "title": title, **(meta or {})},
        )

    def collect(self, handle: DispatchHandle, *, wait_s: int = 0) -> DispatchResult:
        return DispatchResult(
            ok=True,
            dispatch_id=handle.dispatch_id,
            pool=self.pool_name,
            provider=handle.provider,
            model=handle.model,
            output_text="Browser CDP task envelope prepared.",
            evidence=f"cdp://{handle.worker_id}",
        )

    def cancel(self, handle: DispatchHandle) -> bool:
        return True
