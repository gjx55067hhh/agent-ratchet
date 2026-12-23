"""Equal-weight multi-pool router with anti-gaming weights and LiteLLM/OpenRouter semantics.

Core design:
- Equal-weight scoring across all pools (zero hidden subagent preference).
- Kind reality validation: empty/unknown kinds are hard-rejected (`INVALID_KIND`).
- Dynamic subagent score penalty: scales up as rolling subagent share (including
  bare spawns) approaches/exceeds 40%, preventing subagent from winning ties or
  narrow margins when healthy external pools can handle the task.
- Needs gaming detection: penalizes vague subagent-tilting tags (e.g. `local_context`)
  attached to batch/web/API/code tasks where external pools match.
- Hard constraints: HARD_ONLY (allow-list) and HARD_IGNORE (deny-list).
- Browser pool guard: never selected as a generic fallback.
- Cooldown state persisted to JSON: failed deployments are skipped until expiry.
- Little's Law WIP avoidance: full buckets are automatically skipped during routing.
- Sort modes: auto | price | latency | throughput (least-busy).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from dispatch_gateway.config import DEFAULT_WIP_BUCKETS, DEFAULT_WIP_LIMITS
from dispatch_gateway.models import Deployment, FMT, RouteDecision, VALID_KINDS

ConstraintFn = Callable[[str, list[str]], bool]

VAGUE_SUBAGENT_NEEDS: frozenset[str] = frozenset(
    {"local_context", "local-context", "context-heavy", "synthesis"}
)
EXTERNAL_FIRST_KINDS: frozenset[str] = frozenset(
    {"code", "data", "ops", "frontend", "media", "browser", "audit"}
)
EXTERNAL_SIGNAL_NEEDS: frozenset[str] = frozenset(
    {"cheap-bulk", "web", "batch", "api", "remote-repo", "external-model", "quota-expiring"}
)

HARD_ONLY: list[tuple[ConstraintFn, set[str], str]] = [
    (
        lambda k, n: "logged-in-browser" in n,
        {"browser"},
        "Authenticated browser operations are restricted to the browser pool",
    ),
    (
        lambda k, n: "remote-repo" in n or "remote-env" in n or "local-hardware" in n,
        {"remote", "worktree"},
        "Remote repository/environment/hardware tasks require remote or worktree pool",
    ),
]

HARD_IGNORE: list[tuple[ConstraintFn, set[str], str]] = [
    (
        lambda k, n: k == "audit" or "independent" in n,
        {"subagent"},
        "Independent audits require cross-vendor/external pools; host subagent is excluded",
    ),
]


def wip_bucket_for(pool: str, wip_buckets: dict[str, str] | None = None) -> str:
    buckets = wip_buckets if wip_buckets is not None else DEFAULT_WIP_BUCKETS
    return buckets.get(pool, pool)


def compute_wip_status(
    ledger_rows: list[dict[str, Any]],
    wip_limits: dict[str, int] | None = None,
    wip_buckets: dict[str, str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Compute Little's Law in-flight WIP counts per capacity bucket."""
    limits = wip_limits if wip_limits is not None else DEFAULT_WIP_LIMITS
    out: dict[str, dict[str, Any]] = {
        bucket: {"open": 0, "limit": limit, "full": False, "ids": []}
        for bucket, limit in limits.items()
    }
    for row in ledger_rows:
        if row.get("status") != "open":
            continue
        bucket = wip_bucket_for(str(row.get("pool") or ""), wip_buckets)
        if bucket in out:
            out[bucket]["open"] += 1
            out[bucket]["ids"].append(row.get("id"))
    for info in out.values():
        info["full"] = info["open"] >= info["limit"]
    return out


def compute_rolling_subagent_share(
    ledger_rows: list[dict[str, Any]],
    *,
    window: int = 20,
    bare_spawns: int = 0,
) -> tuple[float, int, int]:
    """Return (subagent_share, subagent_plus_bare, denominator) over the rolling window."""
    recent = [r for r in ledger_rows if r.get("pool")][-window:] if window > 0 else list(ledger_rows)
    bare = max(0, int(bare_spawns))
    denom = len(recent) + bare
    if denom == 0:
        return 0.0, 0, 0
    sub_count = sum(1 for r in recent if r.get("pool") == "subagent") + bare
    return sub_count / denom, sub_count, denom


class Router:
    """Multi-pool deployment router with anti-gaming weights, cooldowns, and WIP awareness."""

    def __init__(
        self,
        deployments: list[Deployment],
        wip_limits: dict[str, int] | None = None,
        wip_buckets: dict[str, str] | None = None,
        state_path: Path | str | None = None,
        *,
        penalty_window: int = 20,
        penalty_threshold: float = 0.40,
    ) -> None:
        self.deployments = list(deployments)
        self.wip_limits = dict(wip_limits if wip_limits is not None else DEFAULT_WIP_LIMITS)
        self.wip_buckets = dict(wip_buckets if wip_buckets is not None else DEFAULT_WIP_BUCKETS)
        self.state_path = Path(state_path) if state_path else None
        self.penalty_window = max(1, int(penalty_window))
        self.penalty_threshold = float(penalty_threshold)

    def load_state(self) -> dict[str, Any]:
        if not self.state_path or not self.state_path.exists():
            return {"cooldowns": {}, "stats": {}}
        try:
            return json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            return {"cooldowns": {}, "stats": {}}

    def save_state(self, state: dict[str, Any]) -> None:
        if not self.state_path:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def record_cooldown(
        self,
        deployment: Deployment | str,
        seconds: int = 300,
        now: datetime | None = None,
    ) -> str:
        """Mark a failed deployment in cooldown for the given number of seconds."""
        key = deployment.key if isinstance(deployment, Deployment) else str(deployment)
        state = self.load_state()
        base = now or datetime.now()
        until = (base + timedelta(seconds=seconds)).strftime(FMT)
        state.setdefault("cooldowns", {})[key] = until
        self.save_state(state)
        return until

    def clear_cooldown(self, deployment: Deployment | str) -> None:
        key = deployment.key if isinstance(deployment, Deployment) else str(deployment)
        state = self.load_state()
        if key in (state.get("cooldowns") or {}):
            del state["cooldowns"][key]
            self.save_state(state)

    def route(
        self,
        kind: str,
        needs: list[str] | tuple[str, ...] | None = None,
        *,
        sort: str = "auto",
        pool: str = "auto",
        model: str = "",
        ledger_rows: list[dict[str, Any]] | None = None,
        bare_spawns: int = 0,
        state: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> RouteDecision:
        """Select primary deployment and cross-pool-first fallback chain."""
        needs_list = [n.strip() for n in (needs or []) if n and n.strip()]
        rows = list(ledger_rows or [])
        st = state if state is not None else self.load_state()
        ts = now or datetime.now()
        wip = compute_wip_status(rows, self.wip_limits, self.wip_buckets)

        # Kind reality validation: reject empty/unknown kinds immediately
        if not kind or kind not in VALID_KINDS:
            return RouteDecision(
                ok=False,
                kind=str(kind or ""),
                needs=needs_list,
                sort=sort,
                excluded=[],
                wip=wip,
                why=f"INVALID_KIND: kind must be one of {VALID_KINDS} (got {kind!r})",
            )

        open_counts: dict[str, int] = {}
        for r in rows:
            if r.get("status") == "open" and r.get("pool"):
                p = str(r["pool"])
                open_counts[p] = open_counts.get(p, 0) + 1

        sub_share, _, denom = compute_rolling_subagent_share(
            rows, window=self.penalty_window, bare_spawns=bare_spawns
        )
        needs_lower = {n.lower() for n in needs_list}
        has_vague_subagent_need = bool(needs_lower & VAGUE_SUBAGENT_NEEDS)
        has_external_signal = (kind in EXTERNAL_FIRST_KINDS) or bool(needs_lower & EXTERNAL_SIGNAL_NEEDS)
        needs_gaming_suspected = has_vague_subagent_need and has_external_signal

        excluded: list[dict[str, str]] = []
        raw_eligible: list[tuple[Deployment, int, int, list[str]]] = []

        for dep in self.deployments:
            why: str | None = None
            if pool != "auto" and dep.pool != pool:
                why = f"Filtered by explicit pool={pool}"
            elif model and dep.model != model:
                why = f"Filtered by explicit model={model}"

            if not why:
                for cond, allowed, reason in HARD_ONLY:
                    if cond(kind, needs_list) and dep.pool not in allowed:
                        why = reason
                        break

            if not why:
                for cond, banned, reason in HARD_IGNORE:
                    if cond(kind, needs_list) and dep.pool in banned:
                        why = reason
                        break

            if (
                not why
                and dep.pool == "browser"
                and "logged-in-browser" not in needs_list
                and kind != "browser"
            ):
                why = "Browser pool only handles authenticated/browser tasks, never generic fallback"

            until = (st.get("cooldowns") or {}).get(dep.key)
            if not why and until:
                try:
                    if datetime.strptime(until, FMT) > ts:
                        why = f"In cooldown until {until} (recent failure)"
                except ValueError:
                    pass

            bucket = wip_bucket_for(dep.pool, self.wip_buckets)
            if not why and bucket in wip and wip[bucket]["full"]:
                why = (
                    f"Little's Law WIP cap reached for bucket '{bucket}' "
                    f"({wip[bucket]['open']}/{wip[bucket]['limit']}); collect/close first"
                )

            if why:
                excluded.append({"dep": dep.key, "why": why})
                continue

            kind_pts = dep.kinds.get(kind, 0) * 2
            need_hits = [n for n in needs_list if n in dep.caps]
            base_score = kind_pts + len(need_hits) * 3

            if sort == "price":
                base_score += (2 - dep.cost) * 2
            elif sort == "latency":
                base_score += max(0, 4 - dep.latency_s // 60)
            elif sort == "throughput":
                base_score += max(0, 3 - open_counts.get(dep.pool, 0))
            else:
                base_score += (2 - dep.cost) * 1
                base_score -= min(2, open_counts.get(dep.pool, 0))

            raw_eligible.append((dep, base_score, kind_pts, need_hits))

        has_healthy_external = any(
            d.pool != "subagent" and sc > 0 for d, sc, _, _ in raw_eligible
        )

        # Compute dynamic subagent penalty once rolling subagent share >= threshold (default 40%)
        dynamic_sub_penalty = 0
        if denom >= 2 and sub_share >= self.penalty_threshold and has_healthy_external and pool == "auto":
            dynamic_sub_penalty = max(2, int(round((sub_share - 0.35) * 20)))

        scores: dict[str, dict[str, Any]] = {}
        candidates: list[tuple[Deployment, int]] = []

        for dep, base_score, kind_pts, need_hits in raw_eligible:
            score = base_score
            sub_pen = 0
            gaming_pen = 0

            if dep.pool == "subagent" and pool == "auto" and has_healthy_external:
                if dynamic_sub_penalty > 0:
                    sub_pen = dynamic_sub_penalty
                    score -= sub_pen
                if needs_gaming_suspected:
                    # Strip bonus gained from vague subagent-tilting needs + apply anti-gaming penalty
                    vague_hits = [n for n in need_hits if n.lower() in VAGUE_SUBAGENT_NEEDS]
                    gaming_pen = len(vague_hits) * 3 + 4
                    score -= gaming_pen

            if score <= 0 and pool == "auto" and not (dep.pool == "subagent" and not has_healthy_external):
                if dep.pool == "subagent" and (sub_pen > 0 or gaming_pen > 0) and has_healthy_external:
                    excluded.append(
                        {
                            "dep": dep.key,
                            "why": (
                                f"Penalized to {score} (dynamic_penalty=-{sub_pen}, "
                                f"needs_gaming_penalty=-{gaming_pen}, rolling_subagent_share={sub_share:.2f})"
                            ),
                        }
                    )
                    continue
                if base_score <= 0:
                    excluded.append({"dep": dep.key, "why": f"Score {score} <= 0 (poor task fit)"})
                    continue

            scores[dep.key] = {
                "score": score,
                "base_score": base_score,
                "kind_pts": kind_pts,
                "need_hits": need_hits,
                "order": dep.order,
                "cost": dep.cost,
                "latency_s": dep.latency_s,
                "open_in_pool": open_counts.get(dep.pool, 0),
                "dynamic_subagent_penalty": sub_pen,
                "needs_gaming_penalty": gaming_pen,
                "rolling_subagent_share": round(sub_share, 4),
            }
            candidates.append((dep, score))

        if not candidates:
            return RouteDecision(
                ok=False,
                kind=kind,
                needs=needs_list,
                sort=sort,
                excluded=excluded,
                wip=wip,
                why="No eligible deployments remain after hard constraints, cooldowns, and WIP caps",
            )

        # When rolling subagent share >= threshold, break ties in favor of external pools first
        prefer_external = denom >= 2 and sub_share >= self.penalty_threshold and pool == "auto"
        candidates.sort(
            key=lambda pair: (
                pair[0].order,
                -pair[1],
                1 if (prefer_external and pair[0].pool == "subagent") else 0,
                pair[0].latency_s,
            )
        )
        primary_dep, primary_score = candidates[0]

        rest = [
            (d, sc)
            for d, sc in candidates[1:]
            if sc > 0 and (d.pool != "browser" or "logged-in-browser" in needs_list)
        ]
        cross_pool = [d for d, _ in rest if d.pool != primary_dep.pool]
        same_pool = [d for d, _ in rest if d.pool == primary_dep.pool]
        fallbacks = (cross_pool + same_pool)[:4]

        primary_dict = {**primary_dep.to_dict(), "key": primary_dep.key, "score": primary_score}
        fallback_dicts = [{**d.to_dict(), "key": d.key, "score": scores[d.key]["score"]} for d in fallbacks]

        return RouteDecision(
            ok=True,
            kind=kind,
            needs=needs_list,
            sort=sort,
            primary=primary_dict,
            fallbacks=fallback_dicts,
            scores=scores,
            excluded=excluded,
            wip=wip,
        )
