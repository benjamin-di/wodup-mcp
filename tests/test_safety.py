"""Structural safety tests: single network module, allowlists, read-only GraphQL, and no browser imports in server."""

from __future__ import annotations

import ast
from pathlib import Path

import httpx
import pytest
from fixtures import SAMPLE_COOKIE

from wodup_mcp.errors import WodupError
from wodup_mcp.graphql import OPERATIONS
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
