"""Tests for equal-weight routing, hard constraints, fallback, cooldown, WIP avoidance, and sort modes."""

from datetime import datetime, timedelta
from pathlib import Path

from dispatch_gateway.config import load_config
from dispatch_gateway.router import Router


def test_hard_constraints_independent_audit_blocks_subagent(tmp_path: Path) -> None:
    cfg = load_config()
    router = Router(cfg.deployments, state_path=tmp_path / "state.json")
    dec = router.route("audit", ["independent"])
    assert dec.ok and dec.primary is not None
    assert dec.primary["pool"] == "api"
    assert all(fb["pool"] != "subagent" for fb in dec.fallbacks)
    assert any("subagent" in ex["dep"] for ex in dec.excluded)


def test_hard_constraints_logged_in_browser_only_browser(tmp_path: Path) -> None:
    cfg = load_config()
    router = Router(cfg.deployments, state_path=tmp_path / "state.json")
    dec = router.route("browser", ["logged-in-browser"])
    assert dec.ok and dec.primary is not None
    assert dec.primary["pool"] == "browser"
    assert dec.fallbacks == []


def test_browser_never_selected_as_generic_fallback(tmp_path: Path) -> None:
    cfg = load_config()
    router = Router(cfg.deployments, state_path=tmp_path / "state.json")
    dec = router.route("code", ["parallel"])
    assert dec.ok and dec.primary is not None
    assert dec.primary["pool"] != "browser"
    assert all(fb["pool"] != "browser" for fb in dec.fallbacks)


def test_remote_repo_only_remote_or_worktree(tmp_path: Path) -> None:
    cfg = load_config()
    router = Router(cfg.deployments, state_path=tmp_path / "state.json")
    dec = router.route("code", ["remote-repo"])
    assert dec.ok and dec.primary is not None
    assert dec.primary["pool"] in ("remote", "worktree")
    assert all(fb["pool"] in ("remote", "worktree") for fb in dec.fallbacks)


def test_cooldown_skips_failed_deployment_and_recovers_after_expiry(tmp_path: Path) -> None:
    cfg = load_config()
    router = Router(cfg.deployments, state_path=tmp_path / "state.json")
    t0 = datetime(2026, 12, 23, 12, 0, 0)
    first = router.route("audit", ["independent"], now=t0)
    assert first.ok and first.primary is not None
    failed_key = first.primary["key"]

    router.record_cooldown(failed_key, seconds=300, now=t0)
    second = router.route("audit", ["independent"], now=t0 + timedelta(seconds=60))
    assert second.ok and second.primary is not None
    assert second.primary["key"] != failed_key

    recovered = router.route("audit", ["independent"], now=t0 + timedelta(seconds=301))
    assert recovered.ok and recovered.primary is not None
    assert recovered.primary["key"] == failed_key


def test_wip_cap_avoids_full_bucket(tmp_path: Path) -> None:
    cfg = load_config()
    router = Router(cfg.deployments, wip_limits=cfg.wip_limits, wip_buckets=cfg.wip_buckets, state_path=tmp_path / "state.json")
    # Fill remote bucket (limit 4) with 2 remote + 2 worktree open entries
    rows = [
        {"id": "dsp-1", "pool": "remote", "status": "open"},
        {"id": "dsp-2", "pool": "remote", "status": "open"},
        {"id": "dsp-3", "pool": "worktree", "status": "open"},
        {"id": "dsp-4", "pool": "worktree", "status": "open"},
    ]
    dec = router.route("code", ["remote-repo"], ledger_rows=rows)
    assert not dec.ok
    assert "WIP cap" in dec.excluded[0]["why"] or any("WIP cap" in ex["why"] for ex in dec.excluded)


def test_sort_modes_price_latency_throughput(tmp_path: Path) -> None:
    cfg = load_config()
    router = Router(cfg.deployments, state_path=tmp_path / "state.json")
    d_price = router.route("research", ["external-model"], sort="price")
    d_lat = router.route("research", ["external-model"], sort="latency")
    d_tp = router.route("research", ["external-model"], sort="throughput")
    assert d_price.ok and d_lat.ok and d_tp.ok
    assert d_price.primary["cost"] == 0
