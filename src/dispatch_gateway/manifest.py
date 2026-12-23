"""Auto-generated multi-pool manifest and mechanical verification gate.

Replaces manual manifest updates (which drifted 94.1h stale in production)
by generating watermarks, open-item lists, and routing diagnostics directly
from the live dispatch ledger.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from dispatch_gateway.ledger import Ledger
from dispatch_gateway.models import FMT, VALID_POOLS
from dispatch_gateway.router import Router


def validate_manifest(manifest: dict[str, Any], *, max_age_hours: float = 24.0) -> list[str]:
    """Mechanically verify manifest schema, pool coverage, and freshness."""
    errors: list[str] = []
    if not isinstance(manifest, dict):
        return ["Manifest must be a JSON object"]

    for key in ("generated_at", "ledger_rows", "pools", "wip", "idle_detail"):
        if key not in manifest:
            errors.append(f"Missing required manifest field: {key}")

    pools = manifest.get("pools")
    if isinstance(pools, dict):
        for p in VALID_POOLS:
            if p not in pools:
                errors.append(f"Manifest missing pool entry: {p}")
            else:
                info = pools[p]
                if "open" not in info or "total" not in info or "open_items" not in info:
                    errors.append(f"Pool '{p}' missing required fields (open/total/open_items)")
                elif info["open"] != len(info["open_items"]):
                    errors.append(
                        f"Pool '{p}' open count ({info['open']}) != len(open_items) ({len(info['open_items'])})"
                    )
    else:
        errors.append("Manifest 'pools' must be a dict")

    gen_at = manifest.get("generated_at")
    if isinstance(gen_at, str):
        try:
            dt = datetime.strptime(gen_at, FMT)
            age_h = (datetime.now() - dt).total_seconds() / 3600.0
            if age_h > max_age_hours:
                errors.append(f"Manifest is stale ({age_h:.1f}h > {max_age_hours:.1f}h)")
        except ValueError:
            errors.append(f"Invalid generated_at timestamp format: {gen_at!r}")

    return errors


def generate_manifest(
    ledger: Ledger,
    router: Router,
    *,
    out_dir: Path | str | None = None,
    now: datetime | None = None,
) -> tuple[Path | None, dict[str, Any], list[str]]:
    """Generate a live pool manifest from the ledger and validate it."""
    rows = ledger.load()
    ts = now or datetime.now()
    wip = ledger.wip_status()

    pools_summary: dict[str, dict[str, Any]] = {}
    for p in VALID_POOLS:
        p_rows = [r for r in rows if r.get("pool") == p]
        open_items = [
            {
                "id": r.get("id"),
                "title": r.get("title"),
                "model": r.get("model"),
                "worker_id": r.get("worker_id"),
                "opened_at": r.get("opened_at"),
                "a2a_state": (r.get("a2a") or {}).get("state", "UNKNOWN"),
            }
            for r in p_rows
            if r.get("status") == "open"
        ]
        pools_summary[p] = {
            "total": len(p_rows),
            "open": len(open_items),
            "closed": sum(1 for r in p_rows if r.get("status") == "closed"),
            "open_items": open_items,
        }

    probes = [
        ("audit_independent", "audit", ["independent"]),
        ("code_remote", "code", ["remote-repo"]),
        ("research_general", "research", ["external-model"]),
        ("browser_auth", "browser", ["logged-in-browser"]),
    ]
    idle_detail: dict[str, Any] = {}
    for name, kind, needs in probes:
        dec = router.route(kind, needs, ledger_rows=rows, now=ts)
        idle_detail[name] = {
            "ok": dec.ok,
            "primary": dec.primary["key"] if dec.primary else None,
            "score": dec.primary["score"] if dec.primary else None,
            "fallbacks": [f["key"] for f in dec.fallbacks[:2]],
            "why": dec.why,
        }

    manifest: dict[str, Any] = {
        "schema_version": "1.0",
        "generated_at": ts.strftime(FMT),
        "ledger_rows": len(rows),
        "pools": pools_summary,
        "wip": wip,
        "idle_detail": idle_detail,
    }

    written_path: Path | None = None
    if out_dir is not None:
        base = Path(out_dir)
        base.mkdir(parents=True, exist_ok=True)
        written_path = base / f"pool-manifest-{ts:%Y%m%d-%H%M%S}.json"
        written_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    errors = validate_manifest(manifest)
    return written_path, manifest, errors
