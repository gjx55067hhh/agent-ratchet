"""Parallel git-worktree orchestrator pool adapter."""

from __future__ import annotations

import os
import uuid
from typing import Any

from dispatch_gateway.models import DispatchHandle, DispatchResult, PoolHealth
from dispatch_gateway.pools.base import PoolAdapter


class WorktreePoolAdapter(PoolAdapter):
    """Runs isolated parallel coding tasks inside dedicated git worktrees."""

    pool_name = "worktree"

    def __init__(self, *, repo_root: str = "") -> None:
        self.repo_root = repo_root or os.environ.get("DG_WORKTREE_REPO", "")

    def capabilities(self) -> dict[str, Any]:
        return {
            "pool": self.pool_name,
            "kinds": ["code", "frontend", "design", "ops"],
            "caps": ["remote-repo", "parallel", "code", "long-running"],
            "cost": 0,
            "latency_s": 240,
        }

    def health(self) -> PoolHealth:
        configured = bool(self.repo_root)
        return PoolHealth(
            pool=self.pool_name,
            healthy=configured,
            detail=f"repo={self.repo_root}" if configured else "DG_WORKTREE_REPO not set",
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
        branch = f"dg/{dispatch_id}"
        return DispatchHandle(
            dispatch_id=dispatch_id,
            pool=self.pool_name,
            provider=provider,
            model=model,
            worker_id=f"wt-{uuid.uuid4().hex[:8]}",
            stage_ref=stage_ref,
            meta={"branch": branch, "repo_root": self.repo_root, "title": title, **(meta or {})},
        )

    def collect(self, handle: DispatchHandle, *, wait_s: int = 0) -> DispatchResult:
        branch = handle.meta.get("branch", handle.dispatch_id)
        return DispatchResult(
            ok=True,
            dispatch_id=handle.dispatch_id,
            pool=self.pool_name,
            provider=handle.provider,
            model=handle.model,
            output_text=f"Worktree task bound to branch {branch}",
            evidence=f"worktree://{branch}",
        )

    def cancel(self, handle: DispatchHandle) -> bool:
        return True
