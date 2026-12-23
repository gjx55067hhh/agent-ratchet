"""Abstract PoolAdapter plugin contract and registry."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from dispatch_gateway.models import DispatchHandle, DispatchResult, PoolHealth


class PoolAdapter(ABC):
    """Unified plugin interface implemented by every execution pool."""

    pool_name: str = "generic"

    @abstractmethod
    def capabilities(self) -> dict[str, Any]:
        """Return supported kinds, capability tags, cost tier, and latency estimate."""

    @abstractmethod
    def health(self) -> PoolHealth:
        """Probe pool liveness and headroom (e.g., memory, rate-limit state)."""

    @abstractmethod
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
        """Submit a gate-verified taskbook to the pool and return a tracking handle."""

    @abstractmethod
    def collect(self, handle: DispatchHandle, *, wait_s: int = 0) -> DispatchResult:
        """Collect terminal output and verification evidence for a handle."""

    @abstractmethod
    def cancel(self, handle: DispatchHandle) -> bool:
        """Attempt to cancel an in-flight worker; return True if cancellation succeeded."""


class PoolRegistry:
    """In-memory registry mapping pool names to PoolAdapter instances."""

    def __init__(self) -> None:
        self._adapters: dict[str, PoolAdapter] = {}

    def register(self, adapter: PoolAdapter) -> None:
        self._adapters[adapter.pool_name] = adapter

    def get(self, pool_name: str) -> PoolAdapter | None:
        return self._adapters.get(pool_name)

    def list_pools(self) -> list[str]:
        return sorted(self._adapters.keys())
