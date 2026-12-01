"""Static safety checks for ``wodup_login``: human-only browser window never clicks, types, or fills."""

from __future__ import annotations

import ast
from pathlib import Path

from wodup_login.window import DOCUMENT_HOSTS, allowed_document, allowed_document_hosts, session_cookies

LOGIN_ROOT = Path(__file__).resolve().parents[1] / "src" / "wodup_login"
FORBIDDEN_CALLS = {
    "click",
    "dblclick",
    "fill",
    "type",
    "press",
    "press_sequentially",
    "check",
    "uncheck",
    "select_option",
    "tap",
    "keyboard",
    "mouse",
    "dispatch_event",
    "set_input_files",
}


def test_login_window_never_automates_user_input() -> None:
    for py_file in sorted(LOGIN_ROOT.glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_CALLS:
                raise AssertionError(f"{py_file.name} uses forbidden automation attribute {node.attr!r}")


def test_document_host_allowlist_defaults_to_wodup_only() -> None:
    assert DOCUMENT_HOSTS == ("wodup.com",)
    assert allowed_document("https://www.wodup.com/login")
    assert allowed_document("https://wodup.com/timeline")
    assert not allowed_document("http://www.wodup.com/login")
    assert not allowed_document("https://evil.example.com/login")
    assert not allowed_document("https://appleid.apple.com/auth")

    sso_hosts = allowed_document_hosts({"WODUP_LOGIN_ALLOW_SSO": "apple"})
    assert allowed_document("https://appleid.apple.com/auth", hosts=sso_hosts)
    assert not allowed_document("https://facebook.com/login", hosts=sso_hosts)


def test_session_cookies_filters_non_wodup_domains() -> None:
    filtered = session_cookies(
        [
            {"name": "session_token", "value": "abc", "domain": ".wodup.com"},
            {"name": "other", "value": "xyz", "domain": ".google.com"},
        ]
    )
    assert [c["name"] for c in filtered] == ["session_token"]
