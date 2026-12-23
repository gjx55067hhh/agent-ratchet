"""Protocol adapters for A2A (Agent2Agent) and MCP (Model Context Protocol)."""

from dispatch_gateway.adapters.a2a import build_agent_card
from dispatch_gateway.adapters.mcp_server import McpServer

__all__ = ["McpServer", "build_agent_card"]
