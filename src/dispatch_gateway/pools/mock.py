"""Zero-key deterministic MockPoolAdapter for offline tests and instant demos.

Production Safety Guard:
MockPoolAdapter.health() always reports healthy. If accidentally left enabled in a
real deployment, OverrideVerifier will reject legitimate outage overrides because
the mock pool probes healthy. Therefore MockPoolAdapter is disabled by default in
non-demo/production modes unless explicitly opted in via `allow_mock=True`,
`--allow-mock`, or `DISPATCH_GATEWAY_ALLOW_MOCK=1`.
"""

from __future__ import annotations

import os
import sys
import uuid
import warnings
from typing import Any

from dispatch_gateway.models import DispatchHandle, DispatchResult, PoolHealth
from dispatch_gateway.pools.base import PoolAdapter

MOCK_ENV_VAR = "DISPATCH_GATEWAY_ALLOW_MOCK"

MOCK_POOL_WARNING = (
    "MockPoolAdapter is active: mock pools always report healthy and MUST NOT be used "
    "in production, or OverrideVerifier will reject legitimate outage overrides."
)


class MockPoolDisabledError(RuntimeError):
    """Raised when MockPoolAdapter is requested without explicit opt-in."""


def is_mock_allowed(allow_mock: bool | None = None) -> bool:
    """Return True if mock pool usage is explicitly enabled via argument or environment."""
    if allow_mock is True:
        return True
    if allow_mock is False:
        return False
    return os.environ.get(MOCK_ENV_VAR, "").strip().lower() in ("1", "true", "yes", "on")


class MockPoolAdapter(PoolAdapter):
    """Simulates any pool with optional fault injection for fallback/cooldown demos."""

    def __init__(
        self,
        pool_name: str,
        *,
        fail_providers: set[str] | None = None,
        simulated_duration_s: float = 1.2,
        allow_mock: bool | None = None,
        emit_warning: bool = True,
    ) -> None:
        if not is_mock_allowed(allow_mock):
            raise MockPoolDisabledError(
                f"MockPoolAdapter for pool '{pool_name}' is disabled by default in production mode. "
                f"Mock pools always report healthy and break OverrideVerifier outage detection. "
                f"Pass allow_mock=True, --allow-mock, or set {MOCK_ENV_VAR}=1 for demos/tests."
            )
        self.pool_name = pool_name
        self.fail_providers = set(fail_providers or ())
        self.simulated_duration_s = simulated_duration_s
        self._cancelled: set[str] = set()
        if emit_warning:
            warnings.warn(MOCK_POOL_WARNING, RuntimeWarning, stacklevel=2)
            print(f"WARNING [{pool_name}]: {MOCK_POOL_WARNING}", file=sys.stderr)

    def capabilities(self) -> dict[str, Any]:
        return {
            "pool": self.pool_name,
            "mode": "mock",
            "retriable_failures": sorted(self.fail_providers),
        }

    def health(self) -> PoolHealth:
        return PoolHealth(pool=self.pool_name, healthy=True, detail="mock-ready")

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
            worker_id=f"mock-{self.pool_name}-{uuid.uuid4().hex[:6]}",
            stage_ref=stage_ref,
            meta={"title": title, **(meta or {})},
        )

    def collect(self, handle: DispatchHandle, *, wait_s: int = 0) -> DispatchResult:
        if handle.worker_id in self._cancelled:
            return DispatchResult(
                ok=False,
                dispatch_id=handle.dispatch_id,
                pool=self.pool_name,
                provider=handle.provider,
                model=handle.model,
                error="cancelled",
            )
        if handle.provider in self.fail_providers:
            return DispatchResult(
                ok=False,
                dispatch_id=handle.dispatch_id,
                pool=self.pool_name,
                provider=handle.provider,
                model=handle.model,
                duration_s=self.simulated_duration_s,
                error=f"Simulated provider failure (HTTP 429/disconnect) on {handle.provider}",
                retriable=True,
            )
        return DispatchResult(
            ok=True,
            dispatch_id=handle.dispatch_id,
            pool=self.pool_name,
            provider=handle.provider,
            model=handle.model,
            output_text=f"[{self.pool_name}/{handle.model}] Completed '{handle.meta.get('title', '')}' cleanly.",
            evidence=f"mock://{self.pool_name}/{handle.model}/{handle.dispatch_id} exit 0",
            duration_s=self.simulated_duration_s,
        )

    def cancel(self, handle: DispatchHandle) -> bool:
        self._cancelled.add(handle.worker_id)
        return True
