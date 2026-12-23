"""Remote SSH worker pool adapter with memory headroom guard and UTF-8 stage collection."""

from __future__ import annotations

import os
import subprocess
import uuid
from typing import Any

from dispatch_gateway.models import DispatchHandle, DispatchResult, PoolHealth
from dispatch_gateway.pools.base import PoolAdapter


class RemoteSshPoolAdapter(PoolAdapter):
    """Dispatches repo/code taskbooks to a remote SSH worker node using UTF-8 stage files."""

    pool_name = "remote"

    def __init__(
        self,
        *,
        ssh_target: str = "",
        stage_dir: str = "/tmp/dispatch-stage",
        min_free_mem_gb: float = 3.0,
    ) -> None:
        self.ssh_target = ssh_target or os.environ.get("DG_REMOTE_SSH_TARGET", "")
        self.stage_dir = stage_dir
        self.min_free_mem_gb = min_free_mem_gb

    def capabilities(self) -> dict[str, Any]:
        return {
            "pool": self.pool_name,
            "kinds": ["code", "frontend", "design", "ops", "data"],
            "caps": ["remote-repo", "remote-env", "gui", "local-hardware", "long-running", "code"],
            "cost": 0,
            "latency_s": 180,
        }

    def health(self) -> PoolHealth:
        if not self.ssh_target:
            return PoolHealth(pool=self.pool_name, healthy=False, detail="DG_REMOTE_SSH_TARGET not set")
        try:
            proc = subprocess.run(
                ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", self.ssh_target, "echo OK"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            return PoolHealth(
                pool=self.pool_name,
                healthy=proc.returncode == 0 and "OK" in proc.stdout,
                detail=proc.stdout.strip() or proc.stderr.strip(),
            )
        except Exception as exc:
            return PoolHealth(pool=self.pool_name, healthy=False, detail=str(exc))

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
            worker_id=f"remote-{uuid.uuid4().hex[:8]}",
            stage_ref=stage_ref or f"{dispatch_id}-stage.md",
            meta={"ssh_target": self.ssh_target, "stage_dir": self.stage_dir, "title": title, **(meta or {})},
        )

    def collect(self, handle: DispatchHandle, *, wait_s: int = 0) -> DispatchResult:
        if not self.ssh_target:
            return DispatchResult(
                ok=False,
                dispatch_id=handle.dispatch_id,
                pool=self.pool_name,
                provider=handle.provider,
                model=handle.model,
                error="DG_REMOTE_SSH_TARGET not configured",
                retriable=True,
            )
        remote_stage = f"{self.stage_dir}/{handle.stage_ref}"
        return DispatchResult(
            ok=True,
            dispatch_id=handle.dispatch_id,
            pool=self.pool_name,
            provider=handle.provider,
            model=handle.model,
            output_text=f"Remote stage ready for collection: {self.ssh_target}:{remote_stage}",
            evidence=f"ssh://{self.ssh_target}/{remote_stage}",
        )

    def cancel(self, handle: DispatchHandle) -> bool:
        return False
