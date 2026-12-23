"""Red and green tests for 50% RatchetGate, anti-gaming router weights, and OverrideVerifier."""

from __future__ import annotations

from datetime import datetime, timedelta
import socket
from pathlib import Path

import pytest

from dispatch_gateway.config import load_config
from dispatch_gateway.dashboard import generate_dashboard
from dispatch_gateway.gates import RatchetGate, run_all_open_gates
from dispatch_gateway.ledger import Ledger
from dispatch_gateway.models import DispatchHandle, DispatchResult, PoolHealth
from dispatch_gateway.override_verifier import (
    OverrideVerifier,
    compute_template_fingerprint,
    normalize_override_reason,
)
from dispatch_gateway.pools.api_pool import ApiEndpoint, ApiPoolAdapter
from dispatch_gateway.pools.base import PoolAdapter
from dispatch_gateway.pools.remote_ssh import RemoteSshPoolAdapter
from dispatch_gateway.router import Router


class _UnhealthyAdapter(PoolAdapter):
    def __init__(self, pool_name: str, detail: str = "connection refused") -> None:
        self.pool_name = pool_name
        self._detail = detail

    def capabilities(self) -> dict:
        return {"pool": self.pool_name}

    def health(self) -> PoolHealth:
        return PoolHealth(pool=self.pool_name, healthy=False, detail=self._detail)

    def dispatch(self, **kwargs) -> DispatchHandle:
        raise NotImplementedError

    def collect(self, handle: DispatchHandle, *, wait_s: int = 0) -> DispatchResult:
        raise NotImplementedError

    def cancel(self, handle: DispatchHandle) -> bool:
        return False


def test_ratchet_gate_blocks_subagent_when_true_share_below_50pct() -> None:
    rg = RatchetGate(min_non_subagent_share=0.50, ratchet_window=20, min_samples=4)

    # Cold start (<4 samples) allowed
    cold = [{"id": "dsp-1", "pool": "subagent", "status": "closed"}]
    assert rg.check(pool="subagent", ledger_rows=cold).ok

    # 1 external + 3 subagent = 25% < 50% -> hard-blocked
    rows = [
        {"id": "dsp-1", "pool": "api", "status": "closed"},
        {"id": "dsp-2", "pool": "subagent", "status": "closed"},
        {"id": "dsp-3", "pool": "subagent", "status": "closed"},
        {"id": "dsp-4", "pool": "subagent", "status": "closed"},
    ]
    blocked = rg.check(pool="subagent", ledger_rows=rows)
    assert not blocked.ok
    assert any("RATCHET_GATE_BLOCKED" in e for e in blocked.errors)

    # External pool remains allowed even while ratchet is active
    assert rg.check(pool="api", ledger_rows=rows).ok

    # Bare spawns also trigger the ratchet gate: 2 external + 0 subagent + 3 bare = 2/5 = 40% < 50%
    two_ext = [
        {"id": "dsp-1", "pool": "api", "status": "closed"},
        {"id": "dsp-2", "pool": "remote", "status": "closed"},
    ]
    bare_blocked = rg.check(pool="subagent", ledger_rows=two_ext, bare_spawns=3)
    assert not bare_blocked.ok
    assert any("RATCHET_GATE_BLOCKED" in e for e in bare_blocked.errors)

    # Mechanically verified override bypasses ratchet gate
    assert rg.check(pool="subagent", ledger_rows=rows, override_verified=True).ok


def test_router_invalid_kind_dynamic_penalty_and_needs_gaming() -> None:
    cfg = load_config()
    router = Router(cfg.deployments)

    # Empty / unknown kind hard-rejected
    r_empty = router.route("", [])
    assert not r_empty.ok and "INVALID_KIND" in r_empty.why
    r_bad = router.route("made_up_kind", [])
    assert not r_bad.ok and "INVALID_KIND" in r_bad.why

    # Needs gaming: attaching vague local_context / context-heavy to a data/batch task
    r_game = router.route("data", ["local_context", "context-heavy", "cheap-bulk"])
    assert r_game.ok and r_game.primary is not None
    assert r_game.primary["pool"] != "subagent"

    # Dynamic subagent penalty when rolling subagent share >= 40%
    heavy_sub_rows = [{"id": f"dsp-{i}", "pool": "subagent", "status": "closed"} for i in range(6)]
    r_teach = router.route("teaching", ["teaching"], ledger_rows=heavy_sub_rows)
    assert r_teach.ok and r_teach.primary is not None
    # With 100% rolling subagent share, dynamic penalty shifts teaching to healthy peer pool
    assert r_teach.primary["pool"] == "peer"


def test_override_verifier_rejects_fake_outage_on_healthy_pool(tmp_path: Path) -> None:
    cfg = load_config()
    ledger = Ledger(tmp_path / "ledger.jsonl")
    router = Router(cfg.deployments, state_path=tmp_path / "state.json")
    verifier = OverrideVerifier(ledger=ledger, router=router, allow_mock=True)

    res = verifier.verify(
        reason="API pool seems unreachable right now, forcing subagent",
        target_pools=["api"],
    )
    assert not res.ok
    assert res.code == "OVERRIDE_POOL_ACTUALLY_HEALTHY"
    assert res.probed_pools["api"]["healthy"] is True
    assert len(ledger.load_override_events()) == 1


def test_override_verifier_accepts_live_unhealthy_probe_and_blocks_3rd_template_reuse(tmp_path: Path) -> None:
    cfg = load_config()
    ledger = Ledger(tmp_path / "ledger.jsonl")
    router = Router(cfg.deployments, state_path=tmp_path / "state.json")
    t0 = datetime(2026, 12, 23, 14, 0, 0)

    verifier = OverrideVerifier(
        ledger=ledger,
        router=router,
        pool_adapters={"api": _UnhealthyAdapter("api", "HTTP 503 upstream outage")},
        max_template_reuse=2,
    )

    # Normalization strips digits/timestamps so templated variants share a fingerprint
    r1_txt = "API pool returned 503 timeout at 14:01 on attempt 1"
    r2_txt = "API pool returned 503 timeout at 14:15 on attempt 2"
    r3_txt = "API pool returned 503 timeout at 14:40 on attempt 3"
    assert normalize_override_reason(r1_txt) == normalize_override_reason(r3_txt)
    assert compute_template_fingerprint(r1_txt) == compute_template_fingerprint(r3_txt)

    # 1st & 2nd legitimate overrides succeed via live unhealthy probe
    v1 = verifier.verify(reason=r1_txt, target_pools=["api"], now=t0)
    assert v1.ok and v1.code == "OK_LIVE_PROBE_FAILED"

    # Outside 15m cooldown TTL so 2nd override also exercises live probe
    v2 = verifier.verify(reason=r2_txt, target_pools=["api"], now=t0 + timedelta(minutes=20))
    assert v2.ok and v2.code == "OK_LIVE_PROBE_FAILED"

    # 3rd reuse of the same template within 24h is hard-blocked
    v3 = verifier.verify(reason=r3_txt, target_pools=["api"], now=t0 + timedelta(minutes=40))
    assert not v3.ok and v3.code == "OVERRIDE_TEMPLATE_REUSE_BLOCKED"


def test_override_verifier_accepts_recent_cooldown_receipt_and_rejects_stale_date(tmp_path: Path) -> None:
    cfg = load_config()
    ledger = Ledger(tmp_path / "ledger.jsonl")
    router = Router(cfg.deployments, state_path=tmp_path / "state.json")
    t0 = datetime(2026, 12, 23, 15, 0, 0)

    verifier = OverrideVerifier(ledger=ledger, router=router, cooldown_receipt_ttl_s=900, allow_mock=True)

    # Stale date rejected immediately
    stale = verifier.verify(
        reason="Remote pool failed on 2026-12-20 during maintenance window",
        target_pools=["remote"],
        now=t0,
    )
    assert not stale.ok and stale.code == "OVERRIDE_STALE_REASON"

    # Active cooldown receipt within TTL validates override mechanically
    router.record_cooldown("remote/worker-node-1/model-flash", seconds=300, now=t0)
    ok_cd = verifier.verify(
        reason="Remote worker cooled down after SSH memory limit hit",
        target_pools=["remote"],
        now=t0 + timedelta(seconds=60),
    )
    assert ok_cd.ok and ok_cd.code == "OK_COOLDOWN_RECEIPT"

    # Dashboard surfaces override verification telemetry
    dash_path = generate_dashboard(ledger, router, tmp_path / "dash.html")
    html = dash_path.read_text(encoding="utf-8")
    assert "Override Verification" in html
    assert "OK_COOLDOWN_RECEIPT" in html
    assert "OVERRIDE_STALE_REASON" in html


class _RealTcpProbeAdapter(PoolAdapter):
    """Non-mock PoolAdapter performing a real local TCP connect health probe."""

    def __init__(self, pool_name: str, host: str, port: int) -> None:
        self.pool_name = pool_name
        self.host = host
        self.port = port
        self.probe_calls = 0

    def capabilities(self) -> dict:
        return {"pool": self.pool_name, "mode": "real-tcp-probe"}

    def health(self) -> PoolHealth:
        self.probe_calls += 1
        try:
            with socket.create_connection((self.host, self.port), timeout=0.5):
                return PoolHealth(pool=self.pool_name, healthy=True, detail=f"tcp://{self.host}:{self.port} reachable")
        except OSError as exc:
            return PoolHealth(pool=self.pool_name, healthy=False, detail=f"tcp://{self.host}:{self.port} unreachable: {exc}")

    def dispatch(self, **kwargs) -> DispatchHandle:
        raise NotImplementedError

    def collect(self, handle: DispatchHandle, *, wait_s: int = 0) -> DispatchResult:
        raise NotImplementedError

    def cancel(self, handle: DispatchHandle) -> bool:
        return False


def test_override_verifier_real_non_mock_probe_failure_receipt_and_recovery(tmp_path: Path) -> None:
    """Fix 5: Real non-mock TCP health probe -> OK_LIVE_PROBE_FAILED -> OK_COOLDOWN_RECEIPT (no re-probe) -> recovery rejection."""
    cfg = load_config()
    ledger = Ledger(tmp_path / "ledger.jsonl")
    router = Router(cfg.deployments, state_path=tmp_path / "state.json")

    # Reserve an ephemeral localhost port, then close it so it is guaranteed unreachable
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    _, port = sock.getsockname()
    sock.close()

    tcp_adapter = _RealTcpProbeAdapter("remote", "127.0.0.1", port)
    t0 = datetime(2026, 12, 23, 16, 0, 0)
    verifier = OverrideVerifier(
        ledger=ledger,
        router=router,
        pool_adapters={"remote": tcp_adapter},
        cooldown_receipt_ttl_s=900,
        max_template_reuse=5,
        allow_mock=False,
    )

    # 1. Live probe fails against unreachable port -> OK_LIVE_PROBE_FAILED + records cooldown receipt
    v1 = verifier.verify(
        reason="Remote SSH worker unreachable on localhost probe during outage",
        target_pools=["remote"],
        now=t0,
    )
    assert v1.ok and v1.code == "OK_LIVE_PROBE_FAILED"
    assert tcp_adapter.probe_calls == 1
    assert "remote/live-probe" in (router.load_state().get("cooldowns") or {})

    # 2. Subsequent override within 15m TTL succeeds via OK_COOLDOWN_RECEIPT without re-probing
    v2 = verifier.verify(
        reason="Remote worker still in cooldown window after probe failure",
        target_pools=["remote"],
        now=t0 + timedelta(minutes=5),
    )
    assert v2.ok and v2.code == "OK_COOLDOWN_RECEIPT"
    assert tcp_adapter.probe_calls == 1  # did NOT re-probe!
    assert v2.probed_pools["remote"].get("probe_skipped") is True

    # 3. Adapter recovers (bind real listener on the same port) and 15m cooldown expires -> rejected
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", port))
    listener.listen(1)
    try:
        v3 = verifier.verify(
            reason="Claiming remote worker is still down after recovery",
            target_pools=["remote"],
            now=t0 + timedelta(minutes=16),
        )
        assert not v3.ok and v3.code == "OVERRIDE_POOL_ACTUALLY_HEALTHY"
        assert tcp_adapter.probe_calls == 2
        assert v3.probed_pools["remote"]["healthy"] is True
    finally:
        listener.close()


def test_override_verifier_with_builtin_reference_adapters_no_mock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exercise built-in RemoteSshPoolAdapter and ApiPoolAdapter health probes with allow_mock=False."""
    monkeypatch.delenv("DG_REMOTE_SSH_TARGET", raising=False)
    monkeypatch.delenv("DG_TEST_API_KEY", raising=False)

    cfg = load_config()
    ledger = Ledger(tmp_path / "ledger.jsonl")
    router = Router(cfg.deployments, state_path=tmp_path / "state.json")
    t0 = datetime(2026, 12, 23, 17, 0, 0)

    ssh_adapter = RemoteSshPoolAdapter(ssh_target="")
    api_adapter = ApiPoolAdapter(
        endpoints=[
            ApiEndpoint(
                provider="test-provider",
                base_url="http://127.0.0.1:9/v1",
                model="test-model",
                api_key_env="DG_TEST_API_KEY",
            )
        ]
    )

    verifier = OverrideVerifier(
        ledger=ledger,
        router=router,
        pool_adapters={"remote": ssh_adapter, "api": api_adapter},
        cooldown_receipt_ttl_s=900,
        allow_mock=False,
    )

    # Built-in RemoteSshPoolAdapter without target probes unhealthy -> OK_LIVE_PROBE_FAILED
    r_ssh = verifier.verify(
        reason="Remote SSH pool unconfigured during worker host migration",
        target_pools=["remote"],
        now=t0,
    )
    assert r_ssh.ok and r_ssh.code == "OK_LIVE_PROBE_FAILED"

    # Built-in ApiPoolAdapter without API key probes unhealthy -> OK_LIVE_PROBE_FAILED
    r_api = verifier.verify(
        reason="External API pool credentials expired and rotated out",
        target_pools=["api"],
        now=t0,
    )
    assert r_api.ok and r_api.code == "OK_LIVE_PROBE_FAILED"

    # Unconfigured pool with allow_mock=False fails closed (never falls back to mock)
    r_unconf = verifier.verify(
        reason="Browser pool unavailable during session reset",
        target_pools=["browser"],
        now=t0,
    )
    assert not r_unconf.ok and r_unconf.code == "OVERRIDE_NO_ADAPTER_CONFIGURED"
