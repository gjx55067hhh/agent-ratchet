"""Physical spawn interception via HMAC-SHA256 ledger-bound single-use tokens.

Solves Gap #1 (Bare Spawns):
Without a physical gate on the raw `spawn` tool, agents bypass the gateway and
spawn subagents directly, collapsing true non-subagent share from 30.2% (ledger-only)
to 16.5% (real). TokenGuard issues short-lived, ledger-bound, single-use HMAC-SHA256
tokens ONLY when the gateway approves a `subagent` route. PreToolUse hooks and MCP
proxies verify and consume the token before allowing any raw spawn to execute.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TYPE_CHECKING

if TYPE_CHECKING:
    from dispatch_gateway.ledger import Ledger

TOKEN_PREFIX = "dg_tok_"
ENV_SECRET_NAME = "DISPATCH_GATEWAY_SECRET"


class TokenGuardError(RuntimeError):
    """Raised when issuing or verifying a dispatch token fails a security check."""

    def __init__(self, message: str, *, code: str = "TOKEN_ERROR") -> None:
        super().__init__(message)
        self.code = code


@dataclass
class TokenVerificationResult:
    """Structured outcome of verifying a single-use dispatch token."""

    ok: bool
    code: str
    detail: str
    task_id: str = ""
    pool: str = ""
    nonce: str = ""
    issued_at: int = 0
    expires_at: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "code": self.code,
            "detail": self.detail,
            "task_id": self.task_id,
            "pool": self.pool,
            "nonce": self.nonce,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
        }


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + padding)


def _to_epoch(now: datetime | None = None) -> int:
    if now is None:
        return int(datetime.now(timezone.utc).timestamp())
    if now.tzinfo is None:
        return int(now.replace(tzinfo=timezone.utc).timestamp())
    return int(now.astimezone(timezone.utc).timestamp())


class TokenGuard:
    """Issues and verifies HMAC-SHA256 signed, ledger-bound, single-use dispatch tokens."""

    def __init__(
        self,
        state_dir: Path | str,
        *,
        secret: str | None = None,
        default_ttl_s: int = 300,
    ) -> None:
        self.state_dir = Path(state_dir)
        self.secret_path = self.state_dir / ".dispatch-secret"
        self.state_path = self.state_dir / "token-guard-state.json"
        self.default_ttl_s = max(1, int(default_ttl_s))
        self._explicit_secret = secret

    def _resolve_secret(self) -> bytes:
        if self._explicit_secret:
            return self._explicit_secret.encode("utf-8")
        env_val = os.environ.get(ENV_SECRET_NAME, "").strip()
        if env_val:
            return env_val.encode("utf-8")
        self.state_dir.mkdir(parents=True, exist_ok=True)
        if self.secret_path.exists():
            raw = self.secret_path.read_text(encoding="utf-8").strip()
            if raw:
                return raw.encode("utf-8")
        generated = secrets.token_hex(32)
        self.secret_path.write_text(generated + "\n", encoding="utf-8")
        try:
            os.chmod(self.secret_path, 0o600)
        except OSError:
            pass
        return generated.encode("utf-8")

    def _load_state(self) -> dict[str, Any]:
        if not self.state_path.exists():
            return {"consumed": {}, "issued_count": 0}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("consumed", {})
                data.setdefault("issued_count", 0)
                return data
        except Exception:
            pass
        return {"consumed": {}, "issued_count": 0}

    def _save_state(self, state: dict[str, Any]) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def _sign(self, payload_b64: str) -> str:
        secret = self._resolve_secret()
        digest = hmac.new(secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        return _b64url_encode(digest)

    def issue_token(
        self,
        *,
        task_id: str,
        pool: str,
        ttl_s: int | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Issue a single-use dispatch token ONLY for an approved subagent route."""
        if pool != "subagent":
            raise TokenGuardError(
                f"TOKEN_POOL_MISMATCH: dispatch_token is only issued for pool='subagent' (got {pool!r})",
                code="TOKEN_POOL_MISMATCH",
            )
        if not task_id or not task_id.strip():
            raise TokenGuardError("TOKEN_MISSING_TASK_ID: task_id must be non-empty", code="TOKEN_MISSING_TASK_ID")

        issued_at = _to_epoch(now)
        ttl = self.default_ttl_s if ttl_s is None else max(1, int(ttl_s))
        expires_at = issued_at + ttl
        nonce = secrets.token_hex(12)

        payload = {
            "task_id": task_id.strip(),
            "pool": "subagent",
            "issued_at": issued_at,
            "expires_at": expires_at,
            "nonce": nonce,
        }
        payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        payload_b64 = _b64url_encode(payload_bytes)
        sig_b64 = self._sign(payload_b64)
        token = f"{TOKEN_PREFIX}{payload_b64}.{sig_b64}"

        state = self._load_state()
        state["issued_count"] = int(state.get("issued_count", 0)) + 1
        self._save_state(state)

        return {
            "token": token,
            "task_id": payload["task_id"],
            "pool": "subagent",
            "issued_at": issued_at,
            "expires_at": expires_at,
            "nonce": nonce,
        }

    def verify_token(
        self,
        token: str,
        *,
        ledger: Ledger | None = None,
        consume: bool = True,
        now: datetime | None = None,
    ) -> TokenVerificationResult:
        """Verify signature, TTL, pool binding, ledger existence, and single-use nonce."""
        raw = (token or "").strip()
        if not raw or not raw.startswith(TOKEN_PREFIX):
            return TokenVerificationResult(
                ok=False,
                code="TOKEN_INVALID_SIGNATURE",
                detail="Missing or malformed dispatch_token (expected prefix 'dg_tok_')",
            )

        body = raw[len(TOKEN_PREFIX) :]
        parts = body.split(".")
        if len(parts) != 2 or not parts[0] or not parts[1]:
            return TokenVerificationResult(
                ok=False,
                code="TOKEN_INVALID_SIGNATURE",
                detail="Malformed dispatch_token structure (expected <payload>.<sig>)",
            )

        payload_b64, provided_sig = parts
        expected_sig = self._sign(payload_b64)
        if not hmac.compare_digest(provided_sig, expected_sig):
            return TokenVerificationResult(
                ok=False,
                code="TOKEN_INVALID_SIGNATURE",
                detail="HMAC-SHA256 signature verification failed (forged or wrong secret)",
            )

        try:
            payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        except Exception:
            return TokenVerificationResult(
                ok=False,
                code="TOKEN_INVALID_SIGNATURE",
                detail="Token payload could not be decoded as valid JSON",
            )

        task_id = str(payload.get("task_id") or "")
        pool = str(payload.get("pool") or "")
        nonce = str(payload.get("nonce") or "")
        issued_at = int(payload.get("issued_at") or 0)
        expires_at = int(payload.get("expires_at") or 0)

        if pool != "subagent":
            return TokenVerificationResult(
                ok=False,
                code="TOKEN_POOL_MISMATCH",
                detail=f"Token pool must be 'subagent' (got {pool!r})",
                task_id=task_id,
                pool=pool,
                nonce=nonce,
                issued_at=issued_at,
                expires_at=expires_at,
            )

        now_epoch = _to_epoch(now)
        if now_epoch > expires_at:
            return TokenVerificationResult(
                ok=False,
                code="TOKEN_EXPIRED",
                detail=f"Token expired at epoch {expires_at} (now={now_epoch})",
                task_id=task_id,
                pool=pool,
                nonce=nonce,
                issued_at=issued_at,
                expires_at=expires_at,
            )

        if ledger is not None:
            entry = ledger.find(task_id)
            if not entry:
                return TokenVerificationResult(
                    ok=False,
                    code="TOKEN_LEDGER_MISMATCH",
                    detail=f"Ledger task_id {task_id!r} does not exist",
                    task_id=task_id,
                    pool=pool,
                    nonce=nonce,
                    issued_at=issued_at,
                    expires_at=expires_at,
                )
            if entry.get("pool") != "subagent":
                return TokenVerificationResult(
                    ok=False,
                    code="TOKEN_POOL_MISMATCH",
                    detail=f"Ledger entry {task_id!r} is bound to pool={entry.get('pool')!r}, not 'subagent'",
                    task_id=task_id,
                    pool=str(entry.get("pool") or ""),
                    nonce=nonce,
                    issued_at=issued_at,
                    expires_at=expires_at,
                )

        state = self._load_state()
        consumed = state.get("consumed") or {}
        if nonce in consumed:
            return TokenVerificationResult(
                ok=False,
                code="TOKEN_REPLAYED",
                detail=f"Single-use token nonce {nonce!r} was already consumed",
                task_id=task_id,
                pool=pool,
                nonce=nonce,
                issued_at=issued_at,
                expires_at=expires_at,
            )

        if consume:
            consumed[nonce] = {"task_id": task_id, "consumed_at": now_epoch}
            state["consumed"] = consumed
            self._save_state(state)

        return TokenVerificationResult(
            ok=True,
            code="OK",
            detail="Token verified" + (" and consumed" if consume else " (dry-run)"),
            task_id=task_id,
            pool=pool,
            nonce=nonce,
            issued_at=issued_at,
            expires_at=expires_at,
        )
