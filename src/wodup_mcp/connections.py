"""Hosted Connections UI built on ``mcp-account-kit`` (``PersonalConnections`` + ``BrowserRoutes``)."""

from __future__ import annotations

from mcp_account_kit.connections import (
    BrowserRoutes,
    ConnectionsConfigError,
    PersonalConnections,
    PersonalConnectionsConfig,
    _host_allowed,
    configured_browser_auth,
    subject_person_id,
)
from signin_window.client import LoginClient
from signin_window.connections import PageIdentity
from signin_window.oidc import BrowserAuth

from .build_identity import BUILD
from .config import ConfigError, Settings
from .service import Accounts


def page_identity() -> PageIdentity:
    return PageIdentity(BUILD.service, BUILD.version, BUILD.source_revision)


def _connections_config(settings: Settings) -> PersonalConnectionsConfig:
    if not settings.people_mode or settings.session_key is None:
        raise ConfigError("Connections requires people mode and WODUP_SESSION_KEY")
    if not settings.public_url or not settings.login_url or not settings.login_token:
        raise ConfigError("Connections requires WODUP_PUBLIC_URL, WODUP_LOGIN_URL, and WODUP_LOGIN_TOKEN")
    return PersonalConnectionsConfig(
        service_name="wodup",
        display_name="WodUp",
        intro_text="Sign in to WodUp in a private browser window. Nothing is typed or clicked for you.",
        env_prefix="WODUP",
        public_url=settings.public_url,
        login_url=settings.login_url,
        login_token=settings.login_token,
        state_dir=settings.state_dir,
        subject_mode=settings.subject_mode,
        page_identity=page_identity(),
    )


def configured_auth(settings: Settings, env: dict[str, str] | None = None) -> tuple[BrowserAuth, str | None]:
    if not settings.public_url:
        raise ConfigError("WODUP_PUBLIC_URL is required for Connections")
    cfg = PersonalConnectionsConfig(
        service_name="wodup",
        display_name="WodUp",
        intro_text="Sign in to WodUp in a private browser window. Nothing is typed or clicked for you.",
        env_prefix="WODUP",
        public_url=settings.public_url,
        login_url=settings.login_url or "",
        login_token=settings.login_token or "",
        state_dir=settings.state_dir,
        subject_mode=settings.subject_mode,
        page_identity=page_identity(),
    )
    try:
        return configured_browser_auth(cfg, env)
    except ConnectionsConfigError as exc:
        raise ConfigError(str(exc)) from None


class Connections(PersonalConnections):
    """OIDC-guarded personal-only Connections page + ``signin-window`` Relay wired to ``Accounts``."""

    def __init__(
        self,
        accounts: Accounts,
        *,
        auth: BrowserAuth | None = None,
        claim: str | None = "person_id",
        client: LoginClient | None = None,
    ) -> None:
        self.accounts = accounts
        self.settings = accounts.settings
        config = _connections_config(self.settings)
        try:
            super().__init__(accounts, config, auth=auth, claim=claim, client=client)
        except ConnectionsConfigError as exc:
            raise ConfigError(str(exc)) from None


__all__ = [
    "BrowserRoutes",
    "Connections",
    "_host_allowed",
    "configured_auth",
    "page_identity",
    "subject_person_id",
]
