"""Hard gates, 50% RatchetGate, taskbook preflight, pack_gate, and taskbook scaffolding.

Every gate here encodes a real operational failure mode observed in production:
1. Invalid/empty kind gate (blocks manual bypasses that skip routing).
2. Manual subagent >=12-char blocker gate (reverses friction order).
3. Independent audit subagent block (prevents same-vendor self-auditing).
4. Five-consecutive-subagent gate (prevents silent drift back to single-pool).
5. 50% RatchetGate (hard-rejects new subagent dispatches whenever true non-subagent
   share — including bare spawns — drops below threshold without a mechanically verified override).
6. Stale "unverified" override gate (blocks expired template excuses once remote/worktree has a closed run).
7. Little's Law WIP cap gate (rejects new dispatches when bucket open >= limit).
8. Taskbook preflight + pack_gate (enforces 4-element completeness, verifiable done criteria,
   concrete targets, no unfilled placeholders, and domain pack attachment across 10 task kinds).
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any

from dispatch_gateway.config import DEFAULT_PACKS, DEFAULT_WIP_BUCKETS, DEFAULT_WIP_LIMITS
from dispatch_gateway.models import GateResult, VALID_KINDS, VALID_POOLS
from dispatch_gateway.router import compute_wip_status, wip_bucket_for

PLACEHOLDER_RE = re.compile(r"(?:（填写）|\(TBD\)|\bTBD\b|\bTODO\b|\[FILL IN\]|<FILL_ME>)", re.IGNORECASE)
UNREADY_RE = re.compile(
    r"(?:对象缺失|细节待补|待补齐|未填|对象未定|目标未定|判据待|附件待补|"
    r"missing target|details pending|criteria pending|not ready to dispatch)",
    re.IGNORECASE,
)
OBJECT_RE = re.compile(
    r"(?:~|/)[\w./-]+|\w+\.(?:py|md|json|txt|html|sh|ya?ml|toml|ts|tsx|js)|"
    r"`[^`]{2,}`|「[^」]{2,}」|\"[^\"]{3,}\"|\bhttps?://\S+|\b(?:repo|module|service|table|endpoint)[-_][\w-]+",
    re.IGNORECASE,
)
VERIFIABLE_RE = re.compile(
    r"(?:exit\s*0|pass(?:es|ed)?|pytest|test|verif|check|report|output|json|html|diff|commit|sha|"
    r"log|screenshot|url|count|audit|通过|齐全|落盘|验证|自检|实测|存在|一致|清单|对账|截图|日志)",
    re.IGNORECASE,
)
LOCAL_PATH_RE = re.compile(r"(?:~/workspace|/home/[^\s,;)）]+)[^\s,;)）]*")

FRONTEND_EVASION_RE = re.compile(
    r"(?:前端页面|网页界面|frontend\s+ui|react\s+component|landing\s+page|css\s+layout)",
    re.IGNORECASE,
)


class RatchetGate:
    """Hard-rejects new subagent dispatches whenever true non-subagent share is below threshold."""

    def __init__(
        self,
        *,
        min_non_subagent_share: float = 0.50,
        ratchet_window: int = 20,
        min_samples: int = 4,
    ) -> None:
        self.min_non_subagent_share = float(min_non_subagent_share)
        self.ratchet_window = max(1, int(ratchet_window))
        self.min_samples = max(1, int(min_samples))

    def evaluate(
        self,
        ledger_rows: list[dict[str, Any]],
        *,
        bare_spawns: int = 0,
    ) -> dict[str, Any]:
        window_rows = [r for r in ledger_rows if r.get("pool")][-self.ratchet_window :]
        bare = max(0, int(bare_spawns))
        denom = len(window_rows) + bare
        non_sub = sum(1 for r in window_rows if r.get("pool") != "subagent")
        share = (non_sub / denom) if denom > 0 else 1.0
        active = denom >= self.min_samples and share < self.min_non_subagent_share
        return {
            "active": active,
            "non_subagent_count": non_sub,
            "ledger_window_count": len(window_rows),
            "bare_spawns": bare,
            "denominator": denom,
            "true_non_subagent_share": round(share, 4),
            "min_non_subagent_share": self.min_non_subagent_share,
            "min_samples": self.min_samples,
        }

    def check(
        self,
        *,
        pool: str,
        ledger_rows: list[dict[str, Any]],
        bare_spawns: int = 0,
        override_verified: bool = False,
    ) -> GateResult:
        if pool != "subagent":
            return GateResult(ok=True)
        status = self.evaluate(ledger_rows, bare_spawns=bare_spawns)
        if status["active"] and not override_verified:
            pct = status["true_non_subagent_share"] * 100.0
            target = self.min_non_subagent_share * 100.0
            return GateResult(
                ok=False,
                errors=[
                    f"RATCHET_GATE_BLOCKED: true non-subagent share is {pct:.1f}% "
                    f"({status['non_subagent_count']}/{status['denominator']}, bare_spawns={status['bare_spawns']}) "
                    f"< {target:.0f}% threshold; route to an external pool or supply a mechanically verified override"
                ],
            )
        return GateResult(ok=True)


def _extract_section(text: str, headers: tuple[str, ...]) -> str:
    lines = text.splitlines()
    capture = False
    buf: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("#"):
            title = stripped.lstrip("#").strip().lower()
            if any(h.lower() in title for h in headers):
                capture = True
                continue
            elif capture:
                break
        elif capture:
            buf.append(line)
    return "\n".join(buf).strip()


def render_pack(
    kind: str,
    needs: list[str] | tuple[str, ...] = (),
    packs: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Render a domain-specific pack section for automatic taskbook assembly."""
    catalog = packs if packs is not None else DEFAULT_PACKS
    spec = catalog.get(kind)
    if not spec:
        return ""
    markers = " | ".join(spec.get("required_markers", [f"PACK:{kind}"]))
    checklist_lines = "\n".join(f"- [ ] {item}" for item in spec.get("checklist", []))
    needs_str = ", ".join(needs) if needs else "none"
    return (
        f"\n## Domain Pack ({spec['title']})\n"
        f"- Markers: `{markers}`\n"
        f"- Recommended Pool: `{spec.get('recommended_pool', 'auto')}`\n"
        f"- Needs: `{needs_str}`\n"
        f"- Checklist:\n{checklist_lines}\n"
    )


def map_paths_for_pool(text: str, pool: str, stage_ref: str) -> str:
    """Map host-local paths to remote stage artifact references for remote/worktree pools."""
    if pool not in ("remote", "worktree"):
        return text
    return LOCAL_PATH_RE.sub(f"[host-path mapped -> write UTF-8 stage artifact: {stage_ref}]", text)


def make_taskbook(
    *,
    title: str,
    prompt: str,
    kind: str,
    pool: str,
    needs: list[str] | tuple[str, ...] = (),
    out_path: str = "",
    out_dir: Path | str | None = None,
    packs: dict[str, dict[str, Any]] | None = None,
) -> tuple[Path, str, str]:
    """Generate a gate-compliant markdown taskbook and return (path, content, stage_ref)."""
    slug = re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-").lower()[:40] or "task"
    uid = uuid.uuid4().hex[:6]
    stage_ref = f"{slug}-{uid}-stage.md"
    is_remote = pool in ("remote", "worktree")
    mapped_prompt = map_paths_for_pool(prompt, pool, stage_ref)
    target_artifact = stage_ref if is_remote else (out_path or f"artifacts/{slug}-{uid}.md")

    if is_remote:
        goal = (
            f"{mapped_prompt}\n"
            f"Write final UTF-8 deliverable to stage file `{stage_ref}` for gateway collect; "
            f"do not write host-local paths."
        )
        done = (
            f"Stage artifact `{stage_ref}` exists, is valid UTF-8, contains full verification "
            f"output, and command exits with exit 0."
        )
        output = f"UTF-8 stage report `{stage_ref}` + verification logs"
    else:
        goal = f"{prompt}\nPersist verified deliverable to `{target_artifact}`."
        done = (
            f"Artifact `{target_artifact}` exists, passes verification checks, "
            f"and reports exit 0 with reproducible evidence."
        )
        output = f"Report/artifact at `{target_artifact}`"

    boundaries = (
        f"Kind=`{kind}`, Pool=`{pool}`. Scope strictly to this taskbook; "
        f"do not modify unrelated files, secrets, or production configs."
    )
    pack_block = render_pack(kind, needs, packs=packs)

    content = (
        f"# Taskbook: {title}\n\n"
        f"## Goal\n{goal}\n\n"
        f"## Done Criteria\n{done}\n\n"
        f"## Output\n{output}\n\n"
        f"## Boundaries\n{boundaries}\n"
        f"{pack_block}"
    )

    if out_dir is not None:
        base = Path(out_dir)
        base.mkdir(parents=True, exist_ok=True)
        book_path = base / f"{slug}-{uid}-brief.md"
        book_path.write_text(content, encoding="utf-8")
    else:
        book_path = Path(f"{slug}-{uid}-brief.md")

    return book_path, content, stage_ref


def check_taskbook_preflight(text: str) -> GateResult:
    """Validate 4-element taskbook structure, concrete objects, and verifiable done criteria."""
    errors: list[str] = []
    if not text or len(text.strip()) < 60:
        return GateResult(ok=False, errors=["Taskbook is empty or too short (<60 chars)"])

    if PLACEHOLDER_RE.search(text):
        errors.append("Taskbook contains unfilled placeholder markers (TBD/TODO/（填写）)")

    if UNREADY_RE.search(text):
        errors.append("Taskbook self-reports missing details or unready state")

    goal = _extract_section(text, ("goal", "目标"))
    done = _extract_section(text, ("done", "criteria", "结束", "验收"))
    output = _extract_section(text, ("output", "deliverable", "产出"))
    boundaries = _extract_section(text, ("boundar", "scope", "边界"))

    if not goal:
        errors.append("Missing required section: Goal / 目标")
    elif not OBJECT_RE.search(goal):
        errors.append("Goal section lacks a concrete target object (path, file, repo, URL, or quoted identifier)")

    if not done:
        errors.append("Missing required section: Done Criteria / 结束")
    elif not VERIFIABLE_RE.search(done):
        errors.append("Done Criteria lacks verifiable evidence markers (exit 0, test, artifact, log, etc.)")

    if not output:
        errors.append("Missing required section: Output / 产出")
    if not boundaries:
        errors.append("Missing required section: Boundaries / 边界")

    return GateResult(ok=not errors, errors=errors)


def check_pack_gate(
    text: str,
    kind: str,
    packs: dict[str, dict[str, Any]] | None = None,
) -> GateResult:
    """Verify domain pack markers are attached and block cross-kind pack evasion."""
    errors: list[str] = []
    catalog = packs if packs is not None else DEFAULT_PACKS
    spec = catalog.get(kind)
    if not spec:
        return GateResult(ok=True)

    lower = text.lower()
    for marker in spec.get("required_markers", []):
        if marker.lower() not in lower:
            errors.append(
                f"pack_gate: taskbook for kind='{kind}' is missing required pack marker '{marker}'"
            )

    if kind == "code":
        goal = _extract_section(text, ("goal", "目标"))
        if FRONTEND_EVASION_RE.search(goal) and "pack:frontend" not in lower:
            errors.append(
                "pack_gate: code taskbook targets frontend UI work without attaching PACK:frontend"
            )

    return GateResult(ok=not errors, errors=errors)


def run_all_open_gates(
    *,
    pool: str,
    model: str,
    kind: str,
    needs: list[str] | tuple[str, ...] = (),
    channel: str = "none",
    override_reason: str = "",
    override_verified: bool = False,
    via_gateway: bool = False,
    taskbook_text: str | None = None,
    ledger_rows: list[dict[str, Any]] | None = None,
    bare_spawns: int = 0,
    wip_limits: dict[str, int] | None = None,
    wip_buckets: dict[str, str] | None = None,
    packs: dict[str, dict[str, Any]] | None = None,
    ratchet_gate: RatchetGate | None = None,
) -> GateResult:
    """Execute every hard gate prior to opening a ledger dispatch entry."""
    errors: list[str] = []
    rows = list(ledger_rows or [])
    override = (override_reason or "").strip()
    needs_list = [n.strip() for n in (needs or []) if n and n.strip()]

    if pool not in VALID_POOLS or not (model or "").strip():
        errors.append(
            f"pool_model_gate: pool must be in {VALID_POOLS} and model must be non-empty "
            f"(got pool={pool!r}, model={model!r})"
        )

    if kind not in VALID_KINDS:
        errors.append(
            f"kind_gate: kind must be in {VALID_KINDS} (got {kind!r}); "
            f"manual ledger opens without kind bypass routing and are blocked"
        )

    if pool == "subagent" and not via_gateway and len(override) < 12:
        errors.append(
            "manual_subagent_gate: manual subagent dispatch requires --override-reason "
            "(>=12 chars describing the concrete blocker); route via gateway instead"
        )

    if (kind == "audit" or "independent" in needs_list) and pool == "subagent" and not override:
        errors.append(
            "independent_audit_gate: audit/independent tasks cannot run exclusively on host subagent "
            "without an explicit --override-reason; route to api or peer pool"
        )

    recent = [r for r in rows if r.get("pool")][-5:]
    if (
        pool == "subagent"
        and len(recent) == 5
        and all(r.get("pool") == "subagent" for r in recent)
        and not override
    ):
        errors.append(
            "consecutive_subagent_gate: last 5 dispatches were all subagent; "
            "route to another pool or supply an explicit --override-reason"
        )

    rg = ratchet_gate or RatchetGate()
    rg_res = rg.check(
        pool=pool,
        ledger_rows=rows,
        bare_spawns=bare_spawns,
        override_verified=override_verified,
    )
    if not rg_res.ok:
        errors.extend(rg_res.errors)

    override_lower = override.lower()
    if (
        pool == "subagent"
        and channel in ("remote", "ssh-prod")
        and ("unverified" in override_lower or "未验证" in override)
        and any(r.get("pool") in ("remote", "worktree") and r.get("status") == "closed" for r in rows)
    ):
        errors.append(
            "stale_override_gate: ledger already contains a closed remote/worktree dispatch proving "
            "the channel works; stale 'unverified' template override is rejected"
        )

    bucket = wip_bucket_for(pool, wip_buckets)
    wip = compute_wip_status(rows, wip_limits, wip_buckets)
    if bucket in wip and wip[bucket]["full"]:
        errors.append(
            f"wip_cap_gate: Little's Law WIP cap reached for bucket '{bucket}' "
            f"({wip[bucket]['open']}/{wip[bucket]['limit']}, open={wip[bucket]['ids']}); "
            f"collect/close open items before opening new work"
        )

    if taskbook_text is not None:
        pf = check_taskbook_preflight(taskbook_text)
        errors.extend(pf.errors)
        if kind in VALID_KINDS:
            pg = check_pack_gate(taskbook_text, kind, packs=packs)
            errors.extend(pg.errors)

    return GateResult(ok=not errors, errors=errors)
