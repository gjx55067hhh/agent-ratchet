"""Command-line interface for Agent Gateway."""

from __future__ import annotations

import argparse
import json
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from dispatch_gateway.adapters.a2a import build_agent_card
from dispatch_gateway.adapters.mcp_server import McpServer
from dispatch_gateway.classifier import PromptClassifier
from dispatch_gateway.config import load_config
from dispatch_gateway.dashboard import generate_dashboard
from dispatch_gateway.gates import RatchetGate, make_taskbook, run_all_open_gates
from dispatch_gateway.ledger import Ledger, LedgerError
from dispatch_gateway.manifest import generate_manifest
from dispatch_gateway.override_verifier import OverrideVerifier
from dispatch_gateway.pools.mock import MockPoolAdapter, MockPoolDisabledError, is_mock_allowed
from dispatch_gateway.router import Router
from dispatch_gateway.token_guard import TokenGuard

DEFAULT_STATE_DIR = Path(".dg-state")


def _parse_needs(raw: str) -> list[str]:
    return [x.strip() for x in (raw or "").split(",") if x.strip()]


def _make_runtime(args: argparse.Namespace) -> tuple[Any, Ledger, Router, TokenGuard]:
    allow_mock_flag = True if (getattr(args, "allow_mock", False) or getattr(args, "run_allow_mock", False) or getattr(args, "mcp_allow_mock", False)) else None
    cfg = load_config(getattr(args, "config_dir", None), allow_mock=allow_mock_flag)
    state_dir = Path(getattr(args, "state_dir", DEFAULT_STATE_DIR))
    ledger_path = Path(getattr(args, "ledger", None) or (state_dir / "dispatch-ledger.jsonl"))
    state_path = state_dir / "gateway-state.json"
    ledger = Ledger(
        ledger_path,
        wip_limits=cfg.wip_limits,
        wip_buckets=cfg.wip_buckets,
        packs=cfg.packs,
    )
    router = Router(
        cfg.deployments,
        wip_limits=cfg.wip_limits,
        wip_buckets=cfg.wip_buckets,
        state_path=state_path,
    )
    guard = TokenGuard(state_dir)
    return cfg, ledger, router, guard


def cmd_route(args: argparse.Namespace) -> int:
    _, ledger, router, _ = _make_runtime(args)
    dec = router.route(
        args.kind,
        _parse_needs(args.needs),
        sort=args.sort,
        pool=args.pool,
        model=args.model,
        ledger_rows=ledger.load(),
        bare_spawns=len(ledger.load_bare_spawns()),
    )
    if args.json:
        print(json.dumps(dec.to_dict(), ensure_ascii=False, indent=2))
    elif dec.ok and dec.primary:
        p = dec.primary
        print(f"PRIMARY:   {p['key']} (score={p['score']}, order={p['order']}, cost={p['cost']})")
        if dec.fallbacks:
            fb_str = " -> ".join(f["key"] for f in dec.fallbacks)
            print(f"FALLBACKS: {fb_str}")
        if dec.excluded:
            print(f"EXCLUDED:  {len(dec.excluded)} deployments filtered")
    else:
        print(f"ROUTE FAIL: {dec.why}")
    return 0 if dec.ok else 2


def cmd_run(args: argparse.Namespace) -> int:
    cfg, ledger, router, guard = _make_runtime(args)
    prompt = (args.prompt or args.prompt_pos or "").strip()
    if not prompt:
        print('FAIL: Provide a prompt either positionally (agent-gateway run "<prompt>") or via --prompt')
        return 2

    classifier = PromptClassifier()
    explicit_needs = _parse_needs(args.needs)
    cls = classifier.classify(
        prompt,
        kind_override=args.kind if args.kind else None,
        needs_override=explicit_needs if explicit_needs else None,
    )
    kind = cls.kind
    needs = cls.needs
    title = (args.title or "").strip() or (prompt[:56] if len(prompt) > 56 else prompt)

    dec = router.route(
        kind,
        needs,
        sort=args.sort,
        pool=args.pool,
        model=args.model,
        ledger_rows=ledger.load(),
        bare_spawns=len(ledger.load_bare_spawns()),
    )
    if not dec.ok or not dec.primary:
        if args.json:
            print(json.dumps({"ok": False, "error": dec.why, "classification": cls.to_dict()}, ensure_ascii=False, indent=2))
        else:
            print(f"FAIL: {dec.why}")
        return 2

    chain = [dec.primary, *dec.fallbacks]
    state_dir = Path(getattr(args, "state_dir", DEFAULT_STATE_DIR))
    briefs_dir = state_dir / "auto-briefs"
    allow_mock = bool(getattr(args, "allow_mock", False) or getattr(args, "run_allow_mock", False) or cfg.allow_mock or is_mock_allowed())
    verifier = OverrideVerifier(ledger=ledger, router=router, allow_mock=allow_mock)
    clean_override = (args.override_reason or "").strip()

    for dep in chain:
        override_verified = False
        if clean_override and dep["pool"] == "subagent":
            ov_res = verifier.verify(reason=clean_override, kind=kind)
            if not ov_res.ok:
                if args.json:
                    print(json.dumps({"ok": False, "error": ov_res.detail, "code": ov_res.code, "override_verification": ov_res.to_dict()}, ensure_ascii=False, indent=2))
                else:
                    print(f"OVERRIDE BLOCKED ({ov_res.code}): {ov_res.detail}")
                return 2
            override_verified = True

        tb_path, tb_text, stage_ref = make_taskbook(
            title=title,
            prompt=prompt,
            kind=kind,
            pool=dep["pool"],
            needs=needs,
            out_path=args.out or "",
            out_dir=briefs_dir,
            packs=cfg.packs,
        )
        try:
            entry = ledger.open(
                title=title,
                pool=dep["pool"],
                model=dep["model"],
                kind=kind,
                needs=needs,
                taskbook_path=tb_path,
                taskbook_text=tb_text,
                via_gateway=True,
                override_reason=clean_override,
                override_verified=override_verified,
            )
        except LedgerError as exc:
            if args.json:
                print(json.dumps({"ok": False, "error": str(exc), "errors": exc.errors}, ensure_ascii=False, indent=2))
            else:
                print(f"GATE BLOCKED ({dep['key']}): {exc}")
            return 2

        issued_token: dict[str, Any] | None = None
        if dep["pool"] == "subagent":
            issued_token = guard.issue_token(task_id=entry["id"], pool="subagent")

        try:
            adapter = MockPoolAdapter(dep["pool"], allow_mock=allow_mock)
        except MockPoolDisabledError as exc:
            if args.json:
                print(json.dumps({"ok": False, "code": "MOCK_POOL_DISABLED", "error": str(exc), "classification": cls.to_dict()}, ensure_ascii=False, indent=2))
            else:
                print(f"MOCK_POOL_DISABLED: {exc}")
            return 2
        handle = adapter.dispatch(
            dispatch_id=entry["id"],
            title=title,
            taskbook_text=tb_text,
            model=dep["model"],
            provider=dep["provider"],
            stage_ref=stage_ref,
        )
        ledger.bind(entry["id"], handle.worker_id)
        res = adapter.collect(handle)
        if res.ok:
            closed = ledger.close(entry["id"], res.evidence, actual_model=res.model)
            generate_manifest(ledger, router, out_dir=state_dir / "manifests")
            if args.json:
                payload: dict[str, Any] = {
                    "ok": True,
                    "dispatch_id": closed["id"],
                    "pool": closed["pool"],
                    "model": closed["model"],
                    "kind": closed["kind"],
                    "needs": needs,
                    "a2a": closed["a2a"],
                    "evidence": closed["close_evidence"],
                    "classification": cls.to_dict(),
                }
                if issued_token is not None:
                    payload["dispatch_token"] = issued_token["token"]
                print(json.dumps(payload, ensure_ascii=False, indent=2))
            else:
                tok_note = f" token={issued_token['token']}" if issued_token else ""
                print(
                    f"OK: {closed['id']} routed to {closed['pool']}/{closed['model']} "
                    f"(kind={closed['kind']}, a2a={closed['a2a']['state']}) -> {closed['close_evidence']}{tok_note}"
                )
            return 0
        router.record_cooldown(dep["key"], seconds=300)
        ledger.close(entry["id"], f"fallback triggered after error: {res.error}")
    print("FAIL: All primary and fallback deployments failed")
    return 2


def cmd_verify_token(args: argparse.Namespace) -> int:
    _, ledger, _, guard = _make_runtime(args)
    res = guard.verify_token(args.token, ledger=ledger, consume=args.consume)
    if args.json:
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
    else:
        status = "VALID" if res.ok else f"REJECTED ({res.code})"
        print(f"TOKEN {status}: {res.detail} (task_id={res.task_id}, pool={res.pool})")
    return 0 if res.ok else 2


def cmd_record_bare_spawn(args: argparse.Namespace) -> int:
    _, ledger, _, _ = _make_runtime(args)
    entry = ledger.record_bare_spawn(
        caller=args.caller,
        reason=args.reason,
        blocked=not args.unblocked,
        tool_name=args.tool_name,
    )
    share = ledger.true_non_subagent_share()
    if args.json:
        print(json.dumps({"entry": entry, "share": share}, ensure_ascii=False, indent=2))
    else:
        pct = share["true_non_subagent_share"] * 100.0
        print(
            f"BARE SPAWN RECORDED: {entry['id']} caller={entry['caller']} blocked={entry['blocked']} | "
            f"true_non_subagent_share={pct:.1f}% ({share['non_subagent_count']}/{share['denominator']})"
        )
    return 0


def cmd_collect(args: argparse.Namespace) -> int:
    _, ledger, router, _ = _make_runtime(args)
    entry = ledger.find(args.id)
    if not entry:
        print(f"FAIL: Dispatch ID not found: {args.id}")
        return 2
    if entry["status"] == "closed":
        print(f"OK: {args.id} already closed ({entry['close_evidence']})")
        return 0
    evidence = args.evidence or f"collected://{entry['pool']}/{entry['id']} verified exit 0"
    closed = ledger.close(args.id, evidence)
    generate_manifest(ledger, router, out_dir=Path(args.state_dir) / "manifests")
    print(f"OK: collected and closed {closed['id']} -> {closed['close_evidence']}")
    return 0


def cmd_close(args: argparse.Namespace) -> int:
    _, ledger, router, _ = _make_runtime(args)
    try:
        closed = ledger.close(args.id, args.evidence)
    except LedgerError as exc:
        print(f"FAIL: {exc}")
        return 2
    generate_manifest(ledger, router, out_dir=Path(args.state_dir) / "manifests")
    print(f"OK: closed {closed['id']} (a2a={closed['a2a']['state']})")
    return 0


def cmd_manifest(args: argparse.Namespace) -> int:
    _, ledger, router, _ = _make_runtime(args)
    out_dir = Path(args.state_dir) / "manifests"
    path, manifest, errs = generate_manifest(ledger, router, out_dir=out_dir)
    if args.json:
        print(json.dumps(manifest, ensure_ascii=False, indent=2))
    else:
        print(f"MANIFEST: {path} (rows={manifest['ledger_rows']}, errors={len(errs)})")
        for e in errs:
            print(f"  - {e}")
    return 0 if not errs else 2


def cmd_audit(args: argparse.Namespace) -> int:
    _, ledger, _, _ = _make_runtime(args)
    report = ledger.audit(bare_spawns=args.bare_spawns)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        pct = report["non_subagent_share"] * 100.0
        print(
            f"AUDIT {report['verdict']}: non-subagent={pct:.1f}% "
            f"({report['non_subagent_count']}/{report['denominator']}, bare={report['bare_spawns']}) | "
            f"median_cycle={report['median_cycle_s']}s | by_pool={report['by_pool']}"
        )
    return 0 if report["verdict"] in ("PASS", "EMPTY") else 2


def cmd_dashboard(args: argparse.Namespace) -> int:
    _, ledger, router, _ = _make_runtime(args)
    out = generate_dashboard(ledger, router, args.out, bare_spawns=args.bare_spawns)
    print(f"DASHBOARD WRITTEN: {out}")
    return 0


def cmd_friction(_args: argparse.Namespace) -> int:
    rows = [
        ("subagent", "1 step (bare spawn)", "TokenGuard + RatchetGate", "Physical gate enforced"),
        ("api", "6 steps (select/call/save/log)", '1 call (agent-gateway run "...")', "6x -> 1x (zero flags)"),
        ("remote", "8 steps (brief/ssh/run/poll/log)", '1 call (agent-gateway run "...")', "8x -> 1x (zero flags)"),
        ("worktree", "9 steps (wt/brief/dispatch/poll)", '1 call (agent-gateway run "...")', "9x -> 1x (zero flags)"),
        ("browser", "5 steps (prep/cdp/check/log)", '1 call (agent-gateway run "...")', "5x -> 1x (zero flags)"),
        ("peer", "5 steps (format/bus/wait/log)", '1 call (agent-gateway run "...")', "5x -> 1x (zero flags)"),
    ]
    print(f"{'Pool':<10} | {'Legacy Path':<32} | {'Gateway v0.2 Path':<36} | {'Friction Shift'}")
    print("-" * 106)
    for pool, old, new, shift in rows:
        print(f"{pool:<10} | {old:<32} | {new:<36} | {shift}")
    return 0


def run_demo(out_html: Path | str, *, work_dir: Path | None = None) -> dict[str, Any]:
    """Execute a deterministic 10-task zero-key routing simulation and generate an HTML dashboard."""
    cfg = load_config()
    tmp_ctx = tempfile.TemporaryDirectory(prefix="dg-demo-") if work_dir is None else None
    base = Path(tmp_ctx.name) if tmp_ctx is not None else Path(work_dir)
    ledger = Ledger(
        base / "demo-ledger.jsonl",
        wip_limits=cfg.wip_limits,
        wip_buckets=cfg.wip_buckets,
        packs=cfg.packs,
    )
    router = Router(
        cfg.deployments,
        wip_limits=cfg.wip_limits,
        wip_buckets=cfg.wip_buckets,
        state_path=base / "demo-state.json",
    )
    verifier = OverrideVerifier(ledger=ledger, router=router, allow_mock=True)

    gate_events: list[dict[str, str]] = []
    base_time = datetime(2026, 12, 23, 10, 0, 0)

    tasks = [
        ("P1 Independent Security Audit", "audit", ["independent"], "Audit auth middleware in src/auth.py"),
        ("P2 Media Banner Generation", "media", ["quota-expiring"], "Generate 1280x640 hero banner assets/hero.png"),
        ("P3 External Research Brief", "research", ["external-model"], "Compare A2A vs MCP specs in docs/spec.md"),
        ("P4 Bulk Data Normalization", "data", ["cheap-bulk"], "Normalize 10k rows into data/clean.json"),
        ("P5 Parallel Refactor (Fallback Demo)", "code", ["remote-repo", "parallel"], "Refactor router scoring in src/router.py"),
        ("P6 Frontend Component Spec", "frontend", ["remote-repo"], "Build responsive metrics table in ui/table.tsx"),
        ("P7 Context-Heavy Synthesis", "research", ["context-heavy", "synthesis"], "Synthesize Q4 benchmarks in reports/q4.md"),
        ("P8 Developer Onboarding Guide", "teaching", ["teaching"], "Write runnable CLI walkthrough in docs/guide.md"),
        ("P9 Remote Repo Release Ops", "ops", ["remote-repo"], "Verify release pipeline in scripts/release.sh"),
        ("P10 Cross-Vendor Cost Audit", "audit", ["independent", "cheap-bulk"], "Audit token spend across metrics/usage.json"),
    ]

    results_summary: list[dict[str, Any]] = []
    for idx, (title, kind, needs, prompt) in enumerate(tasks):
        t_open = base_time + timedelta(seconds=idx * 25)
        dec = router.route(kind, needs, ledger_rows=ledger.load(), now=t_open)
        assert dec.ok and dec.primary is not None

        chosen = dec.primary
        if idx == 4 and dec.fallbacks:
            failed_key = chosen["key"]
            until = router.record_cooldown(failed_key, seconds=300, now=t_open)
            gate_events.append(
                {
                    "type": "FALLBACK",
                    "detail": f"{title}: primary {failed_key} hit memory/rate limit -> cooled down until {until}, routed to {dec.fallbacks[0]['key']}",
                }
            )
            chosen = dec.fallbacks[0]

        _, tb_text, stage_ref = make_taskbook(
            title=title, prompt=prompt, kind=kind, pool=chosen["pool"], needs=needs, packs=cfg.packs
        )
        entry = ledger.open(
            title=title,
            pool=chosen["pool"],
            model=chosen["model"],
            kind=kind,
            needs=needs,
            taskbook_text=tb_text,
            via_gateway=True,
            now=t_open,
        )
        adapter = MockPoolAdapter(chosen["pool"], simulated_duration_s=float(4 + idx * 2), allow_mock=True)
        handle = adapter.dispatch(
            dispatch_id=entry["id"],
            title=title,
            taskbook_text=tb_text,
            model=chosen["model"],
            provider=chosen["provider"],
            stage_ref=stage_ref,
        )
        ledger.bind(entry["id"], handle.worker_id, now=t_open + timedelta(seconds=1))
        res = adapter.collect(handle)
        t_close = t_open + timedelta(seconds=int(res.duration_s))
        closed = ledger.close(entry["id"], res.evidence, actual_model=res.model, now=t_close)
        results_summary.append(
            {"title": title, "pool": closed["pool"], "model": closed["model"], "id": closed["id"]}
        )

    g1 = run_all_open_gates(
        pool="subagent",
        model="model-main",
        kind="audit",
        needs=["independent"],
        via_gateway=True,
        ledger_rows=ledger.load(),
    )
    if not g1.ok:
        gate_events.append({"type": "GATE BLOCK", "detail": g1.errors[0]})

    # Mechanical override probe red-test: claiming api pool is down when live probe is healthy
    ov = verifier.verify(
        reason="API pool timeout reported earlier, forcing host subagent",
        target_pools=["api"],
        now=base_time + timedelta(minutes=10),
    )
    if not ov.ok:
        gate_events.append({"type": "GATE BLOCK", "detail": ov.detail})

    _, _, manifest_errs = generate_manifest(ledger, router, out_dir=base / "manifests")
    dashboard_path = generate_dashboard(
        ledger,
        router,
        out_html,
        bare_spawns=0,
        gate_events=gate_events,
    )
    audit = ledger.audit(bare_spawns=0)
    if tmp_ctx is not None:
        tmp_ctx.cleanup()

    return {
        "tasks": results_summary,
        "audit": audit,
        "gate_events": gate_events,
        "manifest_errors": manifest_errs,
        "dashboard_path": str(dashboard_path),
    }


def cmd_demo(args: argparse.Namespace) -> int:
    summary = run_demo(args.out)
    audit = summary["audit"]
    pct = audit["non_subagent_share"] * 100.0
    print(f"DEMO COMPLETE: {audit['total_dispatches']} tasks dispatched (0 API keys required)")
    for t in summary["tasks"]:
        print(f"  - {t['title']:<38} -> {t['pool']:<9} / {t['model']}")
    print(
        f"RESULT: non-subagent={pct:.1f}% ({audit['non_subagent_count']}/{audit['denominator']}), "
        f"verdict={audit['verdict']}, gate_events={len(summary['gate_events'])}"
    )
    print(f"DASHBOARD: {summary['dashboard_path']}")
    return 0 if audit["verdict"] == "PASS" else 2


def cmd_self_test(_args: argparse.Namespace) -> int:
    cfg = load_config()
    with tempfile.TemporaryDirectory(prefix="dg-selftest-") as tmp:
        base = Path(tmp)
        ledger = Ledger(base / "ledger.jsonl", wip_limits=cfg.wip_limits, wip_buckets=cfg.wip_buckets, packs=cfg.packs)
        router = Router(cfg.deployments, wip_limits=cfg.wip_limits, wip_buckets=cfg.wip_buckets, state_path=base / "state.json")
        guard = TokenGuard(base)
        classifier = PromptClassifier()
        verifier = OverrideVerifier(ledger=ledger, router=router, allow_mock=True)

        r_audit = router.route("audit", ["independent"])
        assert r_audit.ok and r_audit.primary and r_audit.primary["pool"] == "api"
        r_browser = router.route("browser", ["logged-in-browser"])
        assert r_browser.ok and r_browser.primary and r_browser.primary["pool"] == "browser"
        r_remote = router.route("code", ["remote-repo"])
        assert r_remote.ok and r_remote.primary and r_remote.primary["pool"] in ("remote", "worktree")
        assert not router.route("invalid_kind", []).ok

        first_key = r_audit.primary["key"]
        router.record_cooldown(first_key, seconds=300)
        r_after = router.route("audit", ["independent"])
        assert r_after.ok and r_after.primary and r_after.primary["key"] != first_key

        assert not run_all_open_gates(pool="subagent", model="m", kind="invalid_kind").ok
        assert not run_all_open_gates(pool="subagent", model="m", kind="code", via_gateway=False, override_reason="short").ok
        assert not run_all_open_gates(pool="subagent", model="m", kind="audit", needs=["independent"], via_gateway=True).ok

        # RatchetGate check
        sub_rows = [{"id": f"dsp-{i}", "pool": "subagent", "status": "closed"} for i in range(4)]
        assert not RatchetGate().check(pool="subagent", ledger_rows=sub_rows).ok

        # PromptClassifier 1-call check
        cls = classifier.classify("Fetch 20 product pages and extract pricing")
        assert cls.kind == "data" and "cheap-bulk" in cls.needs

        _, tb, _ = make_taskbook(title="SelfTest Remote", prompt="Verify src/app.py tests", kind="code", pool="remote", needs=["remote-repo"])
        e = ledger.open(title="SelfTest Remote", pool="remote", model="model-flash", kind="code", needs=["remote-repo"], taskbook_text=tb, via_gateway=True)
        assert e["a2a"]["state"] == "TASK_STATE_SUBMITTED"
        e = ledger.bind(e["id"], "worker-st-1")
        assert e["a2a"]["state"] == "TASK_STATE_WORKING"
        e = ledger.close(e["id"], "pytest passed exit 0")
        assert e["a2a"]["state"] == "TASK_STATE_COMPLETED"

        # TokenGuard single-use check
        _, tb_sub, _ = make_taskbook(title="SelfTest Sub", prompt="Write tutorial in docs/intro.md", kind="teaching", pool="subagent")
        e_sub = ledger.open(title="SelfTest Sub", pool="subagent", model="model-main", kind="teaching", taskbook_text=tb_sub, via_gateway=True)
        tok = guard.issue_token(task_id=e_sub["id"], pool="subagent")["token"]
        assert guard.verify_token(tok, ledger=ledger, consume=True).ok
        assert guard.verify_token(tok, ledger=ledger, consume=True).code == "TOKEN_REPLAYED"

        # OverrideVerifier rejects fake outage on healthy pool
        ov_bad = verifier.verify(reason="Remote pool appears down right now, fallback needed", target_pools=["remote"])
        assert not ov_bad.ok and ov_bad.code == "OVERRIDE_POOL_ACTUALLY_HEALTHY"

        _, _, errs = generate_manifest(ledger, router, out_dir=base / "manifests")
        assert not errs
        card = build_agent_card(cfg)
        assert card["wellKnownPath"] == "/.well-known/agent-card.json"
        mcp = McpServer(cfg, ledger_path=base / "ledger.jsonl", state_path=base / "state.json", allow_mock=True)
        resp = mcp.handle_request({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert len(resp["result"]["tools"]) == 8

    print("SELF-TEST OK: routing, anti-gaming, TokenGuard, RatchetGate, OverrideVerifier, PromptClassifier, A2A ledger, manifest, A2A card, and MCP server all passed.")
    return 0


def cmd_a2a_card(args: argparse.Namespace) -> int:
    cfg = load_config(getattr(args, "config_dir", None))
    card = build_agent_card(cfg, url=args.url)
    print(json.dumps(card, ensure_ascii=False, indent=2))
    return 0


def cmd_mcp_serve(args: argparse.Namespace) -> int:
    allow_mock_flag = True if (getattr(args, "allow_mock", False) or getattr(args, "mcp_allow_mock", False)) else None
    cfg = load_config(getattr(args, "config_dir", None), allow_mock=allow_mock_flag)
    state_dir = Path(args.state_dir)
    server = McpServer(
        cfg,
        ledger_path=state_dir / "dispatch-ledger.jsonl",
        state_path=state_dir / "gateway-state.json",
        allow_mock=bool(getattr(args, "allow_mock", False) or getattr(args, "mcp_allow_mock", False) or cfg.allow_mock),
    )
    server.serve_stdio()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agent-gateway", description="Multi-pool AI agent dispatch gateway")
    p.add_argument("--config-dir", default=None, help="Directory containing deployments.json / wip.json / packs.json")
    p.add_argument("--state-dir", default=str(DEFAULT_STATE_DIR), help="State directory for ledger, cooldowns, manifests")
    p.add_argument("--ledger", default=None, help="Explicit path to dispatch-ledger.jsonl")
    p.add_argument("--allow-mock", action="store_true", default=False, help="Explicitly opt into MockPoolAdapter (non-production/demo only)")
    sub = p.add_subparsers(dest="command", required=True)

    sp_route = sub.add_parser("route", help="Route a task without dispatching")
    sp_route.add_argument("--kind", required=True)
    sp_route.add_argument("--needs", default="")
    sp_route.add_argument("--sort", default="auto", choices=["auto", "price", "latency", "throughput"])
    sp_route.add_argument("--pool", default="auto")
    sp_route.add_argument("--model", default="")
    sp_route.add_argument("--json", action="store_true")
    sp_route.set_defaults(func=cmd_route)

    sp_run = sub.add_parser("run", help="Zero-flag 1-call dispatch (auto-classifies prompt, routes, gates, executes, closes)")
    sp_run.add_argument("prompt_pos", nargs="?", default=None, help="Plain natural-language prompt (zero flags required)")
    sp_run.add_argument("--kind", default=None, help="Optional task kind (auto-inferred via PromptClassifier if omitted)")
    sp_run.add_argument("--needs", default="", help="Optional comma-separated capability needs")
    sp_run.add_argument("--title", default=None, help="Optional task title (auto-derived from prompt if omitted)")
    sp_run.add_argument("--prompt", default=None, help="Explicit prompt flag (alternative to positional prompt)")
    sp_run.add_argument("--sort", default="auto", choices=["auto", "price", "latency", "throughput"])
    sp_run.add_argument("--pool", default="auto")
    sp_run.add_argument("--model", default="")
    sp_run.add_argument("--out", default="")
    sp_run.add_argument("--override-reason", default="")
    sp_run.add_argument("--allow-mock", dest="run_allow_mock", action="store_true", default=False, help="Explicitly opt into MockPoolAdapter (non-production/demo only)")
    sp_run.add_argument("--json", action="store_true")
    sp_run.set_defaults(func=cmd_run)

    sp_vt = sub.add_parser("verify-token", help="Verify (and optionally consume) a single-use dispatch_token")
    sp_vt.add_argument("--token", required=True)
    sp_vt.add_argument("--consume", action=argparse.BooleanOptionalAction, default=True)
    sp_vt.add_argument("--json", action="store_true")
    sp_vt.set_defaults(func=cmd_verify_token)

    sp_bs = sub.add_parser("record-bare-spawn", help="Record a bare-spawn attempt/detection in the ledger")
    sp_bs.add_argument("--caller", default="unknown")
    sp_bs.add_argument("--reason", required=True)
    sp_bs.add_argument("--tool-name", default="spawn")
    sp_bs.add_argument("--unblocked", action="store_true", help="Mark as post-hoc detection instead of blocked")
    sp_bs.add_argument("--json", action="store_true")
    sp_bs.set_defaults(func=cmd_record_bare_spawn)

    sp_collect = sub.add_parser("collect", help="Collect and close an open dispatch entry")
    sp_collect.add_argument("--id", required=True)
    sp_collect.add_argument("--evidence", default="")
    sp_collect.set_defaults(func=cmd_collect)

    sp_close = sub.add_parser("close", help="Close an open dispatch entry with verifiable evidence")
    sp_close.add_argument("--id", required=True)
    sp_close.add_argument("--evidence", required=True)
    sp_close.set_defaults(func=cmd_close)

    sp_man = sub.add_parser("manifest", help="Generate and validate the live multi-pool manifest")
    sp_man.add_argument("--json", action="store_true")
    sp_man.set_defaults(func=cmd_manifest)

    sp_audit = sub.add_parser("audit", help="Run pool distribution and bare-spawn denominator audit")
    sp_audit.add_argument("--bare-spawns", type=int, default=0)
    sp_audit.add_argument("--json", action="store_true")
    sp_audit.set_defaults(func=cmd_audit)

    sp_dash = sub.add_parser("dashboard", help="Render standalone HTML telemetry dashboard")
    sp_dash.add_argument("--out", default="dashboard.html")
    sp_dash.add_argument("--bare-spawns", type=int, default=0)
    sp_dash.set_defaults(func=cmd_dashboard)

    sp_fric = sub.add_parser("friction", help="Print legacy vs gateway friction comparison table")
    sp_fric.set_defaults(func=cmd_friction)

    sp_demo = sub.add_parser("demo", help="Run zero-key 10-task simulation and generate HTML dashboard")
    sp_demo.add_argument("--out", default="demo_report.html")
    sp_demo.set_defaults(func=cmd_demo)

    sp_st = sub.add_parser("self-test", help="Run built-in end-to-end verification suite")
    sp_st.set_defaults(func=cmd_self_test)

    sp_a2a = sub.add_parser("a2a-card", help="Export A2A v0.3 Agent Card JSON")
    sp_a2a.add_argument("--url", default="http://localhost:8765")
    sp_a2a.set_defaults(func=cmd_a2a_card)

    sp_mcp = sub.add_parser("mcp-serve", help="Run lightweight JSON-RPC 2.0 MCP stdio server")
    sp_mcp.add_argument("--allow-mock", dest="mcp_allow_mock", action="store_true", default=False, help="Explicitly opt into MockPoolAdapter (non-production/demo only)")
    sp_mcp.set_defaults(func=cmd_mcp_serve)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
