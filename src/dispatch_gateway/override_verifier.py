"""Mechanical verification of override failure reasons & template-reuse blocking.

Solves Gap #3 (Unverified / Templated Override Excuses):
In field retests, agents pasted the same stale outage excuse all day to bypass
gates without any proof that external pools were down. OverrideVerifier enforces:
1. Stale-reason rejection (past dates, expired windows, or 'unverified' after closed runs).
2. Template-dedup rejection (canonical fingerprint reused > max_template_reuse in 24h).
3. Mechanical outage proof: requires EITHER a recent timestamped cooldown/failure
   receipt within TTL (default 900s) OR a live `pool.health()` probe confirming the
   target external pool(s) are actually unhealthy. If the pool probes healthy, the
   override is hard-rejected with `OVERRIDE_POOL_ACTUALLY_HEALTHY`.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, TYPE_CHECKING

from dispatch_gateway.models import FMT, VALID_POOLS
from dispatch_gateway.pools.base import PoolAdapter
from dispatch_gateway.pools.mock import MockPoolAdapter, MockPoolDisabledError, is_mock_allowed

if TYPE_CHECKING:
    from dispatch_gateway.ledger import Ledger
    from dispatch_gateway.router import Router

DATE_RE = re.compile(r"\b(20\d{2})[-/](\d{1,2})[-/](\d{1,2})\b")
STALE_WORD_RE = re.compile(r"(?:\byesterday\b|\blast\s+week\b|昨天|上周|前天)", re.IGNORECASE)
POOL_MENTION_RE = re.compile(r"\b(api|remote|worktree|browser|peer)\b", re.IGNORECASE)
STRIP_DYNAMIC_RE = re.compile(
    r"(?:20\d{2}[-/]\d{1,2}[-/]\d{1,2}|\b\d{1,2}:\d{2}(?::\d{2})?\b|"
    r"\b(?:dsp|task|req|err)[-_][a-z0-9]+\b|\b\d+(?:\.\d+)?(?:ms|s|m|h|%)?\b|[^a-z\u4e00-\u9fff\s]+)",
    re.IGNORECASE,
)


def normalize_override_reason(reason: str) -> str:
    """Strip digits, dates, timestamps, IDs, and punctuation to expose template reuse."""
    lowered = (reason or "").strip().lower()
    cleaned = STRIP_DYNAMIC_RE.sub(" ", lowered)
    return " ".join(cleaned.split())


def compute_template_fingerprint(reason: str) -> str:
    """Compute a stable canonical fingerprint for an override reason template."""
    norm = normalize_override_reason(reason)
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]
    return f"tpl-{digest}"


def detect_stale_reason(reason: str, now: datetime) -> str | None:
    """Return an error string if the reason references a past date or expired window."""
    text = (reason or "").strip()
    if STALE_WORD_RE.search(text):
        return "OVERRIDE_STALE_REASON: override references a past time window (yesterday/last week)"
    for m in DATE_RE.finditer(text):
        try:
            ref_date = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3))).date()
        except ValueError:
            continue
        if ref_date < now.date():
            return (
                f"OVERRIDE_STALE_REASON: override references past date {ref_date.isoformat()} "
                f"(today is {now.date().isoformat()})"
            )
    return None


@dataclass
class OverrideVerificationResult:
    """Structured outcome of mechanically verifying an override reason."""

    ok: bool
    code: str
    detail: str
    reason: str
    template_fingerprint: str
    template_reuse_count: int = 0
    target_pools: list[str] = field(default_factory=list)
    probed_pools: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "code": self.code,
            "detail": self.detail,
            "reason": self.reason,
            "template_fingerprint": self.template_fingerprint,
            "template_reuse_count": self.template_reuse_count,
            "target_pools": list(self.target_pools),
            "probed_pools": dict(self.probed_pools),
        }


class OverrideVerifier:
    """Mechanically verifies outage overrides against cooldown receipts and live pool probes."""

    def __init__(
        self,
        *,
        ledger: Ledger,
        router: Router | None = None,
        pool_adapters: dict[str, PoolAdapter] | None = None,
        cooldown_receipt_ttl_s: int = 900,
        max_template_reuse: int = 2,
        reuse_window_h: int = 24,
        allow_mock: bool | None = None,
    ) -> None:
        self.ledger = ledger
        self.router = router
        self.pool_adapters = dict(pool_adapters or {})
        self.cooldown_receipt_ttl_s = max(1, int(cooldown_receipt_ttl_s))
        self.max_template_reuse = max(1, int(max_template_reuse))
        self.reuse_window_h = max(1, int(reuse_window_h))
        self.allow_mock = is_mock_allowed(allow_mock)

    def _infer_target_pools(
        self,
        reason: str,
        target_pools: list[str] | tuple[str, ...] | None,
        kind: str,
    ) -> list[str]:
        if target_pools:
            cleaned = [p for p in target_pools if p in VALID_POOLS and p != "subagent"]
            if cleaned:
                return cleaned
        mentioned = sorted({m.group(1).lower() for m in POOL_MENTION_RE.finditer(reason or "")})
        if mentioned:
            return mentioned
        if kind in ("code", "frontend", "design", "ops"):
            return ["remote", "worktree"]
        if kind == "browser":
            return ["browser"]
        return ["api", "remote"]

    def _has_recent_cooldown_receipt(self, pool: str, now: datetime) -> tuple[bool, str]:
        if self.router is not None:
            state = self.router.load_state()
            cooldowns = state.get("cooldowns") or {}
            for dep_key, until_str in cooldowns.items():
                if not str(dep_key).startswith(f"{pool}/"):
                    continue
                try:
                    until_dt = datetime.strptime(str(until_str), FMT)
                except ValueError:
                    continue
                # Active cooldown within TTL
                if until_dt > now:
                    return True, f"router cooldown receipt for {dep_key} until {until_str}"

        cutoff = now - timedelta(seconds=self.cooldown_receipt_ttl_s)
        for row in reversed(self.ledger.load()):
            if row.get("pool") != pool:
                continue
            ev = str(row.get("close_evidence") or "").lower()
            if "fallback triggered" not in ev and "failed" not in ev and "timeout" not in ev:
                continue
            ts_str = row.get("closed_at") or row.get("opened_at") or ""
            try:
                ts_dt = datetime.strptime(str(ts_str), FMT)
            except ValueError:
                continue
            if ts_dt >= cutoff:
                return True, f"ledger failure receipt {row.get('id')} at {ts_str}"

        for ev in reversed(self.ledger.load_override_events()):
            if ev.get("code") != "OK_LIVE_PROBE_FAILED":
                continue
            if pool not in (ev.get("target_pools") or []):
                continue
            at_str = str(ev.get("at") or "")
            try:
                at_dt = datetime.strptime(at_str, FMT)
            except ValueError:
                continue
            if at_dt >= cutoff:
                return True, f"live-probe failure receipt for {pool} at {at_str}"

        return False, "no recent cooldown or failure receipt"

    def _probe_pool(self, pool: str) -> dict[str, Any]:
        adapter = self.pool_adapters.get(pool)
        if adapter is None:
            if not self.allow_mock:
                raise MockPoolDisabledError(
                    f"No real PoolAdapter configured for pool '{pool}' and MockPoolAdapter is disabled "
                    f"in production mode. Register a real adapter or opt in via allow_mock=True / "
                    f"DISPATCH_GATEWAY_ALLOW_MOCK=1."
                )
            adapter = MockPoolAdapter(pool, allow_mock=True)
        try:
            health = adapter.health()
            return {
                "healthy": bool(health.healthy),
                "detail": health.detail,
                "free_memory_gb": health.free_memory_gb,
                "active_workers": health.active_workers,
            }
        except Exception as exc:
            return {
                "healthy": False,
                "detail": f"health probe raised exception: {exc}",
            }

    def verify(
        self,
        *,
        reason: str,
        target_pools: list[str] | tuple[str, ...] | None = None,
        kind: str = "",
        now: datetime | None = None,
        record: bool = True,
    ) -> OverrideVerificationResult:
        """Mechanically verify an override reason and record the audit event in the ledger."""
        ts = now or datetime.now()
        clean_reason = (reason or "").strip()
        fp = compute_template_fingerprint(clean_reason)
        pools = self._infer_target_pools(clean_reason, target_pools, kind)

        def _finish(
            ok: bool,
            code: str,
            detail: str,
            reuse_count: int = 0,
            probed: dict[str, dict[str, Any]] | None = None,
        ) -> OverrideVerificationResult:
            res = OverrideVerificationResult(
                ok=ok,
                code=code,
                detail=detail,
                reason=clean_reason,
                template_fingerprint=fp,
                template_reuse_count=reuse_count,
                target_pools=pools,
                probed_pools=probed or {},
            )
            if record:
                self.ledger.record_override_event(
                    ok=ok,
                    code=code,
                    reason=clean_reason,
                    template_fingerprint=fp,
                    target_pools=pools,
                    probed_pools=res.probed_pools,
                    detail=detail,
                    now=ts,
                )
            return res

        if len(clean_reason) < 12:
            return _finish(
                False,
                "OVERRIDE_MISSING_REASON",
                "Override reason must be at least 12 characters describing a concrete pool outage",
            )

        # 1. Stale reason check
        stale_err = detect_stale_reason(clean_reason, ts)
        if stale_err:
            return _finish(False, "OVERRIDE_STALE_REASON", stale_err)

        lower = clean_reason.lower()
        if ("unverified" in lower or "未验证" in clean_reason) and any(
            r.get("pool") in ("remote", "worktree", "api", "peer") and r.get("status") == "closed"
            for r in self.ledger.load()
        ):
            return _finish(
                False,
                "OVERRIDE_STALE_REASON",
                "OVERRIDE_STALE_REASON: ledger already has closed external-pool runs proving channels work",
            )

        # 2. Template-dedup check over trailing 24h window
        window_start = ts - timedelta(hours=self.reuse_window_h)
        prior_same_template = 0
        for ev in self.ledger.load_override_events():
            if ev.get("template_fingerprint") != fp:
                continue
            at_str = str(ev.get("at") or "")
            try:
                at_dt = datetime.strptime(at_str, FMT)
            except ValueError:
                continue
            if at_dt >= window_start and ev.get("ok") is True:
                prior_same_template += 1

        if prior_same_template >= self.max_template_reuse:
            return _finish(
                False,
                "OVERRIDE_TEMPLATE_REUSE_BLOCKED",
                f"OVERRIDE_TEMPLATE_REUSE_BLOCKED: override template {fp} already used "
                f"{prior_same_template} times in the last {self.reuse_window_h}h "
                f"(max={self.max_template_reuse}); templated excuses cannot be reused as a permanent pass",
                reuse_count=prior_same_template,
            )

        # 3. Mechanical outage verification: cooldown receipt OR live health() probe
        probed: dict[str, dict[str, Any]] = {}
        receipt_hits: list[str] = []
        unhealthy_pools: list[str] = []
        healthy_pools: list[str] = []

        for pool in pools:
            has_receipt, receipt_detail = self._has_recent_cooldown_receipt(pool, ts)
            if has_receipt:
                probed[pool] = {
                    "healthy": False,
                    "detail": "skipped live probe (active cooldown/failure receipt within TTL)",
                    "probe_skipped": True,
                    "cooldown_receipt": True,
                    "receipt_detail": receipt_detail,
                }
                receipt_hits.append(f"{pool}: {receipt_detail}")
                continue
            try:
                probe = self._probe_pool(pool)
            except MockPoolDisabledError as exc:
                return _finish(
                    False,
                    "OVERRIDE_NO_ADAPTER_CONFIGURED",
                    str(exc),
                    reuse_count=prior_same_template,
                    probed=probed,
                )
            probe["cooldown_receipt"] = False
            probe["receipt_detail"] = receipt_detail
            probed[pool] = probe
            if not probe["healthy"]:
                unhealthy_pools.append(pool)
            else:
                healthy_pools.append(pool)

        if receipt_hits:
            return _finish(
                True,
                "OK_COOLDOWN_RECEIPT",
                f"Override verified via recent cooldown/failure receipt ({'; '.join(receipt_hits)})",
                reuse_count=prior_same_template,
                probed=probed,
            )

        if unhealthy_pools and not healthy_pools:
            if self.router is not None:
                for pool in unhealthy_pools:
                    self.router.record_cooldown(
                        f"{pool}/live-probe",
                        seconds=self.cooldown_receipt_ttl_s,
                        now=ts,
                    )
            return _finish(
                True,
                "OK_LIVE_PROBE_FAILED",
                f"Override verified via live health() probe: target pool(s) {unhealthy_pools} are unhealthy",
                reuse_count=prior_same_template,
                probed=probed,
            )

        return _finish(
            False,
            "OVERRIDE_POOL_ACTUALLY_HEALTHY",
            f"OVERRIDE_POOL_ACTUALLY_HEALTHY: live health() probe confirmed external pool(s) "
            f"{healthy_pools} are healthy with no active cooldown receipt; route to {healthy_pools[0]} instead",
            reuse_count=prior_same_template,
            probed=probed,
        )
