"""Wire tests over FastMCP ``Client(mcp)`` and HTTP transport (bearer, /health, Host protection, typed errors)."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from fixtures import SAMPLE_COOKIE, FakeBackend
from starlette.testclient import TestClient

from wodup_mcp.auth import AuthConfigError
from wodup_mcp.config import Settings
from wodup_mcp.server import build_http_app, build_server
from wodup_mcp.service import Accounts


def test_wire_tools_and_typed_argument_errors(tmp_path: Path) -> None:
    accounts = Accounts(Settings(state_dir=tmp_path), backend_factory=lambda _pid, _s, _st: FakeBackend())
    accounts.publish_session("default", user_agent="TestUA", cookies=SAMPLE_COOKIE, provider_user_id="user-101")
    mcp, _ = build_server(Settings(state_dir=tmp_path), accounts=accounts)

    async def _run() -> None:
        async with Client(mcp) as client:
            res = await client.call_tool("wodup_status", {"check": True})
            assert res.structured_content["signed_in"] is True
            assert res.structured_content["live_check"]["ok"] is True

            tl = await client.call_tool("wodup_get_timeline", {"start_date": "2026-11-25", "end_date": "2026-12-01"})
            assert tl.structured_content["count"] == 1

            with pytest.raises(ToolError) as exc:
                await client.call_tool("wodup_get_timeline", {"limit": 9999})
            payload = json.loads(str(exc.value))
            assert payload["error"]["code"] == "invalid_argument"
            assert payload["error"]["retryable"] is False

    asyncio.run(_run())


def test_http_requires_bearer_and_serves_health(tmp_path: Path) -> None:
    settings = Settings(state_dir=tmp_path)
    with pytest.raises(AuthConfigError):
        build_http_app(settings, env={})
    with pytest.raises(AuthConfigError):
        build_http_app(settings, env={"MCP_BEARER_TOKEN": "too-short"})

    token = "a" * 40
    app = build_http_app(settings, env={"MCP_BEARER_TOKEN": token})
    with TestClient(app) as client:
        r = client.get("/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

        # Header without valid bearer must be rejected on /mcp.
        unauth = client.post(
            "/mcp",
            headers={"X-Fleet-Person": "alice", "Accept": "application/json, text/event-stream"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert unauth.status_code == 401


def test_http_rejects_untrusted_host_and_origin_headers(tmp_path: Path) -> None:
    settings = Settings(
        state_dir=tmp_path,
        session_key=os.urandom(32),
        trusted_person_header="x-fleet-person",
    )
    token = "b" * 40
    app = build_http_app(settings, env={"MCP_BEARER_TOKEN": token})
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        bad_host = client.post(
            "/mcp",
            headers={
                "Host": "evil.example.com",
                "Authorization": f"Bearer {token}",
                "X-Fleet-Person": "alice",
                "Accept": "application/json, text/event-stream",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert bad_host.status_code == 421

        bad_origin = client.post(
            "/mcp",
            headers={
                "Origin": "https://evil.example.com",
                "Authorization": f"Bearer {token}",
                "X-Fleet-Person": "alice",
                "Accept": "application/json, text/event-stream",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert bad_origin.status_code == 403
