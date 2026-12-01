"""Human-only WodUp browser sign-in window, hardened with ``signin-window``.

Used both by the hosted login service (``wodup_login.app``, shown through noVNC via ``signin-window``) and by
``wodup-mcp login`` on a local machine. Nothing here clicks, types, or fills any input (pinned statically by
``tests/test_login_safety.py``). Top-level document navigation is restricted to ``wodup.com`` (plus optional
operator-enabled SSO IdP hosts).
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

from signin_window.browser import LAUNCH_ARGS, browser_environment, harden
from signin_window.hosts import top_level

log = logging.getLogger(__name__)

ORIGIN = "https://www.wodup.com"
LOGIN_URL = "https://www.wodup.com/login"
GRAPHQL_URL = "https://www.wodup.com/api/graphql"
DOCUMENT_HOSTS: tuple[str, ...] = ("wodup.com",)
SSO_HOSTS: dict[str, tuple[str, ...]] = {
    "apple": ("appleid.apple.com",),
    "facebook": ("facebook.com", "m.facebook.com"),
}
LAYOUTS: dict[str, dict[str, Any]] = {
    "desktop": {"size": (1280, 860), "user_agent": None},
    "phone": {"size": (500, 900), "user_agent": None},
}
WATCH_EVERY = 1.5
PROOF_QUERY = "query VerifySignedIn { currentUser { id email name } }"


class WindowClosed(Exception):
    """The browser window was closed before a session was saved."""


def allowed_document_hosts(env: Mapping[str, str] | None = None) -> tuple[str, ...]:
    source = os.environ if env is None else env
    raw = (source.get("WODUP_LOGIN_ALLOW_SSO") or "").strip().lower()
    hosts = list(DOCUMENT_HOSTS)
    for token in (part.strip() for part in raw.split(",") if part.strip()):
        hosts.extend(SSO_HOSTS.get(token, ()))
    return tuple(dict.fromkeys(hosts))


def allowed_document(url: str, *, hosts: tuple[str, ...] | None = None) -> bool:
    if url.startswith(("about:", "data:", "blob:")):
        return True
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    allow = DOCUMENT_HOSTS if hosts is None else hosts
    return parts.scheme == "https" and any(host == h or host.endswith("." + h) for h in allow)


def session_cookies(cookies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for c in cookies:
        domain = str(c.get("domain", "")).lower()
        if not (domain.lstrip(".") == "wodup.com" or domain.endswith(".wodup.com")):
            continue
        expires = c.get("expires")
        out.append(
            {
                "name": c["name"],
                "value": c["value"],
                "domain": domain,
                "path": c.get("path") or "/",
                "secure": bool(c.get("secure", True)),
                "expires": int(expires) if isinstance(expires, int | float) and expires > 0 else None,
            }
        )
    return out


async def sign_in(
    *,
    profile: str,
    layout: str = "desktop",
    env: Mapping[str, str] | None = None,
    channel: str | None = None,
    extra_args: tuple[str, ...] = (),
    on_page: Callable[[str], None] | None = None,
    on_saving: Callable[[], None] | None = None,
    locked: bool = False,
) -> dict[str, Any]:
    """Open WodUp's login page in a browser window and save cookies once GraphQL ``currentUser`` proves sign-in."""
    from patchright.async_api import async_playwright

    width, height = LAYOUTS[layout]["size"]
    hosts = allowed_document_hosts(env)
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            profile,
            channel=channel,
            headless=False,
            no_viewport=True,
            user_agent=LAYOUTS[layout]["user_agent"],
            env=browser_environment(env),
            ignore_default_args=(
                None if "--enable-unsafe-swiftshader" in extra_args else ["--enable-unsafe-swiftshader"]
            ),
            args=[
                f"--window-size={width},{height}",
                *extra_args,
                "--no-first-run",
                "--disable-features=Translate",
                *(LAUNCH_ARGS if locked else ()),
            ],
        )
        try:
            if locked:
                await harden(ctx)

            async def guard(route: Any) -> None:
                req = route.request
                if top_level(req) and not allowed_document(req.url, hosts=hosts):
                    await route.abort()
                    return
                await route.continue_()

            await ctx.route("**/*", guard)
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60_000)

            while True:
                open_pages = [pg for pg in ctx.pages if not pg.is_closed()]
                if not open_pages:
                    raise WindowClosed()
                current_url = open_pages[0].url
                current_host = urlsplit(current_url).hostname or ""
                if on_page is not None:
                    on_page(current_host)
                if "/login" not in urlsplit(current_url).path and (
                    current_host == "wodup.com" or current_host.endswith(".wodup.com")
                ):
                    result = await _prove(ctx)
                    if result is not None:
                        if on_saving is not None:
                            on_saving()
                        return result
                await asyncio.sleep(WATCH_EVERY)
        finally:
            await ctx.close()


async def _prove(ctx: Any) -> dict[str, Any] | None:
    """Verify sign-in via ``POST https://www.wodup.com/api/graphql`` ``currentUser { id email name }``."""
    try:
        resp = await ctx.request.post(
            GRAPHQL_URL,
            headers={"Accept": "application/json", "Content-Type": "application/json", "Origin": ORIGIN},
            data={"operationName": "VerifySignedIn", "query": PROOF_QUERY},
        )
        if resp.status != 200:
            return None
        payload = await resp.json()
    except Exception:
        return None
    user = (payload.get("data") or {}).get("currentUser") if isinstance(payload, dict) else None
    if not isinstance(user, dict) or not user.get("id"):
        return None
    cookies = session_cookies(await ctx.cookies())
    if not any(c["name"] == "session_token" for c in cookies):
        return None
    ua = await ctx.pages[0].evaluate("() => navigator.userAgent") if ctx.pages else ""
    out: dict[str, Any] = {
        "user_agent": ua,
        "cookies": cookies,
        "provider_user_id": str(user["id"]),
    }
    if user.get("email"):
        out["account_hint"] = str(user["email"]).strip().casefold()
    return out
