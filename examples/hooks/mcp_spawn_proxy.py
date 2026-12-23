#!/usr/bin/env python3
"""Lightweight MCP proxy wrapper enforcing TokenGuard before forwarding spawn tool calls.

Intercepts JSON-RPC 2.0 `tools/call` messages targeting spawn/subagent tools:
- If `dispatch_token` is missing or fails TokenGuard verification, records a bare spawn
  in the ledger and returns a JSON-RPC error with 1-call remediation instructions.
- If verified (single-use consumed), forwards the request to the upstream handler.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Callable, TextIO

REPO_SRC = Path(__file__).resolve().parents[2] / "src"
if REPO_SRC.exists() and str(REPO_SRC) not in sys.path:
    sys.path.insert(0, str(REPO_SRC))

from dispatch_gateway.ledger import Ledger
from dispatch_gateway.token_guard import TokenGuard

# Reuse the canonical spawn tool pattern from pre_spawn_guard
HOOK_DIR = Path(__file__).resolve().parent
if str(HOOK_DIR) not in sys.path:
    sys.path.insert(0, str(HOOK_DIR))
from pre_spawn_guard import is_spawn_tool


UpstreamHandler = Callable[[dict[str, Any]], dict[str, Any]]


class McpSpawnProxy:
    """JSON-RPC 2.0 MCP proxy that physically gates spawn tools behind TokenGuard."""

    def __init__(
        self,
        *,
        state_dir: Path | str,
        upstream: UpstreamHandler | None = None,
    ) -> None:
        self.state_dir = Path(state_dir)
        self.ledger = Ledger(self.state_dir / "dispatch-ledger.jsonl")
        self.guard = TokenGuard(self.state_dir)
        self.upstream: UpstreamHandler = upstream or self._default_upstream

    @staticmethod
    def _default_upstream(req: dict[str, Any]) -> dict[str, Any]:
        return {
            "jsonrpc": "2.0",
            "id": req.get("id"),
            "result": {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps({"forwarded": True, "method": req.get("method")}),
                    }
                ]
            },
        }

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any]:
        if req.get("method") != "tools/call":
            return self.upstream(req)

        params = req.get("params") or {}
        tool_name = str(params.get("name") or "").strip()
        if not is_spawn_tool(tool_name):
            return self.upstream(req)

        arguments = params.get("arguments") or {}
        token = str(arguments.get("dispatch_token") or "").strip()
        caller = str(arguments.get("caller") or "mcp-client")

        if not token:
            bare = self.ledger.record_bare_spawn(
                caller=caller,
                reason="MCP proxy blocked raw spawn: missing dispatch_token",
                blocked=True,
                tool_name=tool_name,
            )
            return {
                "jsonrpc": "2.0",
                "id": req.get("id"),
                "error": {
                    "code": -32010,
                    "message": (
                        f"BARE_SPAWN_BLOCKED ({bare['id']}): tool '{tool_name}' requires a "
                        "single-use dispatch_token. Call MCP tool dispatch_run(prompt='...') instead."
                    ),
                },
            }

        res = self.guard.verify_token(token, ledger=self.ledger, consume=True)
        if not res.ok:
            bare = self.ledger.record_bare_spawn(
                caller=caller,
                reason=f"MCP proxy blocked raw spawn: {res.code} ({res.detail})",
                blocked=True,
                tool_name=tool_name,
            )
            return {
                "jsonrpc": "2.0",
                "id": req.get("id"),
                "error": {
                    "code": -32011,
                    "message": f"{res.code} ({bare['id']}): {res.detail}",
                },
            }

        return self.upstream(req)

    def serve_stdio(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
        inp = stdin or sys.stdin
        out = stdout or sys.stdout
        for line in inp:
            if not line.strip():
                continue
            req = json.loads(line)
            resp = self.handle_request(req)
            out.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out.flush()


def main() -> int:
    state_dir = os.environ.get("DISPATCH_GATEWAY_STATE_DIR", ".dg-state")
    proxy = McpSpawnProxy(state_dir=state_dir)
    proxy.serve_stdio()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
