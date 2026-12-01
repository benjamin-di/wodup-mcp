"""Hosted Connections UI built on ``signin-window`` (``BrowserAuth`` + ``Relay`` + ``LoginClient``).

Personal-only (never shared): only the authenticated OIDC owner can start a sign-in window or disconnect
their own WodUp connection. Uses ``account-connections`` durable disconnect barriers and attempt fencing.
"""

from __future__ import annotations

import hashlib
import os
from typing import Any
from urllib.parse import urlsplit

from account_connections.people import Identity
from signin_window.client import LoginClient
from signin_window.connections import PageIdentity, badge
from signin_window.connections import page as connection_page
from signin_window.oidc import BrowserAuth, OIDCConfig
from signin_window.page import PageText
from signin_window.relay import AttemptContext, LinkLimited, Relay
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

from .build_identity import BUILD
from .config import ConfigError, Settings
from .service import Accounts


def page_identity() -> PageIdentity:
    return PageIdentity(BUILD.service, BUILD.version, BUILD.source_revision)


def subject_person_id(issuer: str, subject: str) -> str:
    """Stable, filesystem-safe person identifier derived from immutable ``(issuer, subject)``."""
    digest = hashlib.sha256(f"{issuer.rstrip('/')}\0{subject}".encode()).hexdigest()[:24]
    return f"sub-{digest}"


def configured_auth(settings: Settings, env: dict[str, str] | None = None) -> tuple[BrowserAuth, str | None]:
    source = os.environ if env is None else env
    if not settings.public_url:
        raise ConfigError("WODUP_PUBLIC_URL is required for Connections")
    try:
        claim = None if settings.subject_mode else source.get("WODUP_CONNECTIONS_ACCOUNT_CLAIM", "person_id")
        auth = BrowserAuth(
            OIDCConfig(
                source["WODUP_CONNECTIONS_ISSUER"].rstrip("/"),
                source["WODUP_CONNECTIONS_CLIENT_ID"],
                settings.public_url,
                settings.state_dir / "browser-sessions",
                cookie_name="__Host-wodup-connections",
                required_group=source.get("WODUP_CONNECTIONS_GROUP", "mcp-wodup"),
                claim_names=() if claim is None else (claim,),
            ),
            identity=page_identity(),
            home="/connections/",
        )
        return auth, claim
    except (ValueError, KeyError, OSError):
        raise ConfigError(
            "Configure WODUP_CONNECTIONS_ISSUER and WODUP_CONNECTIONS_CLIENT_ID for browser sign-in"
        ) from None


class Connections:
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
        if not self.settings.people_mode or self.settings.session_key is None:
            raise ConfigError("Connections requires people mode and WODUP_SESSION_KEY")
        if not self.settings.public_url or not self.settings.login_url or not self.settings.login_token:
            raise ConfigError("Connections requires WODUP_PUBLIC_URL, WODUP_LOGIN_URL, and WODUP_LOGIN_TOKEN")
        if auth is None:
            auth, claim = configured_auth(self.settings)
        self.auth = auth
        self.claim = claim
        self.prefix = urlsplit(self.settings.public_url).path.rstrip("/")
        self.path = self.prefix + "/connections/"
        self.client = client or LoginClient(self.settings.login_url, self.settings.login_token)
        self.relay = Relay(
            self.client,
            self.settings.public_url + "/connect",
            authorize=self.authorize,
            on_signed_in=self.on_signed_in,
            text=PageText(service="WodUp", reconnect=True),
        )

    def _person_id(self, ident: dict[str, Any]) -> str:
        if self.settings.subject_mode:
            return subject_person_id(self.auth.config.issuer, str(ident.get("sub") or ""))
        raw_claims = ident.get("claims")
        claims: dict[str, Any] = raw_claims if isinstance(raw_claims, dict) else {}
        claim_val = claims.get(self.claim or "person_id") or ident.get(self.claim or "person_id")
        if not claim_val:
            raise ConfigError("OIDC session missing person_id claim")
        return str(claim_val)

    def _identity(self, ident: dict[str, Any]) -> Identity:
        return Identity(self.auth.config.issuer, str(ident.get("sub") or ""))

    def authorize(self, connection: Any, link: Any, _action: str) -> Any:
        ident = self.auth.identity(connection)
        if not isinstance(ident, dict):
            return None
        owner = getattr(getattr(link, "context", None), "owner", "")
        if not owner or owner != self._person_id(ident):
            return None
        return ident

    def on_signed_in(self, link: Any, session_payload: dict[str, Any]) -> str:
        ctx = getattr(link, "context", None)
        owner = getattr(ctx, "owner", "")
        attempt = str(getattr(ctx, "target", "") or "").strip()
        if not owner or not attempt:
            return "Sign-in finished without a valid connection attempt; return to Connections to try again."
        ok = self.accounts.publish_session(
            owner,
            user_agent=str(session_payload.get("user_agent") or ""),
            cookies=list(session_payload.get("cookies") or []),
            provider_user_id=str(session_payload.get("provider_user_id") or "") or None,
            account_hint=str(session_payload.get("account_hint") or "") or None,
            expected_attempt=attempt,
        )
        if not ok:
            return "Sign-in finished after a newer change; return to Connections to check status."
        return "WodUp session connected. You can close this tab and return to your assistant."

    def build_app(self) -> Any:
        routes: list[Any] = [
            Route("/", self._root, methods=["GET"]),
            Route("/connections/", self._index, methods=["GET"]),
            Route("/connections/start", self._start, methods=["POST"]),
            Route("/connections/disconnect", self._disconnect, methods=["POST"]),
            *self.auth.routes("/connections"),
            *self.relay.routes("/connect"),
        ]
        return self.auth.middleware(Starlette(routes=routes))

    async def _root(self, _request: Request) -> Response:
        return RedirectResponse(url="/connections/", status_code=303)

    async def _index(self, request: Request) -> Response:
        ident = self.auth.identity(request)
        if not isinstance(ident, dict):
            return RedirectResponse(url="/connections/login", status_code=303)
        person = self._person_id(ident)
        self.accounts.ensure_person(person, identity=self._identity(ident), label=ident.get("label"))
        svc = self.accounts.for_person(person)
        disconnected = self.accounts.is_disconnected(person)
        signed_in = svc.session.load() is not None and not disconnected
        status_badge = badge("Connected", "ok") if signed_in else badge("Not connected", "neutral")
        body = (
            f'<article><div class="card-head"><h2>WodUp account</h2>{status_badge}</div>'
            f'<div class="actions">'
            f'<form method="post" action="/connections/start">'
            f'<button type="submit">{"Reconnect WodUp" if signed_in else "Connect WodUp"}</button></form>'
        )
        if signed_in:
            body += (
                '<form method="post" action="/connections/disconnect">'
                '<button type="submit" class="secondary">Disconnect</button></form>'
            )
        body += (
            '<form method="post" action="/connections/logout">'
            '<button type="submit" class="secondary">Sign out</button></form>'
            "</div></article>"
        )
        return HTMLResponse(
            connection_page(
                "WodUp",
                body,
                intro="Sign in to WodUp in a private browser window. Nothing is typed or clicked for you.",
                login_url=self.path + "login",
                suite=self.auth.suite(request),
                identity=page_identity(),
            ),
            headers={"Cache-Control": "no-store"},
        )

    async def _start(self, request: Request) -> Response:
        ident = self.auth.identity(request)
        if not isinstance(ident, dict):
            return RedirectResponse(url="/connections/login", status_code=303)
        if not self.auth.origin_ok(request):
            return HTMLResponse("Invalid Origin", status_code=403)
        stale = self.auth.require_fresh(request, max_age=300, next="/connections/", action="connect WodUp")
        if stale is not None:
            return stale
        person = self._person_id(ident)
        self.accounts.ensure_person(person, identity=self._identity(ident), label=ident.get("label"), explicit=True)
        attempt = self.accounts.begin_connect(person)
        try:
            link = await run_in_threadpool(
                lambda: self.relay.create(
                    person,
                    context=AttemptContext(owner=person, requester=person, target=attempt),
                )
            )
        except LinkLimited:
            return HTMLResponse("Too many sign-in attempts; wait a few minutes and try again.", status_code=429)
        return RedirectResponse(url=link.url, status_code=303)

    async def _disconnect(self, request: Request) -> Response:
        ident = self.auth.identity(request)
        if not isinstance(ident, dict):
            return RedirectResponse(url="/connections/login", status_code=303)
        if not self.auth.origin_ok(request):
            return HTMLResponse("Invalid Origin", status_code=403)
        person = self._person_id(ident)
        self.accounts.disconnect(person)
        return RedirectResponse(url="/connections/", status_code=303)


def _host_allowed(host: str, allowed_hosts: tuple[str, ...]) -> bool:
    if not allowed_hosts:
        return True
    clean = host.strip().lower()
    if not clean:
        return False
    hostname = clean.split(":", 1)[0]
    for pattern in allowed_hosts:
        pat = pattern.strip().lower()
        if pat.endswith(":*"):
            if hostname == pat[:-2]:
                return True
        elif clean == pat or hostname == pat:
            return True
    return False


class BrowserRoutes:
    """ASGI middleware routing ``/``, ``/connections/*``, and ``/connect/*`` with Host validation."""

    def __init__(self, app: Any, *, connections: Connections, allowed_hosts: tuple[str, ...] = ()) -> None:
        self.app = app
        self.connections = connections
        self.browser_app = connections.build_app()
        self.allowed_hosts = tuple(allowed_hosts)
        prefix = connections.prefix
        self._root = f"{prefix}/" if prefix else "/"
        self._prefixes = (
            f"{prefix}/connections",
            f"{prefix}/connect",
        )

    def _matches(self, path: str) -> bool:
        return path == self._root or any(path == p or path.startswith(p + "/") for p in self._prefixes)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") in ("http", "websocket") and self._matches(str(scope.get("path") or "")):
            headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in (scope.get("headers") or ())}
            if not _host_allowed(headers.get("host", ""), self.allowed_hosts):
                if scope.get("type") == "http":
                    resp = Response("Misdirected Request", status_code=421)
                    await resp(scope, receive, send)
                return
            await self.browser_app(scope, receive, send)
            return
        await self.app(scope, receive, send)
