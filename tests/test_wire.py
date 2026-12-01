"""Wire tests over FastMCP ``Client(mcp)`` and HTTP transport (bearer, /health, Host protection, typed errors)."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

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


def test_connections_middleware_headers_host_guard_and_attempt_fence(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from signin_window.oidc import BrowserAuth, OIDCConfig

    from wodup_mcp.connections import Connections

    settings = Settings(
        state_dir=tmp_path,
        session_key=os.urandom(32),
        trusted_person_header="x-fleet-person",
        public_url="https://wodup.connect.example.com",
        login_url="http://wodup-mcp-login:8080",
        login_token="l" * 40,
    )
    accounts = Accounts(settings, backend_factory=lambda _pid, _s, _st: FakeBackend())
    auth = BrowserAuth(
        OIDCConfig(
            "https://id.example.com",
            "wodup-connections",
            "https://wodup.connect.example.com",
            tmp_path / "browser-sessions",
            cookie_name="__Host-wodup-connections",
            required_group="mcp-wodup",
            claim_names=("person_id",),
        ),
        home="/connections/",
    )
    conns = Connections(accounts, auth=auth, claim="person_id")
    token = "c" * 40
    app = build_http_app(settings, accounts=accounts, connections=conns, env={"MCP_BEARER_TOKEN": token})

    with TestClient(app, base_url="https://wodup.connect.example.com", follow_redirects=False) as client:
        # Untrusted Host header must be rejected on /connections/ too.
        bad = client.get("/connections/", headers={"Host": "evil.example.com"})
        assert bad.status_code == 421

        # Root redirects to /connections/.
        root = client.get("/")
        assert root.status_code == 303
        assert root.headers["location"] == "/connections/"

        # Unauthenticated /connections/ redirects to /connections/login with PAGE_HEADERS from BrowserAuth.middleware.
        idx = client.get("/connections/")
        assert idx.status_code == 303
        assert idx.headers["location"] == "/connections/login"
        assert idx.headers.get("x-frame-options") == "DENY"
        assert "no-store" in (idx.headers.get("cache-control") or "")

    # Empty attempt target must be refused (never silently opens a fresh attempt).
    bad_link = SimpleNamespace(context=SimpleNamespace(owner="alice", target=""))
    msg = conns.on_signed_in(bad_link, {"user_agent": "UA", "cookies": SAMPLE_COOKIE})
    assert "without a valid connection attempt" in msg
    assert accounts.for_person("alice").status()["signed_in"] is False


def test_connections_signed_in_index_start_and_disconnect(tmp_path: Path, monkeypatch: Any) -> None:
    from signin_window.oidc import BrowserAuth, OIDCConfig

    from wodup_mcp.connections import Connections

    settings = Settings(
        state_dir=tmp_path,
        session_key=os.urandom(32),
        trusted_person_header="x-fleet-person",
        public_url="https://wodup.connect.example.com",
        login_url="http://wodup-mcp-login:8080",
        login_token="l" * 40,
    )
    accounts = Accounts(settings, backend_factory=lambda _pid, _s, _st: FakeBackend())
    auth = BrowserAuth(
        OIDCConfig(
            "https://id.example.com",
            "wodup-connections",
            "https://wodup.connect.example.com",
            tmp_path / "browser-sessions",
            cookie_name="__Host-wodup-connections",
            required_group="mcp-wodup",
            claim_names=("person_id",),
        ),
        home="/connections/",
    )
    conns = Connections(accounts, auth=auth, claim="person_id")
    active_ident: dict[str, Any] = {
        "sub": "user-1",
        "label": "Alice",
        "claims": {"person_id": "alice"},
        "groups": ["mcp-wodup"],
    }
    monkeypatch.setattr(auth, "identity", lambda _req: active_ident)
    monkeypatch.setattr(auth, "require_fresh", lambda _req, **_kw: None)

    token = "c" * 40
    app = build_http_app(settings, accounts=accounts, connections=conns, env={"MCP_BEARER_TOKEN": token})

    with TestClient(app, base_url="https://wodup.connect.example.com", follow_redirects=False) as client:
        # Signed-in GET /connections/ when not connected must render 200 OK with neutral badge.
        page = client.get("/connections/")
        assert page.status_code == 200
        assert "Not connected" in page.text
        assert "Connect WodUp" in page.text
        assert "Disconnect" not in page.text

        # POST /connections/start creates a REAL Relay link and redirects 303 to /connect/<id>.
        started = client.post(
            "/connections/start",
            headers={"Origin": "https://wodup.connect.example.com"},
        )
        assert started.status_code == 303
        link_url = started.headers["location"]
        assert "/connect/" in link_url
        link_path = "/connect/" + link_url.split("/connect/", 1)[1]

        # Owner GET /connect/<id> MUST pass strict `decision is True` authorization (200 OK).
        connect_page = client.get(link_path)
        assert connect_page.status_code == 200
        assert "This sign-in request is unavailable" not in connect_page.text
        assert "wodup" in connect_page.text.lower()

        # Another signed-in person MUST be refused (404 unavailable).
        active_ident = {
            "sub": "user-2",
            "label": "Bob",
            "claims": {"person_id": "bob"},
            "groups": ["mcp-wodup"],
        }
        other_page = client.get(link_path)
        assert other_page.status_code == 404
        assert "unavailable" in other_page.text.lower()

        # Restore Alice and complete sign-in with the real link's attempt context.
        active_ident = {
            "sub": "user-1",
            "label": "Alice",
            "claims": {"person_id": "alice"},
            "groups": ["mcp-wodup"],
        }
        link_id = link_path.rsplit("/", 1)[-1]
        real_link = conns.relay.find(link_id, "127.0.0.1")
        assert not isinstance(real_link, str)
        msg = conns.on_signed_in(real_link, {"user_agent": "UA", "cookies": SAMPLE_COOKIE})
        assert "connected" in msg.lower()
        connected_page = client.get("/connections/")
        assert connected_page.status_code == 200
        assert "Connected" in connected_page.text
        assert "Reconnect WodUp" in connected_page.text
        assert "Disconnect" in connected_page.text

        # POST /connections/disconnect clears the session and redirects 303.
        disc = client.post(
            "/connections/disconnect",
            headers={"Origin": "https://wodup.connect.example.com"},
        )
        assert disc.status_code == 303
        assert disc.headers["location"] == "/connections/"
        assert accounts.for_person("alice").status()["signed_in"] is False
