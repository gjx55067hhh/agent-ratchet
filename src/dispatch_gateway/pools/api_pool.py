"""External multi-provider REST API pool adapter (stdlib urllib only, zero external deps).

Operational rules preserved from production:
- Expiring free/promotional quotas are prioritized first in provider order.
- Transient network errors retry once; HTTP 429 (rate limit) and 402 (quota exhausted)
  fail over immediately without retrying the same provider.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass
from typing import Any

from dispatch_gateway.models import DispatchHandle, DispatchResult, PoolHealth
from dispatch_gateway.pools.base import PoolAdapter


@dataclass
class ApiEndpoint:
    provider: str
    base_url: str
    model: str
    api_key_env: str
    timeout_s: int = 60


class ApiPoolAdapter(PoolAdapter):
    """OpenAI-compatible REST API pool with instant 429/402 failover and single transient retry."""

    pool_name = "api"

    def __init__(self, endpoints: list[ApiEndpoint] | None = None) -> None:
        self.endpoints = list(endpoints or [])

    def capabilities(self) -> dict[str, Any]:
        return {
            "pool": self.pool_name,
            "kinds": ["audit", "research", "media", "data"],
            "caps": ["independent", "external-model", "audit", "cheap-bulk", "quota-expiring"],
            "cost": 0,
            "latency_s": 3,
        }

    def health(self) -> PoolHealth:
        configured = [ep.provider for ep in self.endpoints if os.environ.get(ep.api_key_env)]
        return PoolHealth(
            pool=self.pool_name,
            healthy=bool(configured),
            detail=f"configured_providers={configured}" if configured else "no API keys in env",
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
            worker_id=f"api-{provider}-{uuid.uuid4().hex[:6]}",
            stage_ref=stage_ref,
            meta={"prompt": taskbook_text, "title": title, **(meta or {})},
        )

    def _call_endpoint(self, ep: ApiEndpoint, prompt: str) -> tuple[bool, str, bool]:
        api_key = os.environ.get(ep.api_key_env, "")
        if not api_key:
            return False, f"Missing env var {ep.api_key_env}", False
        payload = json.dumps(
            {
                "model": ep.model,
                "messages": [{"role": "user", "content": prompt}],
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{ep.base_url.rstrip('/')}/chat/completions",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            method="POST",
        )
        for attempt in range(2):
            try:
                with urllib.request.urlopen(req, timeout=ep.timeout_s) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                    text = body["choices"][0]["message"]["content"]
                    return True, text, False
            except urllib.error.HTTPError as exc:
                if exc.code in (402, 429):
                    return False, f"HTTP {exc.code} on {ep.provider} (immediate failover)", True
                if attempt == 0:
                    continue
                return False, f"HTTP {exc.code} on {ep.provider}", True
            except Exception as exc:
                if attempt == 0:
                    continue
                return False, f"Transient error on {ep.provider}: {exc}", True
        return False, "unreachable", True

    def collect(self, handle: DispatchHandle, *, wait_s: int = 0) -> DispatchResult:
        t0 = time.monotonic()
        prompt = str(handle.meta.get("prompt", ""))
        ordered = sorted(
            self.endpoints,
            key=lambda e: 0 if e.provider == handle.provider else 1,
        )
        attempts: list[str] = []
        for ep in ordered:
            ok, msg, _ = self._call_endpoint(ep, prompt)
            if ok:
                return DispatchResult(
                    ok=True,
                    dispatch_id=handle.dispatch_id,
                    pool=self.pool_name,
                    provider=ep.provider,
                    model=ep.model,
                    output_text=msg,
                    evidence=f"api://{ep.provider}/{ep.model} ok ({len(msg)} chars)",
                    duration_s=round(time.monotonic() - t0, 2),
                )
            attempts.append(f"{ep.provider}: {msg}")
        return DispatchResult(
            ok=False,
            dispatch_id=handle.dispatch_id,
            pool=self.pool_name,
            provider=handle.provider,
            model=handle.model,
            duration_s=round(time.monotonic() - t0, 2),
            error="; ".join(attempts) or "No API endpoints configured",
            retriable=True,
        )

    def cancel(self, handle: DispatchHandle) -> bool:
        return True
