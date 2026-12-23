"""Lightweight zero-dependency JSON-RPC 2.0 / MCP stdio server wrapper.

Exposes Agent Gateway operations as standard MCP tools:
  - dispatch_run           (1-call zero-friction auto-classified execution)
  - dispatch_verify_token  (single-use TokenGuard verification)
  - dispatch_status        (live true non-subagent share, ratchet, WIP, overrides)
  - gateway_route
  - gateway_run
  - gateway_manifest
  - gateway_audit
  - gateway_wip
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, TextIO

from dispatch_gateway.classifier import PromptClassifier
from dispatch_gateway.config import GatewayConfig
from dispatch_gateway.gates import make_taskbook
from dispatch_gateway.ledger import Ledger, LedgerError
from dispatch_gateway.manifest import generate_manifest
from dispatch_gateway.override_verifier import OverrideVerifier
from dispatch_gateway.pools.base import PoolAdapter
from dispatch_gateway.pools.mock import MockPoolAdapter, MockPoolDisabledError, is_mock_allowed
from dispatch_gateway.router import Router
from dispatch_gateway.token_guard import TokenGuard


class McpServer:
    """Stateless JSON-RPC 2.0 MCP tool dispatcher (stdio or programmatic)."""

    def __init__(
        self,
        config: GatewayConfig,
        *,
        ledger_path: Path | str,
        state_path: Path | str,
        pool_adapters: dict[str, PoolAdapter] | None = None,
        allow_mock: bool | None = None,
    ) -> None:
        self.config = config
        self.allow_mock = bool(config.allow_mock) if allow_mock is None else bool(allow_mock)
        if allow_mock is None and is_mock_allowed(None):
            self.allow_mock = True
        self.ledger = Ledger(
            ledger_path,
            wip_limits=config.wip_limits,
            wip_buckets=config.wip_buckets,
            packs=config.packs,
        )
        self.router = Router(
            config.deployments,
            wip_limits=config.wip_limits,
            wip_buckets=config.wip_buckets,
            state_path=state_path,
        )
        self.state_dir = Path(state_path).parent
        self.token_guard = TokenGuard(self.state_dir)
        self.classifier = PromptClassifier()
        self.pool_adapters = dict(pool_adapters or {})
        self.override_verifier = OverrideVerifier(
            ledger=self.ledger,
            router=self.router,
            pool_adapters=self.pool_adapters,
            allow_mock=self.allow_mock,
        )

    def list_tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "dispatch_run",
                "description": (
                    "1-call zero-friction dispatch: auto-classifies natural-language prompt, "
                    "routes to the optimal non-subagent pool, passes all hard gates, executes, "
                    "and closes the A2A ledger with evidence."
                ),
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "prompt": {"type": "string"},
                        "title": {"type": "string"},
                        "kind": {"type": "string"},
                        "needs": {"type": "array", "items": {"type": "string"}},
                        "override": {"type": "string"},
                        "sort": {"type": "string", "enum": ["auto", "price", "latency", "throughput"]},
                        "pool": {"type": "string"},
                    },
                    "required": ["prompt"],
                },
            },
            {
                "name": "dispatch_verify_token",
                "description": "Verify (and optionally consume) a single-use HMAC-SHA256 dispatch_token.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "token": {"type": "string"},
                        "consume": {"type": "boolean", "default": True},
                    },
                    "required": ["token"],
                },
            },
            {
                "name": "dispatch_status",
                "description": "Inspect true non-subagent share (including bare spawns), ratchet gate, WIP, and override telemetry.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"window": {"type": "integer", "default": 20}},
                },
            },
            {
                "name": "gateway_route",
                "description": "Route a task by kind and capability needs without executing it.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "kind": {"type": "string"},
                        "needs": {"type": "array", "items": {"type": "string"}},
                        "sort": {"type": "string", "enum": ["auto", "price", "latency", "throughput"]},
                        "pool": {"type": "string"},
                    },
                    "required": ["kind"],
                },
            },
            {
                "name": "gateway_run",
                "description": "Route, build taskbook, pass hard gates, open ledger, execute, and close.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "prompt": {"type": "string"},
                        "kind": {"type": "string"},
                        "needs": {"type": "array", "items": {"type": "string"}},
                        "override": {"type": "string"},
                        "sort": {"type": "string"},
                        "pool": {"type": "string"},
                    },
                    "required": ["title", "prompt", "kind"],
                },
            },
            {
                "name": "gateway_manifest",
                "description": "Generate and mechanically validate the live multi-pool manifest.",
                "inputSchema": {"type": "object", "properties": {}},
            },
            {
                "name": "gateway_audit",
                "description": "Run pool distribution and bare-spawn denominator audit.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"bare_spawns": {"type": "integer", "default": 0}},
                },
            },
            {
                "name": "gateway_wip",
                "description": "Inspect current Little's Law WIP watermarks per capacity bucket.",
                "inputSchema": {"type": "object", "properties": {}},
            },
        ]

    def _execute_dispatch(
        self,
        *,
        prompt: str,
        title: str | None = None,
        kind: str | None = None,
        needs: list[str] | None = None,
        override: str = "",
        sort: str = "auto",
        pool: str = "auto",
    ) -> dict[str, Any]:
        cls = self.classifier.classify(
            prompt,
            kind_override=kind if kind else None,
            needs_override=needs if needs else None,
        )
        resolved_kind = cls.kind
        resolved_needs = cls.needs
        resolved_title = (title or "").strip() or (prompt.strip()[:56] or "Untitled Task")

        bare_count = len(self.ledger.load_bare_spawns())
        dec = self.router.route(
            resolved_kind,
            resolved_needs,
            sort=sort,
            pool=pool,
            ledger_rows=self.ledger.load(),
            bare_spawns=bare_count,
        )
        if not dec.ok or not dec.primary:
            return {
                "ok": False,
                "error": dec.why,
                "classification": cls.to_dict(),
                "route": dec.to_dict(),
            }

        chosen = dec.primary
        override_verified = False
        override_check: dict[str, Any] | None = None
        clean_override = (override or "").strip()

        if clean_override and chosen["pool"] == "subagent":
            ov_res = self.override_verifier.verify(
                reason=clean_override,
                kind=resolved_kind,
            )
            override_check = ov_res.to_dict()
            if not ov_res.ok:
                return {
                    "ok": False,
                    "error": ov_res.detail,
                    "code": ov_res.code,
                    "override_verification": override_check,
                    "classification": cls.to_dict(),
                }
            override_verified = True

        _, tb_text, stage_ref = make_taskbook(
            title=resolved_title,
            prompt=prompt,
            kind=resolved_kind,
            pool=chosen["pool"],
            needs=resolved_needs,
            packs=self.config.packs,
        )
        try:
            entry = self.ledger.open(
                title=resolved_title,
                pool=chosen["pool"],
                model=chosen["model"],
                kind=resolved_kind,
                needs=resolved_needs,
                taskbook_text=tb_text,
                override_reason=clean_override,
                override_verified=override_verified,
                via_gateway=True,
            )
        except LedgerError as exc:
            return {
                "ok": False,
                "error": str(exc),
                "errors": exc.errors,
                "classification": cls.to_dict(),
                "route": dec.to_dict(),
            }

        dispatch_token: dict[str, Any] | None = None
        if chosen["pool"] == "subagent":
            dispatch_token = self.token_guard.issue_token(task_id=entry["id"], pool="subagent")

        adapter = self.pool_adapters.get(chosen["pool"])
        if adapter is None:
            if not self.allow_mock:
                return {
                    "ok": False,
                    "code": "MOCK_POOL_DISABLED",
                    "error": (
                        f"No real PoolAdapter registered for pool '{chosen['pool']}' and MockPoolAdapter is "
                        f"disabled by default in production mode. Register a real adapter or pass allow_mock=True / "
                        f"set DISPATCH_GATEWAY_ALLOW_MOCK=1."
                    ),
                    "pool": chosen["pool"],
                    "classification": cls.to_dict(),
                }
            adapter = MockPoolAdapter(chosen["pool"], allow_mock=True)
        handle = adapter.dispatch(
            dispatch_id=entry["id"],
            title=resolved_title,
            taskbook_text=tb_text,
            model=chosen["model"],
            provider=chosen["provider"],
            stage_ref=stage_ref,
        )
        self.ledger.bind(entry["id"], handle.worker_id)
        res = adapter.collect(handle)
        if not res.ok:
            self.router.record_cooldown(chosen["key"], seconds=300)
            self.ledger.close(entry["id"], f"fallback triggered after error: {res.error}")
            return {
                "ok": False,
                "dispatch_id": entry["id"],
                "pool": chosen["pool"],
                "error": res.error,
                "classification": cls.to_dict(),
            }

        closed = self.ledger.close(entry["id"], res.evidence, actual_model=res.model)
        out: dict[str, Any] = {
            "ok": True,
            "dispatch_id": closed["id"],
            "pool": closed["pool"],
            "model": closed["model"],
            "kind": closed["kind"],
            "needs": resolved_needs,
            "a2a": closed["a2a"],
            "evidence": closed["close_evidence"],
            "classification": cls.to_dict(),
        }
        if dispatch_token is not None:
            out["dispatch_token"] = dispatch_token["token"]
            out["token_expires_at"] = dispatch_token["expires_at"]
        if override_check is not None:
            out["override_verification"] = override_check
        return out

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        args = arguments or {}
        if name == "dispatch_run":
            return self._execute_dispatch(
                prompt=str(args.get("prompt", "")),
                title=args.get("title"),
                kind=args.get("kind"),
                needs=list(args.get("needs") or []) if args.get("needs") else None,
                override=str(args.get("override", "")),
                sort=str(args.get("sort", "auto")),
                pool=str(args.get("pool", "auto")),
            )

        if name == "dispatch_verify_token":
            res = self.token_guard.verify_token(
                str(args.get("token", "")),
                ledger=self.ledger,
                consume=bool(args.get("consume", True)),
            )
            return res.to_dict()

        if name == "dispatch_status":
            window = int(args.get("window", 20))
            share = self.ledger.true_non_subagent_share(window=window)
            audit = self.ledger.audit()
            return {
                "ok": True,
                "share": share,
                "ratchet_gate": audit["ratchet_gate"],
                "wip": audit["wip"],
                "overrides": audit["overrides"],
                "verdict": audit["verdict"],
            }

        if name == "gateway_route":
            dec = self.router.route(
                str(args.get("kind", "")),
                args.get("needs") or [],
                sort=str(args.get("sort", "auto")),
                pool=str(args.get("pool", "auto")),
                ledger_rows=self.ledger.load(),
                bare_spawns=len(self.ledger.load_bare_spawns()),
            )
            return dec.to_dict()

        if name == "gateway_run":
            return self._execute_dispatch(
                prompt=str(args.get("prompt", "")),
                title=str(args.get("title", "Untitled")),
                kind=str(args.get("kind", "")),
                needs=list(args.get("needs") or []),
                override=str(args.get("override", "")),
                sort=str(args.get("sort", "auto")),
                pool=str(args.get("pool", "auto")),
            )

        if name == "gateway_manifest":
            _, manifest, errs = generate_manifest(self.ledger, self.router)
            return {"ok": not errs, "errors": errs, "manifest": manifest}

        if name == "gateway_audit":
            return self.ledger.audit(bare_spawns=int(args.get("bare_spawns", 0)))

        if name == "gateway_wip":
            return self.ledger.wip_status()

        raise ValueError(f"Unknown MCP tool: {name}")

    def handle_request(self, req: dict[str, Any]) -> dict[str, Any]:
        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}
        try:
            if method == "initialize":
                result: Any = {
                    "protocolVersion": "2025-06-18",
                    "serverInfo": {"name": "agent-gateway", "version": "0.2.1"},
                    "capabilities": {"tools": {}},
                }
            elif method == "tools/list":
                result = {"tools": self.list_tools()}
            elif method == "tools/call":
                payload = self.call_tool(str(params.get("name", "")), params.get("arguments"))
                result = {"content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]}
            else:
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}

    def serve_stdio(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
        inp = stdin or sys.stdin
        out = stdout or sys.stdout
        for line in inp:
            if not line.strip():
                continue
            req = json.loads(line)
            resp = self.handle_request(req)
            out.write(json.dumps(resp, ensure_ascii=False) + "\n")
            out.flush()
