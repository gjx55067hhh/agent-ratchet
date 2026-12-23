"""Tests for A2A Agent Card exporter, JSON-RPC 2.0 MCP server, and MockPoolAdapter production safety guard."""

import json
from pathlib import Path

import pytest

from dispatch_gateway.adapters.a2a import build_agent_card
from dispatch_gateway.adapters.mcp_server import McpServer
from dispatch_gateway.config import load_config
from dispatch_gateway.pools.mock import MOCK_POOL_WARNING, MockPoolAdapter, MockPoolDisabledError


def test_a2a_agent_card_schema() -> None:
    cfg = load_config()
    card = build_agent_card(cfg, url="https://gateway.example.org")
    assert card["wellKnownPath"] == "/.well-known/agent-card.json"
    assert len(card["skills"]) == 10
    assert "api" in card["pools"] and "remote" in card["pools"]


def test_mock_pool_disabled_by_default_and_warns_when_opted_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DISPATCH_GATEWAY_ALLOW_MOCK", raising=False)

    # Direct instantiation fails closed without explicit opt-in
    with pytest.raises(MockPoolDisabledError):
        MockPoolAdapter("api")

    # Default production config refuses mock execution in McpServer
    prod_cfg = load_config()
    assert prod_cfg.allow_mock is False
    prod_srv = McpServer(prod_cfg, ledger_path=tmp_path / "prod-ledger.jsonl", state_path=tmp_path / "prod-state.json")
    r_blocked = prod_srv.handle_request({
        "jsonrpc": "2.0",
        "id": 10,
        "method": "tools/call",
        "params": {
            "name": "dispatch_run",
            "arguments": {"prompt": "Audit src/api.py"},
        },
    })
    blocked_payload = json.loads(r_blocked["result"]["content"][0]["text"])
    assert blocked_payload["ok"] is False
    assert blocked_payload["code"] == "MOCK_POOL_DISABLED"

    # Explicit opt-in succeeds and emits both warnings.warn(RuntimeWarning) and stderr notice
    with pytest.warns(RuntimeWarning, match="MockPoolAdapter is active"):
        adapter = MockPoolAdapter("api", allow_mock=True)
    assert adapter.health().healthy is True
    err_out = capsys.readouterr().err
    assert MOCK_POOL_WARNING in err_out

    # Environment variable opt-in also works and warns
    monkeypatch.setenv("DISPATCH_GATEWAY_ALLOW_MOCK", "1")
    with pytest.warns(RuntimeWarning, match="MockPoolAdapter is active"):
        env_adapter = MockPoolAdapter("remote")
    assert env_adapter.health().healthy is True


def test_mcp_server_initialize_list_and_call(tmp_path: Path) -> None:
    cfg = load_config(allow_mock=True)
    srv = McpServer(cfg, ledger_path=tmp_path / "ledger.jsonl", state_path=tmp_path / "state.json")

    r_init = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert r_init["result"]["serverInfo"]["name"] == "agent-ratchet"

    r_list = srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tool_names = [t["name"] for t in r_list["result"]["tools"]]
    assert {"gateway_route", "gateway_run", "gateway_manifest", "gateway_audit", "gateway_wip"} <= set(tool_names)

    r_run = srv.handle_request({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {
            "name": "gateway_run",
            "arguments": {"title": "MCP Audit", "prompt": "Audit src/api.py", "kind": "audit", "needs": ["independent"]},
        },
    })
    payload = json.loads(r_run["result"]["content"][0]["text"])
    assert payload["ok"] is True
    assert payload["pool"] == "api"
    assert payload["a2a"]["state"] == "TASK_STATE_COMPLETED"
