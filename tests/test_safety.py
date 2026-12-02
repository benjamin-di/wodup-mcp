"""Structural safety tests: single network module, allowlists, read-only GraphQL, and no browser imports in server."""

from __future__ import annotations

import ast
from pathlib import Path

import httpx
import pytest
from fixtures import SAMPLE_COOKIE

from wodup_mcp.errors import WodupError
from wodup_mcp.graphql import (
    OPERATIONS,
    WRITE_OPERATIONS,
    normalize_movement_history,
    normalize_progress_photos,
    normalize_wod_detail,
)
from wodup_mcp.session import LocalSession
from wodup_mcp.site import ALLOWED_HOSTS, ALLOWED_PATHS, WodupGraphQLClient, check_target
from wodup_mcp.state import StateStore

SRC_ROOT = Path(__file__).resolve().parents[1] / "src" / "wodup_mcp"
NETWORK_MODULES = {"httpx", "requests", "aiohttp", "urllib3", "http.client"}
FORBIDDEN_SERVER_IMPORTS = {"wodup_login", "patchright", "playwright"}


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
                found.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.add(node.module.split(".")[0])
    return found


def test_only_site_imports_network_clients() -> None:
    for py_file in sorted(SRC_ROOT.glob("*.py")):
        imports = _imported_modules(py_file)
        if py_file.name == "site.py":
            assert "httpx" in imports
            continue
        assert not (imports & NETWORK_MODULES), f"{py_file.name} imports network client: {imports & NETWORK_MODULES}"


def test_serving_package_never_imports_login_or_browser() -> None:
    for py_file in sorted(SRC_ROOT.glob("*.py")):
        if py_file.name == "cli.py":
            # cli.py lazily imports wodup_login inside _login() only.
            continue
        imports = _imported_modules(py_file)
        assert not (imports & FORBIDDEN_SERVER_IMPORTS), f"{py_file.name} imports {imports & FORBIDDEN_SERVER_IMPORTS}"


def test_allowlists_pinned() -> None:
    assert set(ALLOWED_HOSTS) == {"www.wodup.com"}
    assert set(ALLOWED_PATHS) == {"/api/graphql"}


@pytest.mark.parametrize(
    "url",
    [
        "http://www.wodup.com/api/graphql",
        "https://evil.example.com/api/graphql",
        "https://www.wodup.com/settings/api",
        "https://api.wodup.com/api/public/athletes",
        "https://127.0.0.1/api/graphql",
    ],
)
def test_check_target_refuses_off_allowlist(url: str) -> None:
    with pytest.raises(WodupError) as exc:
        check_target(url)
    assert exc.value.code == "internal_error"


def test_all_graphql_operations_are_read_only() -> None:
    for name, doc in OPERATIONS.items():
        stripped = doc.lstrip().lower()
        assert stripped.startswith("query "), f"operation {name} is not a read-only query"
        assert "mutation " not in stripped, f"operation {name} contains a mutation"


def test_write_operations_strictly_allowlisted_and_no_destructive_mutations() -> None:
    assert set(WRITE_OPERATIONS) == {"CreateStrengthResult", "UpdateStrengthResult", "CreateWeighIn", "UpdateWeighIn"}
    forbidden = ("delete", "stripe", "paypal", "gymadmin", "password", "apikey", "subscription", "impersonat")
    for name, doc in WRITE_OPERATIONS.items():
        stripped = doc.lstrip().lower()
        assert stripped.startswith("mutation "), f"write operation {name} is not a mutation"
        for bad in forbidden:
            assert bad not in stripped, f"write operation {name} contains forbidden token {bad!r}"


def test_client_refuses_redirects_and_pauses_on_429(tmp_path: Path) -> None:
    session = LocalSession(tmp_path / "session.json")
    session.write(user_agent="TestUA/1.0", cookies=SAMPLE_COOKIE)
    state = StateStore(tmp_path, budget=10)

    def redirect_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example.com/"})

    client = WodupGraphQLClient(session, state, pace_seconds=0, transport=httpx.MockTransport(redirect_handler))
    with pytest.raises(WodupError) as exc:
        client.execute("CurrentUserProfile")
    assert exc.value.code == "upstream_error"

    def rate_limit_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, headers={"Retry-After": "120"})

    client_429 = WodupGraphQLClient(session, state, pace_seconds=0, transport=httpx.MockTransport(rate_limit_handler))
    with pytest.raises(WodupError) as exc2:
        client_429.execute("CurrentUserProfile")
    assert exc2.value.code == "rate_limited"
    assert state.snapshot()["paused_until"] is not None


def test_mutation_timeout_returns_outcome_unknown_and_validation_returns_rejected(tmp_path: Path) -> None:
    session = LocalSession(tmp_path / "session.json")
    session.write(user_agent="TestUA/1.0", cookies=SAMPLE_COOKIE)
    state = StateStore(tmp_path, budget=10)

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out after commit")

    client_to = WodupGraphQLClient(session, state, pace_seconds=0, transport=httpx.MockTransport(timeout_handler))
    with pytest.raises(WodupError) as exc:
        client_to.execute_mutation("CreateStrengthResult", {"input": {"result": {}}})
    assert exc.value.code == "outcome_unknown"
    assert exc.value.payload()["retryable"] is False

    def validation_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"errors": [{"message": "invalid scaling value"}]})

    client_val = WodupGraphQLClient(session, state, pace_seconds=0, transport=httpx.MockTransport(validation_handler))
    with pytest.raises(WodupError) as exc2:
        client_val.execute_mutation("CreateStrengthResult", {"input": {"result": {}}})
    assert exc2.value.code == "rejected"
    assert "invalid scaling value" not in exc2.value.payload()["next_step"]

    # Partial data + errors, internal/timeout errors, and HTTP 408 must map to outcome_unknown.
    def partial_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"data": {"createResult": {"result": {"id": "1"}}}, "errors": [{"message": "err"}]}
        )

    client_part = WodupGraphQLClient(session, state, pace_seconds=0, transport=httpx.MockTransport(partial_handler))
    with pytest.raises(WodupError) as exc3:
        client_part.execute_mutation("CreateStrengthResult", {"input": {"result": {}}})
    assert exc3.value.code == "outcome_unknown"

    def http408_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(408, text="timeout")

    client_408 = WodupGraphQLClient(session, state, pace_seconds=0, transport=httpx.MockTransport(http408_handler))
    with pytest.raises(WodupError) as exc4:
        client_408.execute_mutation("CreateStrengthResult", {"input": {"result": {}}})
    assert exc4.value.code == "outcome_unknown"


def test_persistent_client_cookie_isolation_and_token_bucket_pacing(tmp_path: Path) -> None:
    session = LocalSession(tmp_path / "session.json")
    session.write(user_agent="TestUA/1.0", cookies=SAMPLE_COOKIE)
    state = StateStore(tmp_path, budget=10)
    seen_cookies: list[str] = []
    slept: list[float] = []
    now = {"t": 100.0}

    def fake_clock() -> float:
        return now["t"]

    def fake_sleep(dt: float) -> None:
        slept.append(dt)
        now["t"] += dt

    def handler(request: httpx.Request) -> httpx.Response:
        seen_cookies.append(request.headers.get("cookie", ""))
        return httpx.Response(
            200,
            headers={"Set-Cookie": "leaked_server_cookie=evil; Path=/"},
            json={"data": {"currentUser": {"id": "user-101"}}},
        )

    client = WodupGraphQLClient(
        session,
        state,
        pace_seconds=0.5,
        pace_burst=2,
        sleep=fake_sleep,
        clock=fake_clock,
        transport=httpx.MockTransport(handler),
    )
    try:
        # First 2 calls fit in the burst (0 sleep); 3rd call waits ~0.5s.
        client.execute("CurrentUserProfile")
        client.execute("CurrentUserProfile")
        assert slept == []
        client.execute("CurrentUserProfile")
        assert len(slept) == 1 and abs(slept[0] - 0.5) < 1e-6
        # Set-Cookie from response must never be persisted into subsequent requests.
        assert all("leaked_server_cookie" not in c for c in seen_cookies)
        assert all("session_token=" in c for c in seen_cookies)
        assert client._client is not None and len(client._client.cookies) == 0
    finally:
        client.close()


def test_movement_video_links_normalized_deduped_and_sanitized() -> None:
    wod = {
        "id": "wod-900",
        "name": "Demo WOD",
        "occursOn": "2026-12-02",
        "wodComponents": [
            {
                "id": "comp-1",
                "prefix": "A1",
                "workout": {
                    "id": "wk-1",
                    "type": "Strength",
                    "name": "Back Squat",
                    "movements": [
                        {
                            "id": "2",
                            "name": "Back Squat",
                            "slug": "back-squat",
                            "category": "weightlifting",
                            "currentUserMovementOverlays": [
                                {
                                    "videosArray": [
                                        {"provider": "gym", "service": "youtube", "videoId": "abc123XYZ_9"},
                                    ]
                                }
                            ],
                            "videosArray": [
                                {"provider": "yt", "service": "youtube", "videoId": "abc123XYZ_9"},
                                {"provider": None, "service": "vimeo", "videoId": "987654321"},
                                {"provider": "evil", "service": "youtube", "videoId": "../evil?x=1"},
                                {"provider": "other", "service": "tiktok", "videoId": "123456"},
                            ],
                        }
                    ],
                },
            }
        ],
        "results": [],
    }
    detail = normalize_wod_detail(wod)
    vids = detail["components"][0]["movements"][0]["videos"]
    assert vids == [
        {"url": "https://www.youtube.com/watch?v=abc123XYZ_9", "service": "youtube", "provider": "gym"},
        {"url": "https://vimeo.com/987654321", "service": "vimeo"},
    ]

    hist = normalize_movement_history(
        {"id": "2", "name": "Back Squat"},
        {
            "strengthPrsForMovement": [
                {
                    "movement": {
                        "id": "2",
                        "videosArray": [{"provider": "cf", "service": "youtube", "videoId": "def456"}],
                    }
                }
            ],
            "resultsForMovement": [],
        },
    )
    assert hist["movement"]["videos"] == [
        {"url": "https://www.youtube.com/watch?v=def456", "service": "youtube", "provider": "cf"}
    ]


def test_movement_analytics_and_progress_photos_normalization() -> None:
    hist = normalize_movement_history(
        {"id": "2", "name": "Back Squat"},
        {
            "strengthPrsForMovement": [],
            "resultsForMovement": [
                {
                    "id": "r1",
                    "doneOn": "2026-10-16",
                    "outputs": [
                        {"reps": 4, "load": 82.5, "loadUnit": "kg"},
                        {"reps": 10, "load": 65.0, "loadUnit": "kg"},
                    ],
                },
                {
                    "id": "r2",
                    "doneOn": "2026-10-09",
                    "outputs": [{"reps": 6, "load": 72.5, "loadUnit": "kg"}],
                },
            ],
        },
    )
    assert hist["analytics"] == {
        "total_workouts": 2,
        "total_reps": 20,
        "total_volume": 1415.0,
        "volume_unit": "kg",
        "best_est_1rm": 93.5,
    }
    assert hist["results"][0]["est_1rm"] == 93.5
    assert hist["results"][1]["est_1rm"] == 87.0

    photos = normalize_progress_photos(
        {
            "progressPhotos": [
                {
                    "id": "p1",
                    "takenOn": "2026-09-04",
                    "angle": "front",
                    "visibility": "COACHES",
                    "createdByUser": {"name": "Coach Taylor"},
                    "gym": {"name": "Harbour Strength"},
                    "image": {
                        "url": "https://cdn.example.com/1.jpg",
                        "thumbnail": "javascript:alert(1)",
                        "width": 1000,
                        "height": 1500,
                    },
                }
            ]
        }
    )
    assert photos["count"] == 1
    assert photos["photos"][0]["url"] == "https://cdn.example.com/1.jpg"
    assert "thumbnail_url" not in photos["photos"][0]
