"""PoolAdapter plugin interfaces and reference pool implementations."""

from dispatch_gateway.pools.api_pool import ApiPoolAdapter
from dispatch_gateway.pools.base import PoolAdapter, PoolRegistry
from dispatch_gateway.pools.browser_cdp import BrowserCdpPoolAdapter
from dispatch_gateway.pools.mock import (
    MOCK_POOL_WARNING,
    MockPoolAdapter,
    MockPoolDisabledError,
    is_mock_allowed,
)
from dispatch_gateway.pools.peer_mesh import PeerMeshPoolAdapter
from dispatch_gateway.pools.remote_ssh import RemoteSshPoolAdapter
from dispatch_gateway.pools.subagent import SubagentPoolAdapter
from dispatch_gateway.pools.worktree import WorktreePoolAdapter

__all__ = [
    "ApiPoolAdapter",
    "BrowserCdpPoolAdapter",
    "MOCK_POOL_WARNING",
    "MockPoolAdapter",
    "MockPoolDisabledError",
    "PeerMeshPoolAdapter",
    "PoolAdapter",
    "PoolRegistry",
    "RemoteSshPoolAdapter",
    "SubagentPoolAdapter",
    "WorktreePoolAdapter",
    "is_mock_allowed",
]
