#!/usr/bin/env python3
"""Drop-in PreToolUse hook enforcing physical TokenGuard interception on raw spawn calls.

Usage (stdin JSON from agent runtime PreToolUse hook):
    echo '{"tool_name": "spawn", "tool_input": {"prompt": "do work"}}' | \
        DISPATCH_GATEWAY_STATE_DIR=.dg-state python3 examples/hooks/pre_spawn_guard.py

Exit codes:
    0 -> Non-spawn tool, OR valid single-use dispatch_token verified and consumed.
    2 -> Spawn tool blocked (missing, forged, expired, or replayed dispatch_token).
         Records the attempt in bare-spawns.jsonl and prints remediation instructions.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

# Allow running directly from repo root without editable install
REPO_SRC = Path(__file__).resolve().parents[2] / "src"
if REPO_SRC.exists() and str(REPO_SRC) not in sys.path:
    sys.path.insert(0, str(REPO_SRC))

from dispatch_gateway.ledger import Ledger
from dispatch_gateway.token_guard import TokenGuard

SPAWN_TOOL_RE = re.compile(
    r"(?:^|[._:/-])(?:spawn|subagent|sessions_spawn|agent_spawn|create_subagent|task_spawn)(?:$|[._:/-])",
    re.IGNORECASE,
)


def is_spawn_tool(tool_name: str) -> bool:
    return bool(SPAWN_TOOL_RE.search((tool_name or "").strip()))


def extract_tool_call(payload: dict[str, Any]) -> tuple[str, dict[str, Any], str]:
    tool_name = str(payload.get("tool_name") or payload.get("name") or "").strip()
    tool_input = payload.get("tool_input") or payload.get("arguments") or {}
    if not isinstance(tool_input, dict):
        tool_input = {}
    caller = str(payload.get("caller") or payload.get("session_id") or "agent-runtime")
    return tool_name, tool_input, caller


def evaluate_hook_payload(
    payload: dict[str, Any],
    *,
    state_dir: Path | str,
    consume: bool = True,
) -> tuple[int, dict[str, Any]]:
    tool_name, tool_input, caller = extract_tool_call(payload)
    if not is_spawn_tool(tool_name):
        return 0, {"allowed": True, "tool_name": tool_name, "reason": "not a spawn tool"}

    token = str(tool_input.get("dispatch_token") or payload.get("dispatch_token") or "").strip()
    sd = Path(state_dir)
    ledger = Ledger(sd / "dispatch-ledger.jsonl")
    guard = TokenGuard(sd)

    if not token:
        bare = ledger.record_bare_spawn(
            caller=caller,
            reason="PreToolUse blocked raw spawn: missing dispatch_token",
            blocked=True,
            tool_name=tool_name,
        )
        return 2, {
            "allowed": False,
            "code": "BARE_SPAWN_BLOCKED",
            "bare_spawn_id": bare["id"],
            "tool_name": tool_name,
            "message": (
                "Blocked bare spawn: raw subagent spawn requires a single-use dispatch_token "
                "issued by Agent Gateway. Use 1-call dispatch instead: "
                'agent-gateway run "<your task prompt>" or MCP tool dispatch_run(prompt="...").'
            ),
        }

    res = guard.verify_token(token, ledger=ledger, consume=consume)
    if not res.ok:
        bare = ledger.record_bare_spawn(
            caller=caller,
            reason=f"PreToolUse blocked raw spawn: {res.code} ({res.detail})",
            blocked=True,
            tool_name=tool_name,
        )
        return 2, {
            "allowed": False,
            "code": res.code,
            "bare_spawn_id": bare["id"],
            "tool_name": tool_name,
            "message": (
                f"Blocked spawn ({res.code}): {res.detail}. "
                'Route through agent-gateway run "<prompt>" or MCP dispatch_run instead.'
            ),
        }

    return 0, {
        "allowed": True,
        "code": "OK",
        "task_id": res.task_id,
        "tool_name": tool_name,
        "message": f"Verified and consumed dispatch_token for ledger task {res.task_id}",
    }


def main() -> int:
    raw = sys.stdin.read().strip()
    if not raw:
        print(json.dumps({"allowed": True, "reason": "empty stdin"}))
        return 0
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(json.dumps({"allowed": False, "code": "INVALID_JSON", "message": str(exc)}), file=sys.stderr)
        return 2

    state_dir = os.environ.get("DISPATCH_GATEWAY_STATE_DIR", ".dg-state")
    code, result = evaluate_hook_payload(payload, state_dir=state_dir, consume=True)
    stream = sys.stdout if code == 0 else sys.stderr
    print(json.dumps(result, ensure_ascii=False), file=stream)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
