"""Hosted sign-in service built on ``mcp-account-kit`` + ``signin-window``."""

from __future__ import annotations

import logging
from typing import Any

from mcp_account_kit.login import (
    CHROME_POLICY_DIR,
    LoginServiceConfig,
    PolicyMissing,
    chrome_policy_installed,
    run_login_browser,
    serve_login_app,
)
from signin_window.service import Window

from wodup_mcp.logs import diagnostic, setup

from .window import sign_in

log = logging.getLogger("wodup-login")


def policy_installed() -> bool:
    """True when Google Chrome's managed policy directory carries the lock-down policy."""
    return chrome_policy_installed((CHROME_POLICY_DIR,))


def _config() -> LoginServiceConfig:
    return LoginServiceConfig(
        service_name="wodup",
        env_prefix="WODUP",
        sign_in_fn=sign_in,
        policy_dirs=(CHROME_POLICY_DIR,),
    )


async def run_browser(window: Window) -> dict[str, Any]:
    """Open WodUp in a throwaway, locked-down browser on the window's virtual display."""
    if not policy_installed():
        log.error("no sign-in window: the managed Google Chrome policy is not installed")
        raise PolicyMissing()
    return await run_login_browser(window, _config())


def serve() -> None:
    serve_login_app(_config(), diagnostic_fn=diagnostic)


def main() -> None:
    serve_login_app(_config(), log_setup_fn=setup, diagnostic_fn=diagnostic)


__all__ = ["CHROME_POLICY_DIR", "PolicyMissing", "main", "policy_installed", "run_browser", "serve"]
