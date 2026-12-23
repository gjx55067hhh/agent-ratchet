"""Externalized JSON configuration loader with clean built-in defaults."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dispatch_gateway.pools.mock import is_mock_allowed

from dispatch_gateway.models import Deployment

DEFAULT_WIP_LIMITS: dict[str, int] = {
    "remote": 4,
    "api": 3,
    "subagent": 5,
    "peer": 2,
    "browser": 2,
}

DEFAULT_WIP_BUCKETS: dict[str, str] = {
    "worktree": "remote",
}

DEFAULT_DEPLOYMENTS_RAW: list[dict[str, Any]] = [
    {
        "pool": "api",
        "model": "model-reasoner",
        "provider": "provider-a",
        "order": 1,
        "cost": 0,
        "latency_s": 3,
        "caps": ["independent", "external-model", "audit", "cheap-bulk", "quota-expiring", "vision"],
        "kinds": {"audit": 4, "media": 2, "research": 1, "data": 1},
    },
    {
        "pool": "api",
        "model": "model-fast",
        "provider": "provider-b",
        "order": 2,
        "cost": 0,
        "latency_s": 4,
        "caps": ["independent", "external-model", "audit", "cheap-bulk"],
        "kinds": {"audit": 3, "research": 2, "data": 2},
    },
    {
        "pool": "remote",
        "model": "model-flash",
        "provider": "worker-node-1",
        "order": 1,
        "cost": 0,
        "latency_s": 180,
        "caps": ["remote-repo", "remote-env", "gui", "local-hardware", "long-running", "code", "cheap-bulk"],
        "kinds": {"code": 5, "frontend": 5, "design": 3, "ops": 4, "data": 2},
    },
    {
        "pool": "remote",
        "model": "model-pro",
        "provider": "worker-node-1",
        "order": 2,
        "cost": 0,
        "latency_s": 240,
        "caps": ["remote-repo", "remote-env", "gui", "local-hardware", "long-running", "code"],
        "kinds": {"code": 5, "frontend": 5, "design": 4, "ops": 3},
    },
    {
        "pool": "worktree",
        "model": "model-pro",
        "provider": "worktree-runner",
        "order": 1,
        "cost": 0,
        "latency_s": 240,
        "caps": ["remote-repo", "parallel", "code", "long-running"],
        "kinds": {"code": 3, "frontend": 3, "design": 2},
    },
    {
        "pool": "worktree",
        "model": "model-flash",
        "provider": "worktree-runner",
        "order": 2,
        "cost": 0,
        "latency_s": 180,
        "caps": ["parallel", "cheap-bulk", "code"],
        "kinds": {"code": 2, "research": 1, "data": 2, "ops": 2},
    },
    {
        "pool": "worktree",
        "model": "model-critic",
        "provider": "provider-c",
        "order": 1,
        "cost": 1,
        "latency_s": 120,
        "caps": ["independent", "external-model", "audit"],
        "kinds": {"audit": 3, "research": 1},
    },
    {
        "pool": "subagent",
        "model": "model-main",
        "provider": "host-runtime",
        "order": 1,
        "cost": 2,
        "latency_s": 60,
        "caps": ["context-heavy", "synthesis", "parallel", "research", "teaching", "code"],
        "kinds": {"research": 3, "teaching": 3, "design": 1, "code": 1, "frontend": 1, "data": 1},
    },
    {
        "pool": "browser",
        "model": "model-main",
        "provider": "browser-cdp",
        "order": 1,
        "cost": 2,
        "latency_s": 180,
        "caps": ["logged-in-browser", "gui"],
        "kinds": {"browser": 5},
    },
    {
        "pool": "peer",
        "model": "peer-alpha",
        "provider": "peer-mesh",
        "order": 2,
        "cost": 0,
        "latency_s": 300,
        "caps": ["independent", "audit", "cheap-bulk", "parallel"],
        "kinds": {"audit": 2},
    },
    {
        "pool": "peer",
        "model": "peer-beta",
        "provider": "peer-mesh",
        "order": 1,
        "cost": 0,
        "latency_s": 180,
        "caps": ["synthesis", "parallel", "research", "teaching"],
        "kinds": {"research": 2, "teaching": 2, "code": 1, "data": 1},
    },
]

DEFAULT_PACKS: dict[str, dict[str, Any]] = {
    "code": {
        "title": "Code Execution Pack",
        "required_markers": ["PACK:code", "verification"],
        "checklist": [
            "Run unit tests and record exit code 0",
            "Keep changes scoped to the target repository",
            "Record git commit SHA or diff summary in evidence",
        ],
        "recommended_pool": "remote / worktree",
    },
    "frontend": {
        "title": "Frontend UI Pack",
        "required_markers": ["PACK:frontend", "verification"],
        "checklist": [
            "Verify responsive desktop and mobile layouts",
            "Capture rendered screenshot or DOM check evidence",
            "Ensure zero console errors on load",
        ],
        "recommended_pool": "remote / worktree",
    },
    "audit": {
        "title": "Independent Audit Pack",
        "required_markers": ["PACK:audit", "independent"],
        "checklist": [
            "Route to an external model or peer (never host-only subagent)",
            "Include reproducible evidence pointers for every finding",
            "Separate confirmed defects from hypotheses",
        ],
        "recommended_pool": "api / peer",
    },
    "research": {
        "title": "Research & Synthesis Pack",
        "required_markers": ["PACK:research", "sources"],
        "checklist": [
            "Cite primary sources with dates",
            "Distinguish verified facts from estimates",
        ],
        "recommended_pool": "api / subagent",
    },
    "data": {
        "title": "Data Acquisition & Pipeline Pack",
        "required_markers": ["PACK:data", "verification"],
        "checklist": [
            "Validate row counts and schema integrity",
            "Document data channel and retry behavior",
        ],
        "recommended_pool": "remote / api",
    },
    "ops": {
        "title": "Operations & Deployment Pack",
        "required_markers": ["PACK:ops", "rollback"],
        "checklist": [
            "Check resource headroom before execution",
            "Verify health check endpoint and rollback path",
        ],
        "recommended_pool": "remote",
    },
    "browser": {
        "title": "Authenticated Browser Pack",
        "required_markers": ["PACK:browser", "session"],
        "checklist": [
            "Use CDP browser pool for logged-in sessions only",
            "Capture final state URL or screenshot evidence",
        ],
        "recommended_pool": "browser",
    },
    "design": {
        "title": "Design & Architecture Pack",
        "required_markers": ["PACK:design", "deliverable"],
        "checklist": [
            "Deliver concrete interface contract or diagram",
            "List trade-offs and non-goals explicitly",
        ],
        "recommended_pool": "remote / worktree",
    },
    "media": {
        "title": "Media Generation Pack",
        "required_markers": ["PACK:media", "deliverable"],
        "checklist": [
            "Verify output dimensions, format, and file size",
            "Prefer expiring external API quota first",
        ],
        "recommended_pool": "api",
    },
    "teaching": {
        "title": "Teaching & Explanation Pack",
        "required_markers": ["PACK:teaching", "examples"],
        "checklist": [
            "Include concrete runnable examples",
            "Verify accuracy of all commands and outputs",
        ],
        "recommended_pool": "subagent / peer",
    },
}


@dataclass
class GatewayConfig:
    """Resolved gateway configuration."""

    deployments: list[Deployment] = field(
        default_factory=lambda: [Deployment.from_dict(d) for d in DEFAULT_DEPLOYMENTS_RAW]
    )
    wip_limits: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_WIP_LIMITS))
    wip_buckets: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_WIP_BUCKETS))
    packs: dict[str, dict[str, Any]] = field(
        default_factory=lambda: json.loads(json.dumps(DEFAULT_PACKS))
    )
    allow_mock: bool = False


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_config(config_dir: Path | str | None = None, *, allow_mock: bool | None = None) -> GatewayConfig:
    """Load configuration from optional directory, falling back to built-in defaults."""
    cfg = GatewayConfig(allow_mock=is_mock_allowed(allow_mock))
    if not config_dir:
        return cfg
    base = Path(config_dir)
    dep_file = base / "deployments.json"
    if dep_file.exists():
        raw = _read_json(dep_file)
        cfg.deployments = [Deployment.from_dict(d) for d in raw.get("deployments", [])]
        if "allow_mock" in raw and allow_mock is None:
            cfg.allow_mock = bool(raw["allow_mock"])
    wip_file = base / "wip.json"
    if wip_file.exists():
        raw = _read_json(wip_file)
        if "limits" in raw:
            cfg.wip_limits = {str(k): int(v) for k, v in raw["limits"].items()}
        if "buckets" in raw:
            cfg.wip_buckets = {str(k): str(v) for k, v in raw["buckets"].items()}
    packs_file = base / "packs.json"
    if packs_file.exists():
        raw = _read_json(packs_file)
        if "packs" in raw:
            cfg.packs = dict(raw["packs"])
    return cfg
