"""Core data models for Agent Gateway."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

VALID_KINDS: tuple[str, ...] = (
    "code",
    "audit",
    "research",
    "media",
    "browser",
    "ops",
    "design",
    "data",
    "teaching",
    "frontend",
)

VALID_POOLS: tuple[str, ...] = (
    "subagent",
    "api",
    "remote",
    "worktree",
    "browser",
    "peer",
)

FMT = "%Y-%m-%d %H:%M:%S"


@dataclass(frozen=True)
class Deployment:
    """A concrete model/worker deployment inside a resource pool."""

    pool: str
    model: str
    provider: str
    order: int = 1
    cost: int = 1  # 0 = free/expiring quota, 1 = subscription, 2 = host quota
    latency_s: int = 60
    caps: frozenset[str] = field(default_factory=frozenset)
    kinds: dict[str, int] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.pool}/{self.provider}/{self.model}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "pool": self.pool,
            "model": self.model,
            "provider": self.provider,
            "order": self.order,
            "cost": self.cost,
            "latency_s": self.latency_s,
            "caps": sorted(self.caps),
            "kinds": dict(self.kinds),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Deployment:
        return cls(
            pool=str(raw["pool"]),
            model=str(raw["model"]),
            provider=str(raw["provider"]),
            order=int(raw.get("order", 1)),
            cost=int(raw.get("cost", 1)),
            latency_s=int(raw.get("latency_s", 60)),
            caps=frozenset(raw.get("caps", ())),
            kinds={str(k): int(v) for k, v in (raw.get("kinds") or {}).items()},
        )


@dataclass
class TaskSpec:
    """Normalized incoming task specification."""

    title: str
    prompt: str
    kind: str
    needs: list[str] = field(default_factory=list)
    sort: str = "auto"  # auto | price | latency | throughput
    pool: str = "auto"
    model: str = ""
    channel: str = "none"
    override_reason: str = ""
    via_gateway: bool = True
    out_path: str = ""


@dataclass
class RouteDecision:
    """Outcome of equal-weight routing + hard constraints + WIP filtering."""

    ok: bool
    kind: str
    needs: list[str]
    sort: str
    primary: dict[str, Any] | None = None
    fallbacks: list[dict[str, Any]] = field(default_factory=list)
    scores: dict[str, dict[str, Any]] = field(default_factory=dict)
    excluded: list[dict[str, str]] = field(default_factory=list)
    wip: dict[str, dict[str, Any]] = field(default_factory=dict)
    why: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "kind": self.kind,
            "needs": self.needs,
            "sort": self.sort,
            "primary": self.primary,
            "fallbacks": self.fallbacks,
            "scores": self.scores,
            "excluded": self.excluded,
            "wip": self.wip,
            "why": self.why,
        }


@dataclass
class GateResult:
    """Result of one or more hard-gate checks."""

    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class PoolHealth:
    """Health snapshot returned by a PoolAdapter."""

    pool: str
    healthy: bool
    detail: str = "ok"
    free_memory_gb: float | None = None
    active_workers: int = 0


@dataclass
class DispatchHandle:
    """Opaque handle returned by PoolAdapter.dispatch()."""

    dispatch_id: str
    pool: str
    provider: str
    model: str
    worker_id: str
    stage_ref: str = ""
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class DispatchResult:
    """Terminal result returned by PoolAdapter.collect()."""

    ok: bool
    dispatch_id: str
    pool: str
    provider: str
    model: str
    output_text: str = ""
    evidence: str = ""
    duration_s: float = 0.0
    error: str = ""
    retriable: bool = False
