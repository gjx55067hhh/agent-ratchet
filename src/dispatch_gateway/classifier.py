"""Zero-LLM deterministic natural-language prompt classifier (EN + ZH).

Solves Gap #4 (Friction Differential):
Agents default to raw `spawn` because `spawn("do X")` takes 1 call with zero flags,
whereas external pools historically required 5-9 manual steps (`--kind`, `--needs`,
taskbook assembly, manifest, collection, logging). PromptClassifier infers `kind`,
`needs`, `pack`, and candidate pools directly from a plain prompt so
`agent-gateway run "<prompt>"` and MCP `dispatch_run(prompt)` take 1 call.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from dispatch_gateway.models import VALID_KINDS

# Ordered rule tables: (kind, weight, regex, default_needs, candidate_pools)
_KIND_RULES: list[tuple[str, int, re.Pattern[str], list[str], list[str]]] = [
    (
        "browser",
        5,
        re.compile(
            r"(?:\blog\s*in\b|\blogin\b|\bsigned[- ]in\b|\bauthenticated\b|\bcdp\b|"
            r"\bbrowser\b|\bplaywright\b|\bcookie\b|\bpublish\s+draft\b|\bclick\s+button\b|"
            r"\bscreenshot\b|\bopen\s+(?:web\s*)?page\b|"
            r"登录|已登录|浏览器|后台发帖|点击发布|网页操作|验证码|打开网页|截图)",
            re.IGNORECASE,
        ),
        ["logged-in-browser"],
        ["browser"],
    ),
    (
        "audit",
        5,
        re.compile(
            r"(?:\baudit\b|\bsecurity\s+review\b|\bcode\s+review\b|\bindependent\s+check\b|"
            r"\bvulnerabilit|\bcompliance\b|\bpostmortem\b|\bcross[- ]check\b|"
            r"独立审计|安全审计|代码审查|漏洞排查|交叉检验|复核|质检)",
            re.IGNORECASE,
        ),
        ["independent", "external-model"],
        ["api", "peer"],
    ),
    (
        "media",
        5,
        re.compile(
            r"(?:\bimage\b|\bbanner\b|\bposter\b|\bthumbnail\b|\bcover\s+art\b|"
            r"\billustration\b|\bvideo\b|\baudio\b|\bgenerate\s+(?:a\s+)?(?:png|jpg|webp|svg)\b|"
            r"封面图|海报|配图|生图|视觉图|视频|音频|插画|横幅)",
            re.IGNORECASE,
        ),
        ["quota-expiring", "vision"],
        ["api"],
    ),
    (
        "frontend",
        4,
        re.compile(
            r"(?:\bfrontend\b|\blanding\s+page\b|\breact\b|\btsx\b|\bvue\b|\bcss\b|"
            r"\btailwind\b|\bresponsive\s+ui\b|\bui\s+component\b|\bdashboard\s+layout\b|"
            r"前端|网页界面|响应式页面|组件样式|页面布局)",
            re.IGNORECASE,
        ),
        ["remote-repo"],
        ["remote", "worktree"],
    ),
    (
        "code",
        4,
        re.compile(
            r"(?:\brefactor\b|\bimplement\b|\bfix(?:\s+(?:this|the|a))?\s+bug\b|\bfix\b|"
            r"\bbug\b|\bdebug\b|\berror\b|\bexception\b|\bcrash\b|\bpatch\b|\bpr\b|"
            r"\bcommit\b|\bunit\s+test|\bpytest\b|\bpython\b|\btypescript\b|"
            r"\bgit\s+(?:diff|commit|branch)\b|\brepo\b|\bmodule\b|\bapi\s+endpoint\b|"
            r"\bscript\b|\bfunction\b|\bclass\b|\bcompile\b|\bbuild\b|"
            r"重构|实现功能|修这个\s*bug|修一下|修\s*bug|修复|报错|异常|崩溃|排查|调试|"
            r"改代码|改一下|单元测试|单测|测试|写代码|脚本|仓库|接口开发|接口|函数|"
            r"写个类|定义类|类定义|基类|子类|编译|构建)",
            re.IGNORECASE,
        ),
        ["remote-repo"],
        ["remote", "worktree"],
    ),
    (
        "data",
        4,
        re.compile(
            r"(?:\bfetch\b|\bscrape\b|\bcrawl\b|\bextract\b|\bpricing\b|\bcsv\b|\bjsonl?\b|"
            r"\bdataset\b|\bnormalize\b|\betl\b|\bbatch\b|\brows\b|\btable\b|\bproduct\s+pages?\b|"
            r"抓取|采集|提取|清洗|批量数据|批量处理|并发跑|表格|价格对比|入库|统计报表)",
            re.IGNORECASE,
        ),
        ["cheap-bulk"],
        ["api", "remote"],
    ),
    (
        "ops",
        4,
        re.compile(
            r"(?:\bdeploy\b|\brelease\s+pipeline\b|\brollback\b|\bhealth\s*check\b|"
            r"\bci/cd\b|\bdocker\b|\bkubernetes\b|\bsystemd\b|\bnginx\b|\bmonitoring\b|"
            r"部署|发布流水线|回滚|健康检查|运维|容器|监控|告警)",
            re.IGNORECASE,
        ),
        ["remote-repo"],
        ["remote"],
    ),
    (
        "design",
        4,
        re.compile(
            r"(?:\barchitecture\b|\bdesign\s+(?:doc|spec|diagram|schema)\b|\bsystem\s+design\b|"
            r"\binterface\s+contract\b|\brfc\b|\btrade[- ]offs?\b|"
            r"架构设计|系统设计|接口契约|方案设计|设计文档)",
            re.IGNORECASE,
        ),
        ["remote-repo"],
        ["remote", "worktree"],
    ),
    (
        "teaching",
        3,
        re.compile(
            r"(?:\btutorial\b|\bwalkthrough\b|\bonboarding\s+guide\b|\bexplain\s+how\b|"
            r"\bstep[- ]by[- ]step\s+guide\b|\bbeginner\b|\blesson\b|"
            r"教程|入门指南|手把手|教学|讲解原理)",
            re.IGNORECASE,
        ),
        ["teaching"],
        ["peer", "subagent"],
    ),
    (
        "research",
        2,
        re.compile(
            r"(?:\bresearch\b|\bcompare\b|\bbenchmark\b|\bsurvey\b|\bpaper\b|"
            r"\bspecification\b|\banalyze\b|\bsummarize\b|\bliterature\b|"
            r"调研|对比|论文|分析报告|竞品|总结资料|总结|查一下|写文档)",
            re.IGNORECASE,
        ),
        ["external-model"],
        ["api", "peer"],
    ),
]

_EXTRA_NEED_RULES: list[tuple[str, re.Pattern[str]]] = [
    ("cheap-bulk", re.compile(r"(?:\b\d+\s+(?:pages?|items?|rows?|files?|urls?)\b|\bbulk\b|\bbatch\b|批量|几十个|上百)", re.IGNORECASE)),
    ("parallel", re.compile(r"(?:\bparallel\b|\bconcurrent\b|\bfan[- ]out\b|并行|并发)", re.IGNORECASE)),
    ("independent", re.compile(r"(?:\bindependent\b|\bcross[- ]vendor\b|\bsecond\s+opinion\b|独立|交叉|第三方)", re.IGNORECASE)),
    ("remote-repo", re.compile(r"(?:\brepository\b|\bgit\b|\bcodebase\b|\bsrc/|代码库|仓库)", re.IGNORECASE)),
    ("logged-in-browser", re.compile(r"(?:\blogged[- ]in\b|\bsession\b|\bcookie\b|登录态)", re.IGNORECASE)),
    ("external-model", re.compile(r"(?:\bexternal\s+model\b|\bapi\s+model\b|外部模型)", re.IGNORECASE)),
]

_KIND_TO_CANDIDATE_POOLS: dict[str, list[str]] = {
    "code": ["remote", "worktree"],
    "frontend": ["remote", "worktree"],
    "audit": ["api", "peer"],
    "research": ["api", "peer"],
    "data": ["api", "remote"],
    "ops": ["remote"],
    "browser": ["browser"],
    "design": ["remote", "worktree"],
    "media": ["api"],
    "teaching": ["peer", "subagent"],
}


@dataclass
class ClassificationResult:
    """Result of deterministic prompt classification."""

    kind: str
    needs: list[str]
    pack: str
    candidate_pools: list[str]
    confidence: float
    matched_rules: list[dict[str, Any]] = field(default_factory=list)

    def explain(self) -> str:
        if not self.matched_rules:
            return (
                f"kind={self.kind} (default external-first fallback), "
                f"needs={self.needs}, pack=PACK:{self.pack}, candidates={self.candidate_pools}"
            )
        hits = ", ".join(
            f"{m['kind']}(score={m['score']}, hits={m['matches']})"
            for m in self.matched_rules[:3]
        )
        return (
            f"kind={self.kind} (confidence={self.confidence:.2f}; {hits}) -> "
            f"needs={self.needs}, pack=PACK:{self.pack}, candidates={self.candidate_pools}"
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "needs": list(self.needs),
            "pack": self.pack,
            "candidate_pools": list(self.candidate_pools),
            "confidence": round(self.confidence, 3),
            "matched_rules": list(self.matched_rules),
            "explanation": self.explain(),
        }


class PromptClassifier:
    """Zero-LLM deterministic classifier mapping EN/ZH prompts to kind, needs, pack, and pools."""

    def classify(
        self,
        prompt: str,
        *,
        kind_override: str | None = None,
        needs_override: list[str] | tuple[str, ...] | None = None,
    ) -> ClassificationResult:
        text = (prompt or "").strip()
        scored: list[dict[str, Any]] = []

        for kind, weight, pattern, default_needs, pools in _KIND_RULES:
            matches = [m.group(0) for m in pattern.finditer(text)]
            if matches:
                # Diminishing returns for repeated hits of the same kind
                unique_hits = sorted({m.lower() for m in matches})
                score = weight + min(4, len(unique_hits) - 1) * 2
                scored.append(
                    {
                        "kind": kind,
                        "score": score,
                        "matches": unique_hits[:6],
                        "default_needs": list(default_needs),
                        "pools": list(pools),
                    }
                )

        scored.sort(key=lambda item: -item["score"])

        if kind_override and kind_override.strip():
            chosen_kind = kind_override.strip()
            chosen_needs = list(needs_override or [])
            if not chosen_needs and chosen_kind in VALID_KINDS:
                for kind, _, _, default_needs, _ in _KIND_RULES:
                    if kind == chosen_kind:
                        chosen_needs = list(default_needs)
                        break
            pools = _KIND_TO_CANDIDATE_POOLS.get(chosen_kind, ["api", "remote"])
            return ClassificationResult(
                kind=chosen_kind,
                needs=chosen_needs,
                pack=chosen_kind,
                candidate_pools=list(pools),
                confidence=1.0,
                matched_rules=scored,
            )

        if scored:
            top = scored[0]
            chosen_kind = top["kind"]
            inferred_needs = list(top["default_needs"])
            pools = list(top["pools"])
            total_score = sum(s["score"] for s in scored)
            confidence = min(0.99, max(0.55, top["score"] / max(1, total_score)))
        else:
            # Default to external-first research so ambiguous prompts never silently fall into subagent
            chosen_kind = "research"
            inferred_needs = ["external-model"]
            pools = ["api", "peer"]
            confidence = 0.50

        for need_tag, pat in _EXTRA_NEED_RULES:
            if pat.search(text) and need_tag not in inferred_needs:
                # Keep browser exclusive to browser tasks
                if need_tag == "logged-in-browser" and chosen_kind != "browser":
                    continue
                inferred_needs.append(need_tag)

        if needs_override:
            for n in needs_override:
                clean = n.strip()
                if clean and clean not in inferred_needs:
                    inferred_needs.append(clean)

        return ClassificationResult(
            kind=chosen_kind,
            needs=inferred_needs,
            pack=chosen_kind,
            candidate_pools=pools,
            confidence=confidence,
            matched_rules=scored,
        )
