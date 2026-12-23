"""Red and green tests for every hard gate, preflight check, and pack_gate."""

from dispatch_gateway.gates import check_pack_gate, check_taskbook_preflight, make_taskbook, run_all_open_gates


def test_red_invalid_kind_blocked() -> None:
    res = run_all_open_gates(pool="remote", model="model-flash", kind="made_up", via_gateway=True)
    assert not res.ok
    assert any("kind_gate" in e for e in res.errors)


def test_red_manual_subagent_short_override_blocked() -> None:
    res = run_all_open_gates(pool="subagent", model="model-main", kind="code", via_gateway=False, override_reason="too short")
    assert not res.ok
    assert any("manual_subagent_gate" in e for e in res.errors)


def test_red_independent_audit_on_subagent_blocked() -> None:
    res = run_all_open_gates(pool="subagent", model="model-main", kind="audit", needs=["independent"], via_gateway=True)
    assert not res.ok
    assert any("independent_audit_gate" in e for e in res.errors)


def test_red_five_consecutive_subagent_blocked() -> None:
    rows = [{"id": f"dsp-{i}", "pool": "subagent", "status": "closed"} for i in range(5)]
    res = run_all_open_gates(pool="subagent", model="model-main", kind="research", via_gateway=True, ledger_rows=rows)
    assert not res.ok
    assert any("consecutive_subagent_gate" in e for e in res.errors)


def test_red_stale_unverified_override_blocked_once_remote_closed() -> None:
    rows = [{"id": "dsp-ok", "pool": "remote", "status": "closed"}]
    res = run_all_open_gates(
        pool="subagent",
        model="model-main",
        kind="code",
        channel="remote",
        override_reason="Remote repo channel unverified so fallback to subagent",
        via_gateway=False,
        ledger_rows=rows,
    )
    assert not res.ok
    assert any("stale_override_gate" in e for e in res.errors)


def test_red_wip_cap_gate_blocks_when_full() -> None:
    rows = [{"id": f"dsp-{i}", "pool": "api", "status": "open"} for i in range(3)]
    res = run_all_open_gates(pool="api", model="model-reasoner", kind="audit", via_gateway=True, ledger_rows=rows)
    assert not res.ok
    assert any("wip_cap_gate" in e for e in res.errors)


def test_red_pack_gate_missing_sections_and_evasion() -> None:
    bare = "# Taskbook: Bare\n\n## Goal\nEdit src/app.py\n\n## Done Criteria\npytest exit 0\n\n## Output\ndiff\n\n## Boundaries\nscope only\n"
    assert not check_pack_gate(bare, "code").ok

    # Cross-kind evasion: code taskbook building frontend UI without PACK:frontend
    _, code_frontend_tb, _ = make_taskbook(
        title="Build UI",
        prompt="Build responsive frontend UI react component in ui/app.tsx",
        kind="code",
        pool="remote",
    )
    assert not check_pack_gate(code_frontend_tb, "code").ok


def test_green_research_meta_mention_does_not_false_trigger() -> None:
    _, tb, _ = make_taskbook(
        title="Domain Audit",
        prompt="Compare frontend UI and data acquisition architecture in docs/review.md",
        kind="research",
        pool="api",
        needs=["external-model"],
    )
    assert check_taskbook_preflight(tb).ok
    assert check_pack_gate(tb, "research").ok


def test_red_placeholder_and_unready_blocked() -> None:
    bad = "# Taskbook: Incomplete\n\n## Goal\nFix src/a.py TBD\n\n## Done Criteria\nexit 0\n\n## Output\nreport\n\n## Boundaries\nnone\n"
    assert not check_taskbook_preflight(bad).ok
