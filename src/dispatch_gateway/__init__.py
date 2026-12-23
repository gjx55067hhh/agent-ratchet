"""Agent Ratchet — friction-reversing multi-pool router for AI agents."""

from dispatch_gateway.classifier import ClassificationResult, PromptClassifier
from dispatch_gateway.config import GatewayConfig, load_config
from dispatch_gateway.gates import GateResult, RatchetGate, make_taskbook, render_pack, run_all_open_gates
from dispatch_gateway.ledger import Ledger, LedgerError
from dispatch_gateway.manifest import generate_manifest, validate_manifest
from dispatch_gateway.models import (
    Deployment,
    DispatchHandle,
    DispatchResult,
    PoolHealth,
    RouteDecision,
    TaskSpec,
    VALID_KINDS,
    VALID_POOLS,
)
from dispatch_gateway.override_verifier import (
    OverrideVerificationResult,
    OverrideVerifier,
    compute_template_fingerprint,
    normalize_override_reason,
)
from dispatch_gateway.pools.mock import MOCK_POOL_WARNING, MockPoolAdapter, MockPoolDisabledError, is_mock_allowed
from dispatch_gateway.router import Router
from dispatch_gateway.token_guard import TokenGuard, TokenGuardError, TokenVerificationResult

__version__ = "0.2.1"

__all__ = [
    "__version__",
    "ClassificationResult",
    "Deployment",
    "DispatchHandle",
    "DispatchResult",
    "GateResult",
    "GatewayConfig",
    "Ledger",
    "LedgerError",
    "MOCK_POOL_WARNING",
    "MockPoolAdapter",
    "MockPoolDisabledError",
    "is_mock_allowed",
    "OverrideVerificationResult",
    "OverrideVerifier",
    "PoolHealth",
    "PromptClassifier",
    "RatchetGate",
    "RouteDecision",
    "Router",
    "TaskSpec",
    "TokenGuard",
    "TokenGuardError",
    "TokenVerificationResult",
    "VALID_KINDS",
    "VALID_POOLS",
    "compute_template_fingerprint",
    "generate_manifest",
    "load_config",
    "make_taskbook",
    "normalize_override_reason",
    "render_pack",
    "run_all_open_gates",
    "validate_manifest",
]
