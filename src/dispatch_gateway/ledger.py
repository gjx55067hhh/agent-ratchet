"""Append-friendly JSONL dispatch ledger aligned with the A2A Task state machine.

Also tracks:
- `bare-spawns.jsonl`: physical bare-spawn detections/blocks for true denominator accounting.
- `override-events.jsonl`: mechanically verified and rejected override attempts for auditability.
"""

from __future__ import annotations

import hashlib
import json
import statistics
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from dispatch_gateway.config import DEFAULT_PACKS, DEFAULT_WIP_BUCKETS, DEFAULT_WIP_LIMITS
from dispatch_gateway.gates import RatchetGate, check_taskbook_preflight, run_all_open_gates
from dispatch_gateway.models import FMT, GateResult, VALID_POOLS
from dispatch_gateway.router import compute_wip_status


def _now_str(dt: datetime | None = None) -> str:
    return (dt or datetime.now()).strftime(FMT)


class LedgerError(RuntimeError):
    """Raised when a ledger operation violates a hard gate or state invariant."""

    def __init__(self, message: str, errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.errors = errors or [message]


class Ledger:
    """JSONL-backed dispatch ledger with hard gates, bare-spawn tracking, and A2A Task alignment."""

    def __init__(
        self,
        path: Path | str,
        *,
        wip_limits: dict[str, int] | None = None,
        wip_buckets: dict[str, str] | None = None,
        packs: dict[str, dict[str, Any]] | None = None,
        ratchet_gate: RatchetGate | None = None,
    ) -> None:
        self.path = Path(path)
        self.bare_spawns_path = self.path.parent / "bare-spawns.jsonl"
        self.override_events_path = self.path.parent / "override-events.jsonl"
        self.wip_limits = dict(wip_limits if wip_limits is not None else DEFAULT_WIP_LIMITS)
        self.wip_buckets = dict(wip_buckets if wip_buckets is not None else DEFAULT_WIP_BUCKETS)
        self.packs = packs if packs is not None else DEFAULT_PACKS
        self.ratchet_gate = ratchet_gate or RatchetGate()

    def _load_jsonl(self, target: Path) -> list[dict[str, Any]]:
        if not target.exists():
            return []
        rows: list[dict[str, Any]] = []
        for line in target.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
        return rows

    def _append_jsonl(self, target: Path, entry: dict[str, Any]) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def load(self) -> list[dict[str, Any]]:
        return self._load_jsonl(self.path)

    def save(self, rows: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
            encoding="utf-8",
        )

    def load_bare_spawns(self) -> list[dict[str, Any]]:
        return self._load_jsonl(self.bare_spawns_path)

    def record_bare_spawn(
        self,
        caller: str,
        reason: str,
        *,
        blocked: bool = True,
        tool_name: str = "spawn",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Persist a bare-spawn attempt or detection so it penalizes the rolling denominator."""
        entry = {
            "id": f"bare-{uuid.uuid4().hex[:8]}",
            "at": _now_str(now),
            "caller": (caller or "unknown").strip(),
            "tool_name": (tool_name or "spawn").strip(),
            "reason": (reason or "missing dispatch_token").strip(),
            "blocked": bool(blocked),
        }
        self._append_jsonl(self.bare_spawns_path, entry)
        return entry

    def load_override_events(self) -> list[dict[str, Any]]:
        return self._load_jsonl(self.override_events_path)

    def record_override_event(
        self,
        *,
        ok: bool,
        code: str,
        reason: str,
        template_fingerprint: str,
        target_pools: list[str] | tuple[str, ...] = (),
        probed_pools: dict[str, Any] | None = None,
        detail: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Persist a mechanically verified or rejected override attempt."""
        entry = {
            "id": f"ovr-{uuid.uuid4().hex[:8]}",
            "at": _now_str(now),
            "ok": bool(ok),
            "code": code,
            "reason": reason,
            "template_fingerprint": template_fingerprint,
            "target_pools": list(target_pools),
            "probed_pools": dict(probed_pools or {}),
            "detail": detail,
        }
        self._append_jsonl(self.override_events_path, entry)
        return entry

    def true_non_subagent_share(
        self,
        *,
        window: int | None = None,
        extra_bare_spawns: int = 0,
    ) -> dict[str, Any]:
        """Compute non_subagent_count / (ledger_dispatches + bare_spawns)."""
        rows = self.load()
        if window is not None and window > 0:
            window_rows = rows[-window:]
        else:
            window_rows = rows

        persisted_bare = self.load_bare_spawns()
        bare_count = len(persisted_bare) + max(0, int(extra_bare_spawns))
        ledger_count = len(window_rows)
        non_sub = sum(1 for r in window_rows if r.get("pool") and r.get("pool") != "subagent")
        sub = sum(1 for r in window_rows if r.get("pool") == "subagent")
        denom = ledger_count + bare_count

        ledger_only_share = (non_sub / ledger_count) if ledger_count > 0 else 0.0
        true_share = (non_sub / denom) if denom > 0 else 0.0

        return {
            "window": window,
            "ledger_dispatches": ledger_count,
            "bare_spawns": bare_count,
            "denominator": denom,
            "non_subagent_count": non_sub,
            "subagent_count": sub,
            "ledger_only_share": round(ledger_only_share, 4),
            "true_non_subagent_share": round(true_share, 4),
        }

    def find(self, dispatch_id: str, rows: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
        data = rows if rows is not None else self.load()
        for r in data:
            if r.get("id") == dispatch_id:
                return r
        return None

    def wip_status(self) -> dict[str, dict[str, Any]]:
        return compute_wip_status(self.load(), self.wip_limits, self.wip_buckets)

    def open(
        self,
        *,
        title: str,
        pool: str,
        model: str,
        kind: str,
        needs: list[str] | tuple[str, ...] = (),
        taskbook_path: Path | str = "",
        taskbook_text: str | None = None,
        channel: str = "none",
        override_reason: str = "",
        override_verified: bool = False,
        via_gateway: bool = False,
        report_interval_min: int = 10,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Run all hard gates and open a new ledger entry."""
        rows = self.load()
        tb_text = taskbook_text
        if tb_text is None and taskbook_path:
            p = Path(taskbook_path)
            if not p.exists():
                raise LedgerError(f"Taskbook file does not exist: {p}")
            tb_text = p.read_text(encoding="utf-8")

        gate: GateResult = run_all_open_gates(
            pool=pool,
            model=model,
            kind=kind,
            needs=needs,
            channel=channel,
            override_reason=override_reason,
            override_verified=override_verified,
            via_gateway=via_gateway,
            taskbook_text=tb_text,
            ledger_rows=rows,
            bare_spawns=len(self.load_bare_spawns()),
            wip_limits=self.wip_limits,
            wip_buckets=self.wip_buckets,
            packs=self.packs,
            ratchet_gate=self.ratchet_gate,
        )
        if not gate.ok:
            raise LedgerError("; ".join(gate.errors), errors=gate.errors)

        did = f"dsp-{uuid.uuid4().hex[:8]}"
        ts = _now_str(now)
        sha = hashlib.sha256((tb_text or "").encode("utf-8")).hexdigest()
        entry: dict[str, Any] = {
            "id": did,
            "title": title,
            "taskbook": str(taskbook_path),
            "taskbook_sha256": sha,
            "channel": channel,
            "pool": pool,
            "model": model.strip(),
            "kind": kind,
            "needs": ",".join(needs) if isinstance(needs, (list, tuple)) else str(needs),
            "via_gateway": bool(via_gateway),
            "override_reason": override_reason.strip(),
            "override_verified": bool(override_verified),
            "gate_output": "OK",
            "report_interval_min": report_interval_min,
            "worker_id": None,
            "status": "open",
            "a2a": {
                "task_id": did,
                "context_id": title,
                "state": "TASK_STATE_SUBMITTED",
                "artifacts": [],
                "history": [],
            },
            "opened_at": ts,
            "last_report_at": ts,
            "reports": [],
            "amendments": [],
            "closed_at": None,
            "close_evidence": None,
        }
        rows.append(entry)
        self.save(rows)
        return entry

    def bind(self, dispatch_id: str, worker_id: str, now: datetime | None = None) -> dict[str, Any]:
        rows = self.load()
        entry = self.find(dispatch_id, rows)
        if not entry or entry.get("status") != "open":
            raise LedgerError(f"No open dispatch entry found for {dispatch_id}")
        entry["worker_id"] = worker_id
        entry["last_report_at"] = _now_str(now)
        entry.setdefault("a2a", {})["state"] = "TASK_STATE_WORKING"
        self.save(rows)
        return entry

    def report(self, dispatch_id: str, note: str, now: datetime | None = None) -> dict[str, Any]:
        rows = self.load()
        entry = self.find(dispatch_id, rows)
        if not entry or entry.get("status") != "open":
            raise LedgerError(f"No open dispatch entry found for {dispatch_id}")
        ts = _now_str(now)
        entry["last_report_at"] = ts
        entry.setdefault("reports", []).append({"at": ts, "note": note})
        entry.setdefault("a2a", {}).setdefault("history", []).append(
            {"role": "ROLE_AGENT", "parts": [{"text": note}]}
        )
        self.save(rows)
        return entry

    def amend(
        self,
        dispatch_id: str,
        *,
        taskbook_text: str,
        taskbook_path: Path | str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        rows = self.load()
        entry = self.find(dispatch_id, rows)
        if not entry or entry.get("status") != "open":
            raise LedgerError(f"No open dispatch entry found for {dispatch_id}")
        pf = check_taskbook_preflight(taskbook_text)
        if not pf.ok:
            raise LedgerError("; ".join(pf.errors), errors=pf.errors)
        ts = _now_str(now)
        entry.setdefault("amendments", []).append(
            {
                "at": ts,
                "taskbook": str(taskbook_path),
                "sha256": hashlib.sha256(taskbook_text.encode("utf-8")).hexdigest(),
                "gate_output": "OK",
            }
        )
        entry["last_report_at"] = ts
        self.save(rows)
        return entry

    def close(
        self,
        dispatch_id: str,
        evidence: str,
        *,
        actual_model: str | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        rows = self.load()
        entry = self.find(dispatch_id, rows)
        if not entry or entry.get("status") != "open":
            raise LedgerError(f"No open dispatch entry found for {dispatch_id}")
        if not evidence or len(evidence.strip()) < 8:
            raise LedgerError("close requires verifiable evidence (>=8 chars)")
        ts = _now_str(now)
        entry["status"] = "closed"
        entry["closed_at"] = ts
        entry["close_evidence"] = evidence.strip()
        if actual_model:
            entry["model"] = actual_model.strip()
        a2a = entry.setdefault("a2a", {})
        a2a["state"] = "TASK_STATE_COMPLETED"
        a2a.setdefault("artifacts", []).append(
            {"artifact_id": f"{dispatch_id}-final", "parts": [{"text": evidence.strip()}]}
        )
        self.save(rows)
        return entry

    def record(
        self,
        *,
        title: str,
        pool: str,
        model: str,
        kind: str = "research",
        needs: list[str] | tuple[str, ...] = (),
        note: str = "",
        channel: str = "none",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Auto-record synchronous external API/browser calls so non-subagent pools are never undercounted."""
        if pool not in VALID_POOLS or not (model or "").strip():
            raise LedgerError(f"record requires valid pool ({VALID_POOLS}) and non-empty model")
        rows = self.load()
        did = f"dsp-{uuid.uuid4().hex[:8]}"
        ts = _now_str(now)
        entry = {
            "id": did,
            "title": title,
            "taskbook": "",
            "taskbook_sha256": hashlib.sha256(note.encode("utf-8")).hexdigest(),
            "channel": channel,
            "pool": pool,
            "model": model.strip(),
            "kind": kind,
            "needs": ",".join(needs) if isinstance(needs, (list, tuple)) else str(needs),
            "via_gateway": True,
            "override_reason": "",
            "override_verified": False,
            "gate_output": "AUTO-RECORD",
            "report_interval_min": 0,
            "worker_id": f"sync-{pool}",
            "status": "closed",
            "a2a": {
                "task_id": did,
                "context_id": title,
                "state": "TASK_STATE_COMPLETED",
                "artifacts": [{"artifact_id": f"{did}-final", "parts": [{"text": note or "auto-recorded"}]}],
                "history": [],
            },
            "opened_at": ts,
            "last_report_at": ts,
            "reports": [],
            "amendments": [],
            "closed_at": ts,
            "close_evidence": note or "auto-recorded synchronous dispatch",
        }
        rows.append(entry)
        self.save(rows)
        return entry

    def check_silence(self, now: datetime | None = None) -> list[str]:
        """Detect silent or unbound open dispatches exceeding their report interval."""
        ts = now or datetime.now()
        alarms: list[str] = []
        for r in self.load():
            if r.get("status") != "open":
                continue
            last = datetime.strptime(r["last_report_at"], FMT)
            gap_min = (ts - last).total_seconds() / 60.0
            if gap_min > float(r.get("report_interval_min", 10)):
                alarms.append(
                    f"{r['id']} '{r['title']}' silent for {gap_min:.0f}m "
                    f"(limit {r['report_interval_min']}m, worker={r.get('worker_id')})"
                )
            if not r.get("worker_id") and gap_min > 5.0:
                alarms.append(
                    f"{r['id']} '{r['title']}' open for {gap_min:.0f}m without bound worker_id"
                )
        return alarms

    def diff_bare_spawns(self, active_worker_ids: list[str] | set[str]) -> dict[str, list[str]]:
        """Compare live active workers against open ledger entries to detect bare spawns."""
        active = {w.strip() for w in active_worker_ids if w and w.strip()}
        bound = {
            str(r["worker_id"]): str(r["id"])
            for r in self.load()
            if r.get("status") == "open" and r.get("worker_id")
        }
        return {
            "bare_spawns": sorted(active - set(bound.keys())),
            "stale_open": sorted(bound[w] for w in (set(bound.keys()) - active)),
        }

    def audit(self, *, bare_spawns: int = 0) -> dict[str, Any]:
        """Compute pool distribution, bare-spawn denominator audit, and cycle-time telemetry."""
        rows = self.load()
        persisted_bare = self.load_bare_spawns()
        total = len(rows)
        total_bare = max(0, int(bare_spawns)) + len(persisted_bare)
        denominator = total + total_bare

        by_pool: dict[str, int] = {p: 0 for p in VALID_POOLS}
        cycle_times: dict[str, list[float]] = {}
        all_cycles: list[float] = []

        for r in rows:
            p = str(r.get("pool") or "unknown")
            by_pool[p] = by_pool.get(p, 0) + 1
            if r.get("status") == "closed" and r.get("opened_at") and r.get("closed_at"):
                try:
                    t0 = datetime.strptime(r["opened_at"], FMT)
                    t1 = datetime.strptime(r["closed_at"], FMT)
                    dt = max(0.0, (t1 - t0).total_seconds())
                    cycle_times.setdefault(p, []).append(dt)
                    all_cycles.append(dt)
                except ValueError:
                    pass

        subagent_count = by_pool.get("subagent", 0)
        non_subagent_count = sum(v for k, v in by_pool.items() if k != "subagent")
        non_subagent_share = (non_subagent_count / denominator) if denominator > 0 else 0.0
        ledger_only_share = (non_subagent_count / total) if total > 0 else 0.0

        pool_shares = {
            p: (cnt / denominator if denominator > 0 else 0.0)
            for p, cnt in by_pool.items()
            if cnt > 0
        }
        max_pool = max(pool_shares.items(), key=lambda kv: kv[1]) if pool_shares else ("none", 0.0)
        single_pool_fail = denominator > 0 and max_pool[1] > 0.80
        non_subagent_pass = denominator > 0 and non_subagent_share >= 0.50

        verdict = "PASS" if (non_subagent_pass and not single_pool_fail) else "FAIL"
        if denominator == 0:
            verdict = "EMPTY"

        median_by_pool = {
            p: round(statistics.median(vals), 2) for p, vals in cycle_times.items() if vals
        }
        median_overall = round(statistics.median(all_cycles), 2) if all_cycles else 0.0

        overrides = self.load_override_events()
        override_summary = {
            "total": len(overrides),
            "verified": sum(1 for o in overrides if o.get("ok")),
            "rejected": sum(1 for o in overrides if not o.get("ok")),
        }

        return {
            "total_dispatches": total,
            "bare_spawns": total_bare,
            "persisted_bare_spawns": len(persisted_bare),
            "denominator": denominator,
            "by_pool": by_pool,
            "pool_shares": {k: round(v, 4) for k, v in pool_shares.items()},
            "subagent_count": subagent_count,
            "non_subagent_count": non_subagent_count,
            "ledger_only_non_subagent_share": round(ledger_only_share, 4),
            "non_subagent_share": round(non_subagent_share, 4),
            "target_non_subagent_share": 0.50,
            "single_pool_max": {"pool": max_pool[0], "share": round(max_pool[1], 4)},
            "single_pool_over_80pct": single_pool_fail,
            "median_cycle_s": median_overall,
            "median_cycle_by_pool_s": median_by_pool,
            "wip": self.wip_status(),
            "ratchet_gate": self.ratchet_gate.evaluate(rows, bare_spawns=total_bare),
            "overrides": override_summary,
            "verdict": verdict,
        }
