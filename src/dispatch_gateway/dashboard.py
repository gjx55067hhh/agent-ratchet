"""Standalone static HTML telemetry dashboard generator (zero external CDN/JS deps)."""

from __future__ import annotations

import html
from datetime import datetime
from pathlib import Path
from typing import Any

from dispatch_gateway.ledger import Ledger
from dispatch_gateway.models import FMT
from dispatch_gateway.router import Router

POOL_COLORS: dict[str, str] = {
    "api": "#d4af7a",       # champagne gold
    "remote": "#93c5fd",    # ice platinum blue
    "worktree": "#c4b5fd",  # muted titanium violet
    "subagent": "#e5a93c",  # warm amber brass
    "browser": "#e2b4bd",   # rose quartz silver
    "peer": "#86efac",      # muted emerald
}


def generate_dashboard(
    ledger: Ledger,
    router: Router,
    out_path: Path | str,
    *,
    bare_spawns: int = 0,
    gate_events: list[dict[str, str]] | None = None,
    title: str = "Agent Ratchet v0.2.1 — Live Multi-Pool Telemetry",
) -> Path:
    """Render a self-contained dark-mode HTML telemetry report."""
    rows = ledger.load()
    audit = ledger.audit(bare_spawns=bare_spawns)
    wip = audit["wip"]
    events = list(gate_events or [])
    override_events = ledger.load_override_events()
    bare_events = ledger.load_bare_spawns()
    state = router.load_state()
    cooldowns = state.get("cooldowns") or {}

    non_sub_pct = audit["non_subagent_share"] * 100.0
    verdict = audit["verdict"]
    verdict_cls = "badge-pass" if verdict == "PASS" else "badge-fail"
    open_total = sum(v["open"] for v in wip.values())
    ratchet = audit.get("ratchet_gate") or {}
    ratchet_status = "BLOCKING SUBAGENT" if ratchet.get("active") else "OPEN (>=50%)"
    ratchet_color = "#f87171" if ratchet.get("active") else "#34d399"
    ov_summary = audit.get("overrides") or {"total": 0, "verified": 0, "rejected": 0}

    # Build pool distribution bars
    max_count = max([1, *audit["by_pool"].values()])
    bar_rows_html: list[str] = []
    for pool, count in sorted(audit["by_pool"].items(), key=lambda kv: -kv[1]):
        pct = (count / audit["denominator"] * 100.0) if audit["denominator"] > 0 else 0.0
        width = (count / max_count) * 100.0
        color = POOL_COLORS.get(pool, "#94a3b8")
        bar_rows_html.append(
            f'<div class="bar-row">'
            f'<div class="bar-label"><span class="dot" style="background:{color}"></span>{html.escape(pool)}</div>'
            f'<div class="bar-track"><div class="bar-fill" style="width:{width:.1f}%;background:{color}"></div></div>'
            f'<div class="bar-val">{count} <span class="muted">({pct:.1f}%)</span></div>'
            f"</div>"
        )

    # Build WIP watermarks
    wip_html: list[str] = []
    for bucket, info in wip.items():
        pct = min(100.0, (info["open"] / info["limit"] * 100.0)) if info["limit"] > 0 else 0.0
        color = "#f87171" if info["full"] else "#34d399"
        status_txt = "FULL — GATE BLOCKING" if info["full"] else "HEALTHY"
        wip_html.append(
            f'<div class="wip-card">'
            f'<div class="wip-head"><span>{html.escape(bucket)}</span>'
            f'<span style="color:{color};font-weight:600">{info["open"]}/{info["limit"]} · {status_txt}</span></div>'
            f'<div class="wip-track"><div class="wip-fill" style="width:{pct:.1f}%;background:{color}"></div></div>'
            f"</div>"
        )

    # Recent dispatches table
    table_rows: list[str] = []
    for r in reversed(rows[-20:]):
        a2a_state = (r.get("a2a") or {}).get("state", "UNKNOWN")
        state_cls = "st-done" if a2a_state == "TASK_STATE_COMPLETED" else "st-work"
        pool_c = POOL_COLORS.get(str(r.get("pool")), "#94a3b8")
        table_rows.append(
            "<tr>"
            f'<td><code>{html.escape(str(r.get("id", "")))}</code></td>'
            f'<td>{html.escape(str(r.get("title", "")))}</td>'
            f'<td><span class="pill" style="border-color:{pool_c};color:{pool_c}">{html.escape(str(r.get("pool", "")))}</span></td>'
            f'<td><code>{html.escape(str(r.get("model", "")))}</code></td>'
            f'<td>{html.escape(str(r.get("kind", "")))}</td>'
            f'<td><span class="st {state_cls}">{html.escape(a2a_state)}</span></td>'
            f'<td class="muted">{html.escape(str(r.get("close_evidence") or "in-flight")[:72])}</td>'
            "</tr>"
        )

    # Gate, override verification, bare-spawn & cooldown events
    events_html: list[str] = []
    for ev in events:
        ev_type = ev.get("type", "GATE")
        cls = "ev-block" if "BLOCK" in ev_type else "ev-fallback"
        events_html.append(
            f'<div class="event-row">'
            f'<span class="ev-tag {cls}">{html.escape(ev_type)}</span>'
            f'<span>{html.escape(ev.get("detail", ""))}</span>'
            f"</div>"
        )
    for ov in reversed(override_events[-10:]):
        ev_cls = "ev-ok" if ov.get("ok") else "ev-block"
        tag = f"OVERRIDE:{ov.get('code', 'CHECK')}"
        events_html.append(
            f'<div class="event-row">'
            f'<span class="ev-tag {ev_cls}">{html.escape(tag)}</span>'
            f'<span>{html.escape(str(ov.get("detail") or ov.get("reason") or ""))} '
            f'<span class="muted">({html.escape(str(ov.get("template_fingerprint", "")))})</span></span>'
            f"</div>"
        )
    for bs in reversed(bare_events[-10:]):
        tag = "BARE SPAWN BLOCKED" if bs.get("blocked") else "BARE SPAWN DETECTED"
        events_html.append(
            f'<div class="event-row">'
            f'<span class="ev-tag ev-block">{tag}</span>'
            f'<span>caller=<code>{html.escape(str(bs.get("caller", "")))}</code> · '
            f'tool=<code>{html.escape(str(bs.get("tool_name", "spawn")))}</code> · '
            f'{html.escape(str(bs.get("reason", "")))}</span>'
            f"</div>"
        )
    for dep_k, until in cooldowns.items():
        events_html.append(
            f'<div class="event-row">'
            f'<span class="ev-tag ev-cool">COOLDOWN</span>'
            f'<span><code>{html.escape(dep_k)}</code> skipped until {html.escape(str(until))}</span>'
            f"</div>"
        )
    if not events_html:
        events_html.append('<div class="muted">No gate blocks, override checks, or active cooldowns recorded.</div>')

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{html.escape(title)}</title>
<style>
  :root {{
    --bg: #06070a;
    --bg-elev: #0c0f16;
    --panel: rgba(15, 19, 28, 0.88);
    --border: rgba(255, 255, 255, 0.08);
    --border-strong: rgba(212, 175, 122, 0.24);
    --text: #eceff4;
    --muted: #8b93a6;
    --gold: #d4af7a;
    --silver: #cbd5e1;
    --green: #6ee7b7;
    --red: #f87171;
    --amber: #e5a93c;
    --accent: #93c5fd;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Roboto, sans-serif;
    background:
      radial-gradient(1200px 600px at 15% -10%, rgba(212, 175, 122, 0.07), transparent 60%),
      radial-gradient(900px 500px at 88% 0%, rgba(147, 197, 253, 0.05), transparent 55%),
      linear-gradient(180deg, #06070a 0%, #0b0e14 100%);
    color: var(--text);
    padding: 32px 40px;
    line-height: 1.5;
    -webkit-font-smoothing: antialiased;
  }}
  .header {{
    display: flex; justify-content: space-between; align-items: center;
    border-bottom: 1px solid var(--border); padding-bottom: 20px; margin-bottom: 26px;
  }}
  .header h1 {{
    font-size: 23px; font-weight: 600; letter-spacing: 0.01em;
    background: linear-gradient(90deg, #f8fafc 0%, #d4af7a 100%);
    -webkit-background-clip: text; -webkit-text-fill-color: transparent;
  }}
  .header .sub {{ color: var(--muted); font-size: 12.5px; margin-top: 5px; letter-spacing: 0.01em; }}
  .badge {{
    padding: 6px 15px; border-radius: 999px; font-size: 11px; font-weight: 700;
    letter-spacing: 0.1em; text-transform: uppercase;
  }}
  .badge-pass {{
    background: rgba(110, 231, 183, 0.10); color: var(--green);
    border: 1px solid rgba(110, 231, 183, 0.32);
  }}
  .badge-fail {{
    background: rgba(248, 113, 113, 0.12); color: var(--red);
    border: 1px solid rgba(248, 113, 113, 0.35);
  }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(6, 1fr); gap: 14px; margin-bottom: 24px; }}
  .kpi {{
    background: linear-gradient(180deg, rgba(20, 24, 35, 0.92) 0%, rgba(11, 14, 20, 0.94) 100%);
    border: 1px solid var(--border); border-radius: 12px; padding: 16px 18px;
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.04);
  }}
  .kpi .lbl {{ font-size: 10.5px; text-transform: uppercase; letter-spacing: 0.09em; color: var(--muted); }}
  .kpi .val {{ font-size: 24px; font-weight: 600; margin-top: 7px; font-variant-numeric: tabular-nums; }}
  .kpi .hint {{ font-size: 11.5px; color: var(--muted); margin-top: 5px; }}
  .two-col {{ display: grid; grid-template-columns: 1.25fr 1fr; gap: 18px; margin-bottom: 24px; }}
  .panel {{
    background: linear-gradient(180deg, rgba(17, 21, 30, 0.90) 0%, rgba(10, 13, 19, 0.94) 100%);
    border: 1px solid var(--border); border-radius: 12px; padding: 20px 22px;
    box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.035);
  }}
  .panel h2 {{
    font-size: 13px; font-weight: 600; margin-bottom: 15px; color: #e8ecf3;
    letter-spacing: 0.04em; text-transform: uppercase;
  }}
  .bar-row {{ display: grid; grid-template-columns: 110px 1fr 94px; align-items: center; gap: 12px; margin-bottom: 11px; font-size: 13px; }}
  .bar-label {{ display: flex; align-items: center; gap: 8px; font-weight: 500; color: #dce2ec; }}
  .dot {{ width: 8px; height: 8px; border-radius: 50%; display: inline-block; }}
  .bar-track {{ height: 9px; background: rgba(255, 255, 255, 0.05); border-radius: 6px; overflow: hidden; }}
  .bar-fill {{ height: 100%; border-radius: 6px; opacity: 0.92; }}
  .bar-val {{ text-align: right; font-variant-numeric: tabular-nums; color: #e2e8f0; }}
  .wip-card {{ margin-bottom: 13px; }}
  .wip-head {{ display: flex; justify-content: space-between; font-size: 12px; margin-bottom: 6px; color: #d8dee9; }}
  .wip-track {{ height: 7px; background: rgba(255, 255, 255, 0.05); border-radius: 6px; overflow: hidden; }}
  .wip-fill {{ height: 100%; border-radius: 6px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
  th {{
    text-align: left; color: var(--muted); font-weight: 600; padding: 9px 10px;
    border-bottom: 1px solid var(--border); font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em;
  }}
  td {{ padding: 9px 10px; border-bottom: 1px solid rgba(255, 255, 255, 0.045); vertical-align: middle; color: #dce2ec; }}
  code {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px; color: #d4af7a; }}
  .pill {{ padding: 2px 9px; border-radius: 999px; border: 1px solid; font-size: 11px; font-weight: 600; }}
  .st {{ font-size: 10.5px; font-weight: 600; padding: 2px 8px; border-radius: 6px; letter-spacing: 0.02em; }}
  .st-done {{ background: rgba(110, 231, 183, 0.11); color: var(--green); border: 1px solid rgba(110, 231, 183, 0.25); }}
  .st-work {{ background: rgba(147, 197, 253, 0.11); color: var(--accent); border: 1px solid rgba(147, 197, 253, 0.25); }}
  .event-row {{ display: flex; gap: 10px; align-items: baseline; padding: 8px 0; border-bottom: 1px solid rgba(255, 255, 255, 0.045); font-size: 12.5px; }}
  .ev-tag {{ font-size: 10px; font-weight: 700; padding: 2px 8px; border-radius: 5px; white-space: nowrap; letter-spacing: 0.04em; }}
  .ev-block {{ background: rgba(248, 113, 113, 0.14); color: var(--red); border: 1px solid rgba(248, 113, 113, 0.28); }}
  .ev-fallback {{ background: rgba(229, 169, 60, 0.14); color: var(--amber); border: 1px solid rgba(229, 169, 60, 0.28); }}
  .ev-cool {{ background: rgba(147, 197, 253, 0.14); color: var(--accent); border: 1px solid rgba(147, 197, 253, 0.28); }}
  .ev-ok {{ background: rgba(110, 231, 183, 0.12); color: var(--green); border: 1px solid rgba(110, 231, 183, 0.26); }}
  .muted {{ color: var(--muted); }}
  .footer {{ margin-top: 22px; font-size: 11.5px; color: var(--muted); text-align: right; letter-spacing: 0.02em; }}
</style>
</head>
<body>
  <div class="header">
    <div>
      <h1>{html.escape(title)}</h1>
      <div class="sub">Zero-dependency A2A Ledger · TokenGuard · 50% RatchetGate · Mechanical Override Verifier · Generated {datetime.now().strftime(FMT)}</div>
    </div>
    <span class="badge {verdict_cls}">AUDIT {html.escape(verdict)}</span>
  </div>

  <div class="kpi-grid">
    <div class="kpi">
      <div class="lbl">True Non-Subagent Share</div>
      <div class="val" style="color:{'var(--green)' if non_sub_pct >= 50 else 'var(--red)'}">{non_sub_pct:.1f}%</div>
      <div class="hint">{audit['non_subagent_count']} / {audit['denominator']} (target &ge; 50%)</div>
    </div>
    <div class="kpi">
      <div class="lbl">Ledger + Bare Spawns</div>
      <div class="val">{audit['total_dispatches']} <span class="muted" style="font-size:15px">+{audit['bare_spawns']}</span></div>
      <div class="hint">Denominator = {audit['denominator']}</div>
    </div>
    <div class="kpi">
      <div class="lbl">50% Ratchet Gate</div>
      <div class="val" style="font-size:16px;color:{ratchet_color};margin-top:11px">{ratchet_status}</div>
      <div class="hint">Window {ratchet.get('denominator', 0)} · min {ratchet.get('min_samples', 4)}</div>
    </div>
    <div class="kpi">
      <div class="lbl">Override Verification</div>
      <div class="val">{ov_summary['verified']}<span class="muted" style="font-size:15px">/{ov_summary['total']}</span></div>
      <div class="hint">{ov_summary['rejected']} rejected mechanically</div>
    </div>
    <div class="kpi">
      <div class="lbl">In-Flight WIP</div>
      <div class="val">{open_total}</div>
      <div class="hint">Little's Law capped</div>
    </div>
    <div class="kpi">
      <div class="lbl">Median Cycle Time</div>
      <div class="val">{audit['median_cycle_s']}s</div>
      <div class="hint">Max pool: {html.escape(audit['single_pool_max']['pool'])} ({audit['single_pool_max']['share']*100:.1f}%)</div>
    </div>
  </div>

  <div class="two-col">
    <div class="panel">
      <h2>Multi-Pool Dispatch Distribution</h2>
      {''.join(bar_rows_html)}
    </div>
    <div class="panel">
      <h2>Little's Law WIP Capacity Watermarks</h2>
      {''.join(wip_html)}
    </div>
  </div>

  <div class="panel" style="margin-bottom:24px">
    <h2>Hard Gates, Override Verification, Bare-Spawn Blocks &amp; Cooldowns</h2>
    {''.join(events_html)}
  </div>

  <div class="panel">
    <h2>Recent A2A Dispatch Ledger Entries</h2>
    <table>
      <thead>
        <tr>
          <th>ID</th><th>Title</th><th>Pool</th><th>Model</th><th>Kind</th><th>A2A State</th><th>Verification Evidence</th>
        </tr>
      </thead>
      <tbody>
        {''.join(table_rows) or '<tr><td colspan="7" class="muted">No ledger entries yet.</td></tr>'}
      </tbody>
    </table>
  </div>

  <div class="footer">Agent Ratchet v0.2.1 · Standalone static telemetry report</div>
</body>
</html>
"""
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(doc, encoding="utf-8")
    return target
