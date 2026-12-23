"""A2A (Agent2Agent) Agent Card exporter (/.well-known/agent-card.json schema)."""

from __future__ import annotations

from typing import Any

from dispatch_gateway.config import GatewayConfig
from dispatch_gateway.models import VALID_KINDS, VALID_POOLS


def build_agent_card(
    config: GatewayConfig,
    *,
    name: str = "Agent Ratchet",
    url: str = "http://localhost:8765",
    version: str = "0.1.0",
) -> dict[str, Any]:
    """Export an A2A-compliant Agent Card describing gateway pools, skills, and protocols."""
    pools = sorted({d.pool for d in config.deployments})
    skills = [
        {
            "id": f"route-{kind}",
            "name": f"Route & Execute ({kind})",
            "description": f"Equal-weight multi-pool routing with hard gates and WIP caps for '{kind}' tasks.",
            "tags": [kind, "multi-pool", "a2a-ledger"],
        }
        for kind in VALID_KINDS
    ]
    return {
        "schemaVersion": "1.0",
        "name": name,
        "description": (
            "Friction-reversing multi-pool dispatch gateway for AI agents: equal-weight routing, "
            "hard gates, Little's Law WIP limits, A2A Task ledger, and MCP tool exposure."
        ),
        "url": url,
        "version": version,
        "wellKnownPath": "/.well-known/agent-card.json",
        "capabilities": {
            "streaming": False,
            "pushNotifications": False,
            "stateTransitionHistory": True,
        },
        "defaultInputModes": ["text/plain", "application/json"],
        "defaultOutputModes": ["application/json", "text/markdown", "text/html"],
        "pools": pools or list(VALID_POOLS),
        "wipLimits": dict(config.wip_limits),
        "skills": skills,
    }
