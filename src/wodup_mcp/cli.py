"""The ``wodup-mcp`` CLI.

wodup-mcp               serve over stdio for local MCP clients (Claude Code, Claude Desktop, Cursor, ...)
wodup-mcp serve         serve over streamable HTTP at http://HOST:PORT/mcp (requires MCP_BEARER_TOKEN)
wodup-mcp login         open WodUp in a real browser window so you can sign in; saves the session for the server
wodup-mcp logout        delete the saved session and browser profile
wodup-mcp status        show saved session and today's UTC budget (makes no network calls)
wodup-mcp health        exit 0 when the HTTP server's /health responds 200 (container health checks)
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import urllib.request

from . import __version__
from .config import ConfigError, Settings
from .logs import SafeParser, diagnostic, setup


def main(argv: list[str] | None = None) -> int:
    setup()
    try:
        return command(argv)
    except ConfigError as error:
        diagnostic(str(error))
        return 2
    except (OSError, ValueError, OverflowError) as error:
        diagnostic(f"Check command configuration and local state ({type(error).__name__})")
        return 1


def command(argv: list[str] | None = None) -> int:
    parser = SafeParser(
        prog="wodup-mcp",
        description="MCP server for WodUp workout history, schedules, PRs, and R2 Strength WOD logging.",
    )
    parser.add_argument("--version", action="version", version=f"wodup-mcp {__version__}")
    commands = parser.add_subparsers(dest="command")

    serve = commands.add_parser("serve", help="serve over streamable HTTP (requires MCP_BEARER_TOKEN)")
    serve.add_argument("--host", default="127.0.0.1", help="address to listen on (default 127.0.0.1)")
    serve.add_argument("--port", type=int, default=8000, help="port to listen on (default 8000)")

    login = commands.add_parser("login", help="sign in to WodUp in a browser window")
    login.add_argument(
        "--browser",
        choices=("chrome", "chromium"),
        default="chrome",
        help="installed Google Chrome (default) or patchright Chromium",
    )
    commands.add_parser("logout", help="delete the saved session and browser profile")
    commands.add_parser("status", help="show saved session and today's UTC budget")
    commands.add_parser("freeze", help="immediately disable all WodUp writes until unfrozen")
    commands.add_parser("unfreeze", help="re-enable WodUp writes (when WODUP_WRITES_ENABLED=1)")

    health = commands.add_parser("health", help="check the HTTP server's /health")
    health.add_argument("--url", default="http://127.0.0.1:8000/health")

    options = parser.parse_args(list(sys.argv[1:] if argv is None else argv))

    if options.command == "health":
        return _health(options.url)

    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        diagnostic(f"wodup-mcp: {exc}")
        return 2

    if options.command == "login":
        return _login(settings, options.browser)
    if options.command == "logout":
        return _logout(settings)
    if options.command == "status":
        return _status(settings)
    if options.command == "freeze":
        return _freeze(settings)
    if options.command == "unfreeze":
        return _unfreeze(settings)

    from .auth import AuthConfigError
    from .server import serve_http, serve_stdio

    try:
        if options.command == "serve":
            serve_http(settings, host=options.host, port=options.port)
        else:
            serve_stdio(settings)
    except AuthConfigError as exc:
        diagnostic(f"wodup-mcp: {exc}")
        return 1
    return 0


def _health(url: str) -> int:
    try:
        with urllib.request.urlopen(url, timeout=5) as response:  # noqa: S310
            return 0 if response.status == 200 else 1
    except OSError:
        return 1


def _login(settings: Settings, browser: str) -> int:
    try:
        from wodup_login.window import WindowClosed, sign_in
    except ImportError:
        diagnostic(
            'wodup-mcp: signing in needs the login extra: run `uvx --from "wodup-mcp[login]" wodup-mcp login` '
            "(or in a checkout: `uv run --extra login wodup-mcp login`)."
        )
        return 2
    from .session import LocalSession, SessionError

    profile = settings.state_dir / "browser"
    profile.mkdir(parents=True, exist_ok=True, mode=0o700)
    print(f"Opening {settings.base_url}/login in a browser window. Complete sign-in yourself.")
    try:
        result = asyncio.run(
            sign_in(
                profile=str(profile),
                channel="chrome" if browser == "chrome" else None,
            )
        )
    except WindowClosed:
        diagnostic("wodup-mcp: browser window closed before sign-in completed.")
        return 1
    session = LocalSession(settings.session_path, session_key=settings.session_key)
    try:
        session.write(
            user_agent=str(result.get("user_agent") or ""),
            cookies=list(result.get("cookies") or []),
            provider_user_id=str(result.get("provider_user_id") or "") or None,
            account_hint=str(result.get("account_hint") or "") or None,
        )
    except SessionError as exc:
        diagnostic(f"wodup-mcp: {exc}")
        return 1
    print("WodUp session saved.")
    return 0


def _logout(settings: Settings) -> int:
    from .service import Accounts

    accounts = Accounts(settings)
    accounts.disconnect("default")
    profile = settings.state_dir / "browser"
    if profile.exists():
        shutil.rmtree(profile, ignore_errors=True)
    print("WodUp session cleared.")
    return 0


def _status(settings: Settings) -> int:
    from .service import Accounts

    svc = Accounts(settings).for_person("default")
    print(json.dumps(svc.status(check=False), indent=2))
    return 0


def _freeze(settings: Settings) -> int:
    from .fsio import atomic_write_bytes

    settings.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    atomic_write_bytes(settings.freeze_path, b"frozen\n")
    print(f"WodUp writes frozen ({settings.freeze_path}).")
    return 0


def _unfreeze(settings: Settings) -> int:
    settings.freeze_path.unlink(missing_ok=True)
    print("WodUp writes unfrozen.")
    return 0
