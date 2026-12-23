"""Red and green tests for TokenGuard, bare-spawn denominator, PreToolUse hook, and MCP spawn proxy."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from dispatch_gateway.cli import main as cli_main
from dispatch_gateway.gates import make_taskbook
from dispatch_gateway.ledger import Ledger
from dispatch_gateway.token_guard import TokenGuard, TokenGuardError

REPO_ROOT = Path(__file__).resolve().parents[1]
HOOK_SCRIPT = REPO_ROOT / "examples" / "hooks" / "pre_spawn_guard.py"


def _open_subagent_entry(ledger: Ledger, title: str = "Subagent Task") -> dict:
    _, tb, _ = make_taskbook(
        title=title,
        prompt="Explain CLI workflow in docs/walkthrough.md",
        kind="teaching",
        pool="subagent",
    )
    return ledger.open(
        title=title,
        pool="subagent",
        model="model-main",
        kind="teaching",
        taskbook_text=tb,
        via_gateway=True,
    )


def test_token_guard_only_issues_for_subagent_and_creates_0600_secret(tmp_path: Path) -> None:
    guard = TokenGuard(tmp_path)
    with pytest.raises(TokenGuardError) as exc_info:
        guard.issue_token(task_id="dsp-1234", pool="api")
    assert exc_info.value.code == "TOKEN_POOL_MISMATCH"

    issued = guard.issue_token(task_id="dsp-1234", pool="subagent")
    assert issued["token"].startswith("dg_tok_")
    assert guard.secret_path.exists()
    mode = stat.S_IMODE(guard.secret_path.stat().st_mode)
    assert mode == 0o600


def test_token_guard_single_use_replay_forged_expired_and_ledger_binding(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "dispatch-ledger.jsonl")
    entry = _open_subagent_entry(ledger)
    guard = TokenGuard(tmp_path, secret="unit-test-secret", default_ttl_s=60)
    t0 = datetime(2026, 12, 23, 12, 0, 0)

    issued = guard.issue_token(task_id=entry["id"], pool="subagent", now=t0)
    tok = issued["token"]

    # First verification consumes the token
    ok_res = guard.verify_token(tok, ledger=ledger, consume=True, now=t0 + timedelta(seconds=10))
    assert ok_res.ok and ok_res.code == "OK" and ok_res.task_id == entry["id"]

    # Replay attempt is blocked
    replay_res = guard.verify_token(tok, ledger=ledger, consume=True, now=t0 + timedelta(seconds=15))
    assert not replay_res.ok and replay_res.code == "TOKEN_REPLAYED"

    # Forged signature is blocked
    forged = tok[:-4] + "XXXX"
    forged_res = guard.verify_token(forged, ledger=ledger, consume=True, now=t0 + timedelta(seconds=15))
    assert not forged_res.ok and forged_res.code == "TOKEN_INVALID_SIGNATURE"

    # Expired token is blocked
    issued2 = guard.issue_token(task_id=entry["id"], pool="subagent", ttl_s=30, now=t0)
    exp_res = guard.verify_token(issued2["token"], ledger=ledger, consume=True, now=t0 + timedelta(seconds=61))
    assert not exp_res.ok and exp_res.code == "TOKEN_EXPIRED"

    # Token pointing to non-existent ledger task is blocked
    ghost = guard.issue_token(task_id="dsp-nonexistent", pool="subagent", now=t0)
    ghost_res = guard.verify_token(ghost["token"], ledger=ledger, consume=True, now=t0 + timedelta(seconds=5))
    assert not ghost_res.ok and ghost_res.code == "TOKEN_LEDGER_MISMATCH"


def test_pre_spawn_guard_hook_blocks_bare_spawn_and_penalizes_denominator(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "dispatch-ledger.jsonl")
    # Seed 2 non-subagent dispatches -> 100% ledger-only share
    ledger.record(title="A1", pool="api", model="model-reasoner", kind="audit", note="ok")
    ledger.record(title="R1", pool="remote", model="model-flash", kind="code", note="ok")
    assert ledger.true_non_subagent_share()["true_non_subagent_share"] == 1.0

    env = {**os.environ, "DISPATCH_GATEWAY_STATE_DIR": str(tmp_path)}

    # 1. Non-spawn tool passes with exit 0
    non_spawn = subprocess.run(
        [sys.executable, str(HOOK_SCRIPT)],
        input=json.dumps({"tool_name": "read_file", "tool_input": {"path": "README.md"}}),
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert non_spawn.returncode == 0

    # 2. Bare spawn without dispatch_token -> exit 2 + logged in bare_spawns
    bare_proc = subprocess.run(
        [sys.executable, str(HOOK_SCRIPT)],
        input=json.dumps({"tool_name": "spawn", "tool_input": {"prompt": "do quick task"}, "caller": "agent-a"}),
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert bare_proc.returncode == 2
    err_payload = json.loads(bare_proc.stderr)
    assert err_payload["code"] == "BARE_SPAWN_BLOCKED"
    assert "agent-gateway run" in err_payload["message"]

    # Denominator now includes the blocked bare spawn: 2 / (2 + 1) = 66.7%
    share = ledger.true_non_subagent_share()
    assert share["bare_spawns"] == 1
    assert share["denominator"] == 3
    assert share["true_non_subagent_share"] == round(2 / 3, 4)

    # 3. Valid gateway-issued token passes exit 0 once, then replay fails exit 2
    sub_entry = _open_subagent_entry(ledger, title="Authorized Subagent")
    guard = TokenGuard(tmp_path)
    tok = guard.issue_token(task_id=sub_entry["id"], pool="subagent")["token"]

    ok_proc = subprocess.run(
        [sys.executable, str(HOOK_SCRIPT)],
        input=json.dumps({"tool_name": "sessions_spawn", "tool_input": {"dispatch_token": tok}}),
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert ok_proc.returncode == 0

    replay_proc = subprocess.run(
        [sys.executable, str(HOOK_SCRIPT)],
        input=json.dumps({"tool_name": "sessions_spawn", "tool_input": {"dispatch_token": tok}}),
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert replay_proc.returncode == 2
    assert json.loads(replay_proc.stderr)["code"] == "TOKEN_REPLAYED"


def test_mcp_spawn_proxy_enforces_token_guard(tmp_path: Path) -> None:
    sys.path.insert(0, str(REPO_ROOT / "examples" / "hooks"))
    from mcp_spawn_proxy import McpSpawnProxy

    forwarded: list[dict] = []
    proxy = McpSpawnProxy(
        state_dir=tmp_path,
        upstream=lambda req: (forwarded.append(req) or {"jsonrpc": "2.0", "id": req.get("id"), "result": {"ok": True}}),
    )

    # Bare spawn rejected with JSON-RPC error -32010
    r_block = proxy.handle_request({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "agent_spawn", "arguments": {"prompt": "shortcut"}},
    })
    assert "error" in r_block and r_block["error"]["code"] == -32010
    assert len(forwarded) == 0
    assert len(proxy.ledger.load_bare_spawns()) == 1

    # Valid token forwarded once
    sub_entry = _open_subagent_entry(proxy.ledger, title="Proxy Authorized")
    tok = proxy.guard.issue_token(task_id=sub_entry["id"], pool="subagent")["token"]
    r_ok = proxy.handle_request({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "agent_spawn", "arguments": {"prompt": "legit", "dispatch_token": tok}},
    })
    assert r_ok.get("result", {}).get("ok") is True
    assert len(forwarded) == 1


def test_cli_verify_token_and_record_bare_spawn(tmp_path: Path) -> None:
    sd = str(tmp_path / "state")
    assert cli_main([
        "--state-dir", sd, "record-bare-spawn",
        "--caller", "worker-x", "--reason", "bypassed gateway", "--json",
    ]) == 0
    ledger = Ledger(tmp_path / "state" / "dispatch-ledger.jsonl")
    assert len(ledger.load_bare_spawns()) == 1

    sub_entry = _open_subagent_entry(ledger, title="CLI Token Check")
    guard = TokenGuard(tmp_path / "state")
    tok = guard.issue_token(task_id=sub_entry["id"], pool="subagent")["token"]
    assert cli_main(["--state-dir", sd, "verify-token", "--token", tok, "--no-consume"]) == 0
    assert cli_main(["--state-dir", sd, "verify-token", "--token", tok, "--consume"]) == 0
    assert cli_main(["--state-dir", sd, "verify-token", "--token", tok, "--consume"]) == 2
