"""Real-network Streamable HTTP MCP + Connections E2E verification suite.

Runs an actual uvicorn server on an ephemeral loopback port (no ASGI TestClient shortcuts
and no mocking of wodup_mcp internals), exercising:
- Tier C synthetic auth (Authorization: Bearer + X-Fleet-Person) across all 7 MCP tools,
  multi-person isolation, movement resolution (canonical name beating custom variants + numeric ID),
  and HTTP security boundaries (401/403/421/typed errors).
- Tier B synthetic OIDC + real signin-window Relay + Accounts full lifecycle over HTTP
  (/ -> /connections/ -> /connections/start -> /connect/{id} -> on_signed_in -> /connections/disconnect).
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fixtures import MOVEMENT_HISTORY_DATA, PRS_DATA, SAMPLE_COOKIE, FakeBackend
from signin_window.oidc import BrowserAuth, OIDCConfig

from wodup_mcp.config import Settings
from wodup_mcp.connections import Connections
from wodup_mcp.server import build_http_app
from wodup_mcp.service import Accounts

# Real-world WodUp SearchMovements regression fixture: custom gym variants sorted
# alphabetically before canonical "Back Squat" (id="2") push canonical out of top 10.
NOISY_SEARCH_MOVEMENTS_DATA: dict[str, Any] = {
    "searchMovements": [
        {"id": "204009", "name": "½ Back Squat", "slug": "half-back-squat", "category": "bodyweight"},
        {"id": "70634", "name": "1 + ¼ Back Squat", "slug": "1-quarter-back-squat", "category": "weightlifting"},
        {"id": "367", "name": "1 ¼ Back Squat", "slug": "1-1-4-back-squat", "category": "weightlifting"},
    ]
}

REALISTIC_PRS_DATA: dict[str, Any] = {
    "currentUser": {
        **PRS_DATA["currentUser"],
        "heaviestLoadStats": [
            {
                "id": "hl-2",
                "load": 80.0,
                "loadUnit": "kg",
                "standardizedLoad": 80.0,
                "reps": 6,
                "doneAt": "2026-11-27T03:06:35.896000Z",
                "resultId": "res-2",
                "movement": {"id": "2", "name": "Back Squat", "slug": "back-squat", "category": "weightlifting"},
            },
            {
                "id": "hl-61",
                "load": 65.0,
                "loadUnit": "kg",
                "standardizedLoad": 65.0,
                "reps": 5,
                "doneAt": "2026-09-21T05:20:38.865000Z",
                "resultId": "res-61",
                "movement": {
                    "id": "61",
                    "name": "Barbell Bench Press",
                    "slug": "barbell-bench-press",
                    "category": "weightlifting",
                },
            },
        ],
        "movementStats": [
            {
                "movementId": "2",
                "resultCount": 12,
                "repsTotal": 180,
                "distanceTotal": None,
                "movement": {"id": "2", "name": "Back Squat", "slug": "back-squat", "category": "weightlifting"},
            }
        ],
    }
}


class _IdAwareBackend(FakeBackend):
    """FakeBackend that returns movement history ONLY for canonical Back Squat (id='2')."""

    def execute(self, operation_name: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append((operation_name, variables))
        if operation_name == "MovementHistory":
            mid = str((variables or {}).get("movementId") or "")
            if mid == "2":
                return MOVEMENT_HISTORY_DATA
            return {"currentUser": {"id": "user-101", "strengthPrsForMovement": [], "resultsForMovement": []}}
        return self._responses[operation_name]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@contextmanager
def _live_server(app: Any) -> Iterator[str]:
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            r = httpx.get(f"{base_url}/health", timeout=0.5)
            if r.status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.05)
    else:
        server.should_exit = True
        thread.join(timeout=3)
        raise RuntimeError("uvicorn test server did not become ready")
    try:
        yield base_url
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def _rpc(client: httpx.Client, headers: dict[str, str], method: str, params: dict[str, Any] | None = None) -> Any:
    resp = client.post(
        "/mcp",
        headers=headers,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
    )
    assert resp.status_code == 200, (method, resp.status_code, resp.text[:300])
    text = resp.text.strip()
    if text.startswith("event:") or "\ndata:" in text:
        for line in text.splitlines():
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
    return resp.json()


def _unwrap_tool(rpc_resp: dict[str, Any]) -> dict[str, Any]:
    res = rpc_resp["result"]
    if res.get("isError"):
        return {"_isError": True, "payload": json.loads(res["content"][0]["text"])}
    structured = res.get("structuredContent")
    if isinstance(structured, dict):
        return structured
    return json.loads(res["content"][0]["text"])


@pytest.mark.surface("tools:wodup_status")
@pytest.mark.surface("tools:wodup_connect")
@pytest.mark.surface("tools:wodup_get_timeline")
@pytest.mark.surface("tools:wodup_get_schedule")
@pytest.mark.surface("tools:wodup_get_workout")
@pytest.mark.surface("tools:wodup_get_prs")
@pytest.mark.surface("tools:wodup_get_movement_history")
@pytest.mark.surface("web:GET /health")
def test_e2e_streamable_http_all_seven_tools_and_isolation(tmp_path: Path) -> None:
    """Real loopback uvicorn Streamable HTTP E2E across all 7 tools, isolation, and security guards."""
    token = "e" * 40
    settings = Settings(
        state_dir=tmp_path,
        session_key=os.urandom(32),
        trusted_person_header="x-fleet-person",
        public_url="https://wodup.connect.example.com",
        allowed_hosts=("127.0.0.1:*", "mcp.example.com"),
    )

    def _backend_factory(_pid: str, _sess: Any, _state: Any) -> _IdAwareBackend:
        return _IdAwareBackend(
            responses={
                "AthletePrsAndStats": REALISTIC_PRS_DATA,
                "SearchMovements": NOISY_SEARCH_MOVEMENTS_DATA,
            }
        )

    accounts = Accounts(settings, backend_factory=_backend_factory)
    assert accounts.publish_session("alice", user_agent="E2E-UA", cookies=SAMPLE_COOKIE, provider_user_id="user-101")

    app = build_http_app(
        settings,
        accounts=accounts,
        env={"MCP_BEARER_TOKEN": token, "WODUP_ALLOWED_HOSTS": "127.0.0.1:*,mcp.example.com"},
    )

    alice_headers = {
        "Host": "mcp.example.com",
        "Authorization": f"Bearer {token}",
        "X-Fleet-Person": "alice",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    bob_headers = {**alice_headers, "X-Fleet-Person": "bob"}

    with _live_server(app) as base_url, httpx.Client(base_url=base_url, timeout=10.0) as client:
        # Health endpoint works without bearer.
        health = client.get("/health", headers={"Host": "mcp.example.com"})
        assert health.status_code == 200
        assert health.json()["service"] == "wodup-mcp"

        # Security boundaries over real HTTP: missing bearer -> 401, bad Host -> 421, bad Origin -> 403.
        assert client.post("/mcp", headers={"Host": "mcp.example.com"}, json={}).status_code == 401
        assert client.post("/mcp", headers={**alice_headers, "Host": "evil.example.com"}, json={}).status_code == 421
        assert (
            client.post("/mcp", headers={**alice_headers, "Origin": "https://evil.example.com"}, json={}).status_code
            == 403
        )

        # tools/list exposes all 12 tools (7 read/link + 2 R2 Strength WOD + 3 WeighIn read/R2).
        tl = _rpc(client, alice_headers, "tools/list")
        assert [t["name"] for t in tl["result"]["tools"]] == [
            "wodup_status",
            "wodup_connect",
            "wodup_get_timeline",
            "wodup_get_schedule",
            "wodup_get_workout",
            "wodup_get_prs",
            "wodup_get_movement_history",
            "wodup_prepare_wod_log",
            "wodup_commit_wod_log",
            "wodup_get_weigh_ins",
            "wodup_prepare_weigh_in",
            "wodup_commit_weigh_in",
            "wodup_get_progress_photos",
        ]

        # 1. wodup_status(check=True)
        st = _unwrap_tool(
            _rpc(client, alice_headers, "tools/call", {"name": "wodup_status", "arguments": {"check": True}})
        )
        assert st["signed_in"] is True
        assert st["live_check"]["ok"] is True

        # 2. wodup_connect()
        cn = _unwrap_tool(_rpc(client, alice_headers, "tools/call", {"name": "wodup_connect", "arguments": {}}))
        assert cn["url"] == "https://wodup.connect.example.com/connections/"

        # 3. wodup_get_timeline (concise + detailed)
        for fmt in ("concise", "detailed"):
            tl_res = _unwrap_tool(
                _rpc(
                    client,
                    alice_headers,
                    "tools/call",
                    {
                        "name": "wodup_get_timeline",
                        "arguments": {"start_date": "2026-11-25", "end_date": "2026-12-01", "response_format": fmt},
                    },
                )
            )
            assert tl_res["count"] == 1
            assert tl_res["workouts"][0]["wod_id"] == "wod-501"

        # 4. wodup_get_schedule
        sc = _unwrap_tool(
            _rpc(
                client,
                alice_headers,
                "tools/call",
                {"name": "wodup_get_schedule", "arguments": {"start_date": "2026-12-01", "end_date": "2026-12-07"}},
            )
        )
        assert sc["count"] >= 1

        # 5. wodup_get_workout (also prove ToolResult text content is self-contained with IDs & details)
        wk_rpc = _rpc(
            client, alice_headers, "tools/call", {"name": "wodup_get_workout", "arguments": {"wod_id": "wod-501"}}
        )
        wk_text = wk_rpc["result"]["content"][0]["text"]
        assert "wod-501" in wk_text and "Back Squat" in wk_text
        wk = _unwrap_tool(wk_rpc)
        assert wk["wod_id"] == "wod-501"
        assert wk["current_user_can_log"] is True
        assert wk["components"][0]["workout_id"] == "wk-1"
        assert len(wk["components"]) >= 1

        # 6. wodup_get_prs (filtered + unfiltered)
        prs_all = _unwrap_tool(_rpc(client, alice_headers, "tools/call", {"name": "wodup_get_prs", "arguments": {}}))
        assert prs_all["heaviest_loads"][0]["movement_id"] == "2"
        prs_sq = _unwrap_tool(
            _rpc(client, alice_headers, "tools/call", {"name": "wodup_get_prs", "arguments": {"movement": "Squat"}})
        )
        assert len(prs_sq["heaviest_loads"]) == 1
        assert prs_sq["heaviest_loads"][0]["movement"] == "Back Squat"

        # 7a. wodup_get_movement_history by canonical name MUST resolve athlete's Back Squat (id="2"),
        # NOT custom gym variant "½ Back Squat" (id="204009") returned first by SearchMovements.
        mh_name = _unwrap_tool(
            _rpc(
                client,
                alice_headers,
                "tools/call",
                {"name": "wodup_get_movement_history", "arguments": {"movement": "Back Squat"}},
            )
        )
        assert mh_name["movement"]["id"] == "2"
        assert mh_name["movement"]["name"] == "Back Squat"
        assert len(mh_name["strength_prs"]) == 1
        assert len(mh_name["results"]) == 1

        # 7b. wodup_get_movement_history by numeric movement ID ("2") resolves directly.
        mh_id = _unwrap_tool(
            _rpc(
                client,
                alice_headers,
                "tools/call",
                {"name": "wodup_get_movement_history", "arguments": {"movement": "2"}},
            )
        )
        assert mh_id["movement"]["id"] == "2"
        assert len(mh_id["results"]) == 1

        # Negative test: invalid date returns typed invalid_argument envelope.
        bad = _unwrap_tool(
            _rpc(
                client,
                alice_headers,
                "tools/call",
                {"name": "wodup_get_timeline", "arguments": {"start_date": "not-a-date"}},
            )
        )
        assert bad["_isError"] is True
        assert bad["payload"]["error"]["code"] == "invalid_argument"

        # Multi-person isolation: bob (not connected) MUST fail closed.
        bob_tl = _unwrap_tool(_rpc(client, bob_headers, "tools/call", {"name": "wodup_get_timeline", "arguments": {}}))
        assert bob_tl["_isError"] is True
        assert bob_tl["payload"]["error"]["code"] in {"not_connected", "connection_disconnected"}


@pytest.mark.surface("web:GET /")
@pytest.mark.surface("web:GET /connections/")
@pytest.mark.surface("web:POST /connections/start")
@pytest.mark.surface("web:POST /connections/disconnect")
@pytest.mark.surface("web:GET /connect/{id}")
def test_e2e_connections_full_lifecycle_over_http(tmp_path: Path, monkeypatch: Any) -> None:
    """Real loopback uvicorn E2E for Connections UI, Relay authorization, suite nav, and disconnect barrier."""
    token = "f" * 40
    suite_json = json.dumps(
        {
            "name": "Connect",
            "apps": [
                {
                    "label": "WodUp",
                    "url": "https://wodup.connect.example.com/",
                    "section": "Accounts",
                    "groups": ["mcp-wodup"],
                }
            ],
        }
    )
    monkeypatch.setenv("SIGNIN_WINDOW_SUITE", suite_json)

    settings = Settings(
        state_dir=tmp_path,
        session_key=os.urandom(32),
        trusted_person_header="x-fleet-person",
        public_url="https://wodup.connect.example.com",
        login_url="http://wodup-mcp-login:8080",
        login_token="l" * 40,
        allowed_hosts=("127.0.0.1:*", "wodup.connect.example.com", "mcp.example.com"),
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

    active_ident: dict[str, Any] | None = None
    monkeypatch.setattr(auth, "identity", lambda _req: active_ident)
    monkeypatch.setattr(auth, "require_fresh", lambda _req, **_kw: None)

    app = build_http_app(
        settings,
        accounts=accounts,
        connections=conns,
        env={
            "MCP_BEARER_TOKEN": token,
            "WODUP_ALLOWED_HOSTS": "127.0.0.1:*,wodup.connect.example.com,mcp.example.com",
        },
    )

    browser_headers = {"Host": "wodup.connect.example.com"}
    mcp_headers = {
        "Host": "mcp.example.com",
        "Authorization": f"Bearer {token}",
        "X-Fleet-Person": "alice",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }

    with _live_server(app) as base_url, httpx.Client(base_url=base_url, follow_redirects=False, timeout=10.0) as client:
        # 1. GET / -> 303 /connections/
        root = client.get("/", headers=browser_headers)
        assert root.status_code == 303
        assert root.headers["location"] == "/connections/"

        # 2. Unauthenticated GET /connections/ -> 303 /connections/login with security headers.
        unauth = client.get("/connections/", headers=browser_headers)
        assert unauth.status_code == 303
        assert unauth.headers["location"] == "/connections/login?automatic=1"
        assert unauth.headers.get("x-frame-options") == "DENY"
        assert "no-store" in (unauth.headers.get("cache-control") or "")

        # 3. Signed-in GET /connections/ (not connected) -> 200 OK, neutral badge, Connect switcher.
        active_ident = {"sub": "u-1", "label": "Alice", "claims": {"person_id": "alice"}, "groups": ["mcp-wodup"]}
        idx = client.get("/connections/", headers=browser_headers)
        assert idx.status_code == 200
        assert "Not connected" in idx.text
        assert "Connect WodUp" in idx.text

        # 4. POST /connections/start CSRF guard: bad Origin -> 403, valid Origin -> 303 /connect/<id>.
        bad_origin = client.post(
            "/connections/start", headers={**browser_headers, "Origin": "https://evil.example.com"}
        )
        assert bad_origin.status_code == 403

        started = client.post(
            "/connections/start", headers={**browser_headers, "Origin": "https://wodup.connect.example.com"}
        )
        assert started.status_code == 303
        link_path = "/connect/" + started.headers["location"].split("/connect/", 1)[1]

        # 5. GET /connect/<id>: owner passes strict `decision is True` (200 OK); another user gets 404.
        owner_view = client.get(link_path, headers=browser_headers)
        assert owner_view.status_code == 200
        assert "This sign-in request is unavailable" not in owner_view.text

        active_ident = {"sub": "u-2", "label": "Bob", "claims": {"person_id": "bob"}, "groups": ["mcp-wodup"]}
        other_view = client.get(link_path, headers=browser_headers)
        assert other_view.status_code == 404
        assert "This sign-in request is unavailable" in other_view.text

        # 6. Complete sign-in as Alice -> on_signed_in returns "connected", page shows Connected, MCP works.
        active_ident = {"sub": "u-1", "label": "Alice", "claims": {"person_id": "alice"}, "groups": ["mcp-wodup"]}
        link_id = link_path.rsplit("/", 1)[-1]
        real_link = conns.relay.find(link_id, "127.0.0.1")
        assert not isinstance(real_link, str)
        assert conns.on_signed_in(real_link, {"user_agent": "E2E-UA", "cookies": SAMPLE_COOKIE}) == "connected"

        connected_idx = client.get("/connections/", headers=browser_headers)
        assert connected_idx.status_code == 200
        assert "Connected" in connected_idx.text
        assert "Disconnect" in connected_idx.text

        st = _unwrap_tool(_rpc(client, mcp_headers, "tools/call", {"name": "wodup_status", "arguments": {}}))
        assert st["signed_in"] is True

        # 7. POST /connections/disconnect clears session and blocks subsequent MCP reads.
        disc = client.post(
            "/connections/disconnect", headers={**browser_headers, "Origin": "https://wodup.connect.example.com"}
        )
        assert disc.status_code == 303
        assert disc.headers["location"] == "/connections/"

        after_disc = _unwrap_tool(
            _rpc(client, mcp_headers, "tools/call", {"name": "wodup_get_timeline", "arguments": {}})
        )
        assert after_disc["_isError"] is True
        assert after_disc["payload"]["error"]["code"] == "connection_disconnected"

    # Keep asyncio imported for any async helpers without unused-import lint errors.
    assert asyncio is not None


@pytest.mark.surface("tools:wodup_prepare_wod_log")
@pytest.mark.surface("tools:wodup_commit_wod_log")
def test_e2e_r2_strength_wod_prepare_commit_idempotency_and_guards(tmp_path: Path) -> None:
    """Real loopback uvicorn E2E for R2 prepare -> commit, replay idempotency, update merge, freeze & guards."""
    token = "a" * 40
    wod_for_write: dict[str, Any] = {
        "wod": {
            "id": "wod-503",
            "name": "Friday Strength & Conditioning",
            "occursOn": "2026-12-04",
            "publishAt": "2026-12-04T00:00:00Z",
            "currentUserCanLog": True,
            "gym": {
                "id": "gym-1",
                "name": "Harbour Strength",
                "slug": "harbour-strength",
                "timeZone": "Asia/Hong_Kong",
            },
            "classType": {"id": "ct-1", "name": "CrossFit"},
            "coachNotes": None,
            "wodComponents": [
                {
                    "id": "comp-a1",
                    "prefix": "A1",
                    "rowOrder": 0,
                    "name": "MAIN LIFTS",
                    "workout": {
                        "id": "wk-a1",
                        "type": "Strength",
                        "name": "Back Squat 4-4-4-4",
                        "description": "Back Squat 4-4-4-4",
                        "details": {"movements": [{"id": 2, "load": "80", "loadUnit": "kg", "reps": "4"}]},
                        "movements": [
                            {"id": "2", "name": "Back Squat", "slug": "back-squat", "category": "weightlifting"}
                        ],
                    },
                },
                {
                    "id": "comp-m1",
                    "prefix": "B1",
                    "rowOrder": 1,
                    "name": "FINISHER",
                    "workout": {
                        "id": "wk-m1",
                        "type": "RoundsForTime",
                        "name": "3 Rounds",
                        "description": "3 rounds for time",
                        "details": {},
                        "movements": [],
                    },
                },
            ],
            "results": [],
        }
    }

    private_existing_result: dict[str, Any] = {
        "result": {
            "id": "res-901",
            "type": "StrengthResult",
            "status": "completed",
            "scaling": "scaled",
            "visibility": "PRIVATE",
            "isAlternating": None,
            "prefix": "A1",
            "perceivedExertion": 8,
            "feeling": None,
            "doneOn": "2026-12-03",
            "doneAt": "2026-12-03T07:30:00Z",
            "timeZone": "Asia/Hong_Kong",
            "wodId": "wod-503",
            "wodComponentId": "comp-a1",
            "workoutId": "wk-a1",
            "gymId": "gym-1",
            "userId": "user-101",
            "notes": "Original private note",
            "details": {"rest": {"type": "fixed", "seconds": 120}, "sets": []},
        }
    }

    backends: dict[str, FakeBackend] = {}

    def _factory(pid: str, _sess: Any, _state: Any) -> FakeBackend:
        b = FakeBackend(
            responses={
                "WodDetail": wod_for_write,
                "AthletePrsAndStats": REALISTIC_PRS_DATA,
                "ResultDetail": private_existing_result,
            }
        )
        backends[pid] = b
        return b

    # 1. Writes OFF by default -> prepare returns write_disabled.
    settings_off = Settings(
        state_dir=tmp_path / "off",
        session_key=os.urandom(32),
        trusted_person_header="x-fleet-person",
        allowed_hosts=("127.0.0.1:*", "mcp.example.com"),
        writes_enabled=False,
    )
    accts_off = Accounts(settings_off, backend_factory=_factory)
    assert accts_off.publish_session("alice", user_agent="UA", cookies=SAMPLE_COOKIE)
    app_off = build_http_app(settings_off, accounts=accts_off, env={"MCP_BEARER_TOKEN": token})
    alice_h = {
        "Host": "mcp.example.com",
        "Authorization": f"Bearer {token}",
        "X-Fleet-Person": "alice",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    with _live_server(app_off) as url, httpx.Client(base_url=url, timeout=10.0) as client:
        denied = _unwrap_tool(
            _rpc(
                client,
                alice_h,
                "tools/call",
                {
                    "name": "wodup_prepare_wod_log",
                    "arguments": {
                        "wod_id": "wod-503",
                        "entries": [{"component": "A1", "sets": [{"reps": 4, "load": 80}]}],
                    },
                },
            )
        )
        assert denied["_isError"] is True
        assert denied["payload"]["error"]["code"] == "write_disabled"

    # 2. Writes ON: full prepare -> commit -> replay -> update full-merge -> cross-user refusal -> freeze.
    settings_on = Settings(
        state_dir=tmp_path / "on",
        session_key=os.urandom(32),
        trusted_person_header="x-fleet-person",
        allowed_hosts=("127.0.0.1:*", "mcp.example.com"),
        writes_enabled=True,
        daily_write_cap=10,
    )
    accts_on = Accounts(settings_on, backend_factory=_factory)
    assert accts_on.publish_session("alice", user_agent="UA", cookies=SAMPLE_COOKIE)
    assert accts_on.publish_session("bob", user_agent="UA", cookies=SAMPLE_COOKIE)
    app_on = build_http_app(settings_on, accounts=accts_on, env={"MCP_BEARER_TOKEN": token})
    bob_h = {**alice_h, "X-Fleet-Person": "bob"}

    with _live_server(app_on) as url, httpx.Client(base_url=url, timeout=10.0) as client:
        # Non-Strength component refused cleanly in prepare.
        non_str = _unwrap_tool(
            _rpc(
                client,
                alice_h,
                "tools/call",
                {
                    "name": "wodup_prepare_wod_log",
                    "arguments": {
                        "wod_id": "wod-503",
                        "entries": [{"component": "B1", "sets": [{"reps": 10, "load": 0}]}],
                    },
                },
            )
        )
        assert non_str["_isError"] is True
        assert non_str["payload"]["error"]["code"] == "invalid_argument"
        assert "RoundsForTime" in non_str["payload"]["error"]["next_step"]

        # Prepare Strength A1 -> preview includes prior best (80 kg x 6) and confirm_token.
        prep = _unwrap_tool(
            _rpc(
                client,
                alice_h,
                "tools/call",
                {
                    "name": "wodup_prepare_wod_log",
                    "arguments": {
                        "wod_id": "wod-503",
                        "entries": [{"component": "A1", "sets": [{"reps": 4, "load": 82.5}], "rpe": 8}],
                    },
                },
            )
        )
        assert prep["preview"]["visibility"] == "PROGRAM_COACHES"
        assert prep["preview"]["items"][0]["prior_best"]["load"] == 80.0
        ctok = prep["confirm_token"]

        # Bob cannot commit Alice's confirm_token.
        bob_commit = _unwrap_tool(
            _rpc(client, bob_h, "tools/call", {"name": "wodup_commit_wod_log", "arguments": {"confirm_token": ctok}})
        )
        assert bob_commit["_isError"] is True
        assert bob_commit["payload"]["error"]["code"] == "confirm_token_expired"

        # Alice commits -> CreateStrengthResult called ONCE with integer movementId=2.
        committed = _unwrap_tool(
            _rpc(client, alice_h, "tools/call", {"name": "wodup_commit_wod_log", "arguments": {"confirm_token": ctok}})
        )
        assert committed["committed_count"] == 1
        assert committed["replayed"] is False
        assert len(backends["alice"].mutations) == 1
        mut_op, mut_vars = backends["alice"].mutations[0]
        assert mut_op == "CreateStrengthResult"
        assert isinstance(mut_vars["input"]["result"]["details"], str)
        assert json.loads(mut_vars["input"]["result"]["details"])["sets"][0]["movementId"] == 2

        # Replaying same confirm_token returns recorded receipt WITHOUT a second mutation.
        replayed = _unwrap_tool(
            _rpc(client, alice_h, "tools/call", {"name": "wodup_commit_wod_log", "arguments": {"confirm_token": ctok}})
        )
        assert replayed["replayed"] is True
        assert len(backends["alice"].mutations) == 1

        # Existing result present on A1: prepare without existing_result_id refuses silent overwrite.
        wod_for_write["wod"]["results"] = [{"id": "res-901", "wodComponentId": "comp-a1", "type": "StrengthResult"}]
        dup_refused = _unwrap_tool(
            _rpc(
                client,
                alice_h,
                "tools/call",
                {
                    "name": "wodup_prepare_wod_log",
                    "arguments": {
                        "wod_id": "wod-503",
                        "entries": [{"component": "A1", "sets": [{"reps": 4, "load": 85}]}],
                    },
                },
            )
        )
        assert dup_refused["_isError"] is True
        assert "existing_result_id" in dup_refused["payload"]["error"]["next_step"]

        # Passing existing_result_id prepares an UPDATE that preserves PRIVATE visibility, scaled, doneOn, rest & notes.
        prep_upd = _unwrap_tool(
            _rpc(
                client,
                alice_h,
                "tools/call",
                {
                    "name": "wodup_prepare_wod_log",
                    "arguments": {
                        "wod_id": "wod-503",
                        "entries": [
                            {"component": "A1", "sets": [{"reps": 4, "load": 85}], "existing_result_id": "res-901"}
                        ],
                    },
                },
            )
        )
        assert prep_upd["preview"]["items"][0]["action"] == "update"
        upd_commit = _unwrap_tool(
            _rpc(
                client,
                alice_h,
                "tools/call",
                {"name": "wodup_commit_wod_log", "arguments": {"confirm_token": prep_upd["confirm_token"]}},
            )
        )
        assert upd_commit["committed_count"] == 1
        upd_op, upd_vars = backends["alice"].mutations[-1]
        assert upd_op == "UpdateStrengthResult"
        patch = upd_vars["input"]["patch"]
        assert patch["visibility"] == "PRIVATE"
        assert patch["scaling"] == "scaled"
        assert patch["doneOn"] == "2026-12-03"
        assert patch["doneAt"] == "2026-12-03T07:30:00Z"
        assert patch["notes"] == "Original private note"
        assert patch["perceivedExertion"] == 8
        assert isinstance(patch["details"], str)
        assert json.loads(patch["details"])["rest"] == {"type": "fixed", "seconds": 120}

        # Operator freeze immediately blocks further prepares/commits.
        settings_on.freeze_path.write_text("frozen\n", encoding="utf-8")
        frozen = _unwrap_tool(
            _rpc(
                client,
                alice_h,
                "tools/call",
                {
                    "name": "wodup_prepare_wod_log",
                    "arguments": {
                        "wod_id": "wod-503",
                        "entries": [
                            {"component": "A1", "sets": [{"reps": 4, "load": 85}], "existing_result_id": "res-901"}
                        ],
                    },
                },
            )
        )
        assert frozen["_isError"] is True
        assert frozen["payload"]["error"]["code"] == "write_disabled"


@pytest.mark.surface("tools:wodup_get_weigh_ins")
@pytest.mark.surface("tools:wodup_prepare_weigh_in")
@pytest.mark.surface("tools:wodup_commit_weigh_in")
@pytest.mark.surface("tools:wodup_get_progress_photos")
def test_e2e_weigh_ins_read_prepare_commit_and_update(tmp_path: Path) -> None:
    """Real loopback uvicorn E2E for R0 weigh-in read + R2 prepare -> commit create & update."""
    token = "b" * 40
    backends: dict[str, FakeBackend] = {}

    def _factory(pid: str, _sess: Any, _state: Any) -> FakeBackend:
        b = FakeBackend()
        backends[pid] = b
        return b

    settings = Settings(
        state_dir=tmp_path / "wi",
        session_key=os.urandom(32),
        trusted_person_header="x-fleet-person",
        allowed_hosts=("127.0.0.1:*", "mcp.example.com"),
        writes_enabled=True,
    )
    accts = Accounts(settings, backend_factory=_factory)
    assert accts.publish_session("alice", user_agent="UA", cookies=SAMPLE_COOKIE)
    app = build_http_app(settings, accounts=accts, env={"MCP_BEARER_TOKEN": token})
    alice_h = {
        "Host": "mcp.example.com",
        "Authorization": f"Bearer {token}",
        "X-Fleet-Person": "alice",
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    with _live_server(app) as url, httpx.Client(base_url=url, timeout=10.0) as client:
        listed = _unwrap_tool(_rpc(client, alice_h, "tools/call", {"name": "wodup_get_weigh_ins", "arguments": {}}))
        assert listed["count"] == 1
        assert listed["weigh_ins"][0]["id"] == "wi-100"

        prep = _unwrap_tool(
            _rpc(
                client,
                alice_h,
                "tools/call",
                {
                    "name": "wodup_prepare_weigh_in",
                    "arguments": {"weight": 83.4, "body_fat_percent": 14.7, "notes": "Withings"},
                },
            )
        )
        assert prep["confirm_token"].startswith("wwin_")
        committed = _unwrap_tool(
            _rpc(
                client,
                alice_h,
                "tools/call",
                {"name": "wodup_commit_weigh_in", "arguments": {"confirm_token": prep["confirm_token"]}},
            )
        )
        assert committed["status"] == "created"
        assert committed["weigh_in"]["weight"] == 83.4
        assert len(backends["alice"].mutations) == 1
        assert backends["alice"].mutations[0][0] == "CreateWeighIn"

        photos = _unwrap_tool(
            _rpc(client, alice_h, "tools/call", {"name": "wodup_get_progress_photos", "arguments": {}})
        )
        assert photos["count"] == 1
        assert photos["photos"][0]["id"] == "pp-100"
        assert photos["photos"][0]["url"] == "https://cdn.example.com/photos/pp-100.jpg"
