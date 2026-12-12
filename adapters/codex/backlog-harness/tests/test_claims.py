"""MCP transport argument mapping without calling a live claim operation."""
from pathlib import Path
import sys
from unittest.mock import AsyncMock, patch
from codex_backlog.claims import McpClaims


def test_acquire_and_release_use_only_configured_transport(tmp_path):
    claims = McpClaims(tmp_path, [sys.executable])
    result = {'schema_version': 2, 'outcome': 'SHARED_CHECKOUT_ACQUIRED'}
    with patch.object(claims, '_request', new=AsyncMock(return_value=result)) as request:
        assert claims.acquire(claim_id='one', files=['x']) == result
        request.assert_awaited_once_with('claim_acquire', {'claim_id': 'one', 'files': ['x']})
    with patch.object(claims, '_request', new=AsyncMock(return_value={'schema_version': 2, 'outcome': 'RELEASED'})) as request:
        claims.release('one', 'handoff')
        request.assert_awaited_once_with('claim_release', {'claim_id': 'one', 'disposition': 'handoff'})


def test_status_and_heartbeat_mapping(tmp_path):
    claims = McpClaims(tmp_path, [sys.executable])
    with patch.object(claims, '_request', new=AsyncMock(return_value={})) as request:
        claims.status()
        request.assert_awaited_once_with('claim_status', {})
    with patch.object(claims, '_request', new=AsyncMock(return_value={})) as request:
        claims.heartbeat('lease')
        request.assert_awaited_once_with('claim_heartbeat', {'claim_id': 'lease'})
