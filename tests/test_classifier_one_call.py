"""Tests for PromptClassifier (EN+ZH), Chinese short-command regressions, zero-flag 1-call CLI run, and MCP dispatch_run."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dispatch_gateway.adapters.mcp_server import McpServer
from dispatch_gateway.classifier import PromptClassifier
from dispatch_gateway.cli import main as cli_main
from dispatch_gateway.config import load_config
from dispatch_gateway.ledger import Ledger


def test_prompt_classifier_en_and_zh_with_explain() -> None:
    clf = PromptClassifier()

    c_data = clf.classify("Fetch 20 product pages and extract pricing into CSV")
    assert c_data.kind == "data"
    assert "cheap-bulk" in c_data.needs
    assert "kind=data" in c_data.explain()

    c_audit = clf.classify("对核心鉴权模块做一次独立安全审计，排查漏洞")
    assert c_audit.kind == "audit"
    assert "independent" in c_audit.needs

    c_browser = clf.classify("登录已认证的后台页面并点击发布草稿")
    assert c_browser.kind == "browser"
    assert "logged-in-browser" in c_browser.needs

    c_code = clf.classify("Refactor src/router.py scoring and run pytest unit tests")
    assert c_code.kind == "code"
    assert "remote-repo" in c_code.needs

    c_media = clf.classify("生成一张 1280x640 深色高级感封面图海报")
    assert c_media.kind == "media"

    # Ambiguous prompt defaults to external-first research (never silent subagent)
    c_ambig = clf.classify("Hello world quick thought")
    assert c_ambig.kind == "research"
    assert "external-model" in c_ambig.needs


@pytest.mark.parametrize(
    "prompt",
    [
        "修这个bug",
        "修复登录报错",
        "修bug",
        "改一下这个函数",
        "帮我加个单测",
        "写个脚本批量重命名",
        "修一下这个异常崩溃",
        "排查接口报错并调试",
        "改代码然后编译构建",
    ],
)
def test_chinese_short_code_commands_route_to_code(prompt: str) -> None:
    clf = PromptClassifier()
    res = clf.classify(prompt)
    assert res.kind == "code", f"Expected 'code' for {prompt!r}, got {res.kind!r} ({res.explain()})"
    assert "remote-repo" in res.needs
    assert "remote" in res.candidate_pools


@pytest.mark.parametrize(
    ("prompt", "expected_kind"),
    [
        ("写文档", "research"),
        ("总结一下这篇内容", "research"),
        ("调研最新方案", "research"),
        ("查一下这个标准", "research"),
        ("打开网页看看", "browser"),
        ("帮我截图保存", "browser"),
        ("并发跑这批任务", "data"),
        ("批量处理这些条目", "data"),
    ],
)
def test_chinese_short_commands_other_kinds(prompt: str, expected_kind: str) -> None:
    clf = PromptClassifier()
    res = clf.classify(prompt)
    assert res.kind == expected_kind, f"Expected {expected_kind!r} for {prompt!r}, got {res.kind!r} ({res.explain()})"


def test_zero_flag_one_call_cli_run_routes_to_non_subagent(tmp_path: Path, capsys) -> None:
    sd = str(tmp_path / "state")
    rc = cli_main([
        "--state-dir", sd,
        "run", "--allow-mock", "Fetch 20 product pages and extract pricing",
        "--json",
    ])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["kind"] == "data"
    assert payload["pool"] != "subagent"
    assert payload["a2a"]["state"] == "TASK_STATE_COMPLETED"

    ledger = Ledger(tmp_path / "state" / "dispatch-ledger.jsonl")
    rows = ledger.load()
    assert len(rows) == 1 and rows[0]["status"] == "closed"


def test_mcp_one_call_dispatch_run_verify_token_and_status(tmp_path: Path) -> None:
    cfg = load_config(allow_mock=True)
    srv = McpServer(cfg, ledger_path=tmp_path / "dispatch-ledger.jsonl", state_path=tmp_path / "gateway-state.json")

    # Tools list now includes the 3 v0.2.0 1-call / guard / status tools
    r_list = srv.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    names = {t["name"] for t in r_list["result"]["tools"]}
    assert {"dispatch_run", "dispatch_verify_token", "dispatch_status"} <= names

    # 1-call dispatch_run with only a natural-language prompt
    r_run = srv.handle_request({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {
            "name": "dispatch_run",
            "arguments": {"prompt": "Audit authentication middleware for security vulnerabilities"},
        },
    })
    res = json.loads(r_run["result"]["content"][0]["text"])
    assert res["ok"] is True
    assert res["kind"] == "audit"
    assert res["pool"] == "api"
    assert res["a2a"]["state"] == "TASK_STATE_COMPLETED"

    # dispatch_status reports live true share and ratchet status
    r_stat = srv.handle_request({
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {"name": "dispatch_status", "arguments": {"window": 20}},
    })
    stat = json.loads(r_stat["result"]["content"][0]["text"])
    assert stat["ok"] is True
    assert stat["share"]["true_non_subagent_share"] == 1.0
    assert stat["ratchet_gate"]["active"] is False

    # dispatch_verify_token rejects forged token cleanly
    r_vt = srv.handle_request({
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {"name": "dispatch_verify_token", "arguments": {"token": "dg_tok_fake.sig"}},
    })
    vt = json.loads(r_vt["result"]["content"][0]["text"])
    assert vt["ok"] is False and vt["code"] == "TOKEN_INVALID_SIGNATURE"
