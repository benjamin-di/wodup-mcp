"""The sole network boundary for ``wodup-mcp``.

Structural invariants (pinned by ``tests/test_safety.py``):
- No other module in ``wodup_mcp`` may import ``httpx``, ``urllib.request``, ``requests``, or ``aiohttp``.
- Only ``ALLOWED_HOSTS`` (``www.wodup.com``) and ``ALLOWED_PATHS`` (``/api/graphql``) may be contacted.
- Redirects are disabled (``follow_redirects=False``); any 3xx response is refused.
- Requests are serialized per-process with token-bucket pacing (burst 2, 0.5s refill), per-account and shared
  UTC daily budgets, and a persisted pushback breaker on 429/403/5xx.
"""

from __future__ import annotations

import http.cookiejar
import logging
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from .errors import WodupError
from .graphql import OPERATIONS, WRITE_OPERATIONS, clean_text
from .session import DEFAULT_UA, LocalSession
from .state import StateStore

log = logging.getLogger("wodup.site")

ALLOWED_HOSTS: frozenset[str] = frozenset({"www.wodup.com"})
ALLOWED_PATHS: frozenset[str] = frozenset({"/api/graphql"})
ALLOWED_MEDIA_HOSTS: frozenset[str] = frozenset({"bcdn.wodup.com", "www.wodup.com"})
GRAPHQL_URL = "https://www.wodup.com/api/graphql"
PACE_SECONDS = 0.5
PACE_BURST = 2
REQUEST_TIMEOUT = 20.0
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_MEDIA_BYTES = 16 * 1024 * 1024


def check_target(url: str) -> None:
    """Refuse any URL outside the strict HTTPS host and path allowlists."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or host not in ALLOWED_HOSTS:
        raise WodupError("internal_error", log_detail=f"blocked off-allowlist host: {host}")
    if parts.path not in ALLOWED_PATHS:
        raise WodupError("internal_error", log_detail=f"blocked off-allowlist path: {parts.path}")


def check_media_target(url: str) -> None:
    """Refuse any media download URL outside WodUp's HTTPS CDN allowlist."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or host not in ALLOWED_MEDIA_HOSTS:
        raise WodupError("internal_error", log_detail=f"blocked off-allowlist media host: {host}")


class WodupGraphQLClient:
    """Synchronous, allowlisted, paced GraphQL client implementing ``WodupBackend``."""

    def __init__(
        self,
        session: LocalSession,
        state: StateStore,
        *,
        shared_state: StateStore | None = None,
        pace_seconds: float = PACE_SECONDS,
        pace_burst: int = PACE_BURST,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._session = session
        self._state = state
        self._shared = shared_state
        self._pace = pace_seconds
        self._burst = max(1, pace_burst)
        self._sleep = sleep
        self._clock = clock
        self._transport = transport
        self._pace_lock = threading.Lock()
        self._tokens = float(self._burst)
        self._last_refill_at: float | None = None
        self._client_lock = threading.Lock()
        self._client: httpx.Client | None = None

    def _get_client(self) -> httpx.Client:
        with self._client_lock:
            if self._client is None or self._client.is_closed:
                client = httpx.Client(
                    follow_redirects=False,
                    timeout=REQUEST_TIMEOUT,
                    transport=self._transport,
                )
                # Reject all Set-Cookie responses so the persistent pool jar never stores cookies.
                client.cookies.jar.set_policy(http.cookiejar.DefaultCookiePolicy(allowed_domains=[]))
                self._client = client
            return self._client

    def close(self) -> None:
        with self._client_lock:
            if self._client is not None and not self._client.is_closed:
                self._client.close()
            self._client = None

    def _post_json(
        self, url: str, *, headers: dict[str, str], cookies: dict[str, str], body: dict[str, Any]
    ) -> httpx.Response:
        req_headers = dict(headers)
        if cookies:
            req_headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
        client = self._get_client()
        try:
            return client.post(url, headers=req_headers, json=body)
        finally:
            # Never retain Set-Cookie headers in the shared HTTP/1.1 connection pool jar.
            client.cookies.clear()

    def _wait_pace(self) -> None:
        if self._pace <= 0:
            return
        with self._pace_lock:
            now = self._clock()
            if self._last_refill_at is None:
                self._last_refill_at = now
            else:
                elapsed = max(0.0, now - self._last_refill_at)
                self._tokens = min(float(self._burst), self._tokens + elapsed / self._pace)
                self._last_refill_at = now
            if self._tokens < 1.0:
                wait = (1.0 - self._tokens) * self._pace
                self._sleep(wait)
                self._tokens = 0.0
                self._last_refill_at = self._clock()
            else:
                self._tokens -= 1.0

    def _headers_and_cookies(self) -> tuple[dict[str, str], dict[str, str]]:
        sess = self._session.load()
        if sess is None:
            raise WodupError("not_signed_in")
        cookies = self._session.cookie_dict()
        if not cookies:
            raise WodupError("session_expired", log_detail="all saved cookies expired")
        headers = {
            "User-Agent": sess.user_agent or DEFAULT_UA,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Origin": "https://www.wodup.com",
            "Referer": "https://www.wodup.com/timeline",
        }
        return headers, cookies

    def execute(self, operation_name: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        """Execute a named read-only GraphQL operation from ``OPERATIONS``."""
        if operation_name not in OPERATIONS:
            raise WodupError("internal_error", log_detail=f"unknown GraphQL operation: {operation_name}")
        query = OPERATIONS[operation_name]
        if query.lstrip().lower().startswith("mutation"):
            raise WodupError("internal_error", log_detail="mutations are forbidden in read-only v1")

        self._state.check_pause()
        if self._shared is not None:
            self._shared.check_pause()

        headers, cookies = self._headers_and_cookies()

        self._state.take()
        if self._shared is not None:
            self._shared.take()

        self._wait_pace()

        url = f"{GRAPHQL_URL}?op={operation_name}"
        check_target(url)

        body: dict[str, Any] = {"operationName": operation_name, "query": query}
        if variables:
            body["variables"] = variables

        try:
            response = self._post_json(url, headers=headers, cookies=cookies, body=body)
        except httpx.TimeoutException as exc:
            raise WodupError("upstream_error", log_detail=f"timeout on {operation_name}") from exc
        except httpx.HTTPError as exc:
            raise WodupError("upstream_error", log_detail=f"http error: {type(exc).__name__}") from exc

        if 300 <= response.status_code < 400:
            raise WodupError("upstream_error", log_detail=f"refused redirect {response.status_code}")

        if response.status_code == 401:
            raise WodupError("session_expired", log_detail="HTTP 401")

        if response.status_code in (403, 429):
            retry_after = _parse_retry_after(response.headers.get("Retry-After"))
            seconds = self._state.pause(f"http_{response.status_code}", retry_after=retry_after)
            if self._shared is not None:
                self._shared.pause(f"http_{response.status_code}", retry_after=retry_after)
            raise WodupError(
                "rate_limited",
                log_detail=f"HTTP {response.status_code}",
                retry_after_seconds=seconds,
            )

        if response.status_code >= 500:
            self._state.pause(f"http_{response.status_code}")
            if self._shared is not None:
                self._shared.pause(f"http_{response.status_code}")
            raise WodupError("upstream_error", log_detail=f"HTTP {response.status_code}")

        if response.status_code != 200:
            raise WodupError("upstream_error", log_detail=f"unexpected HTTP {response.status_code}")

        if len(response.content) > MAX_RESPONSE_BYTES:
            raise WodupError("schema_changed", log_detail="GraphQL response exceeded size limit")

        try:
            payload = response.json()
        except ValueError as exc:
            raise WodupError("schema_changed", log_detail="non-JSON response from /api/graphql") from exc

        if not isinstance(payload, dict):
            raise WodupError("schema_changed", log_detail="GraphQL payload is not an object")

        errors = payload.get("errors")
        if isinstance(errors, list) and errors:
            if _looks_unauthenticated(errors):
                raise WodupError("session_expired", log_detail="GraphQL unauthenticated error")
            raise WodupError("schema_changed", log_detail=f"GraphQL errors ({len(errors)})")

        data = payload.get("data")
        if not isinstance(data, dict):
            raise WodupError("schema_changed", log_detail="GraphQL response missing data object")

        if "currentUser" in data and data["currentUser"] is None:
            raise WodupError("session_expired", log_detail="GraphQL currentUser is null")

        self._state.session_proven()
        return data

    def execute_mutation(self, operation_name: str, variables: dict[str, Any]) -> dict[str, Any]:
        """Execute a named R2 write mutation from ``WRITE_OPERATIONS`` with no-replay error semantics.

        Network/timeout/5xx failures after submission raise ``outcome_unknown`` (never retryable),
        and GraphQL validation errors raise ``rejected`` (never ``schema_changed``).
        """
        if operation_name not in WRITE_OPERATIONS:
            raise WodupError("internal_error", log_detail=f"unknown GraphQL mutation: {operation_name}")
        query = WRITE_OPERATIONS[operation_name]
        if not query.lstrip().lower().startswith("mutation"):
            raise WodupError("internal_error", log_detail=f"operation {operation_name} is not a mutation")

        self._state.check_pause()
        if self._shared is not None:
            self._shared.check_pause()

        headers, cookies = self._headers_and_cookies()

        self._state.take()
        if self._shared is not None:
            self._shared.take()

        self._wait_pace()

        url = f"{GRAPHQL_URL}?op={operation_name}"
        check_target(url)

        body: dict[str, Any] = {"operationName": operation_name, "query": query, "variables": variables}

        try:
            response = self._post_json(url, headers=headers, cookies=cookies, body=body)
        except httpx.TimeoutException as exc:
            raise WodupError("outcome_unknown", log_detail=f"mutation timeout on {operation_name}") from exc
        except httpx.HTTPError as exc:
            raise WodupError("outcome_unknown", log_detail=f"mutation http error: {type(exc).__name__}") from exc

        if 300 <= response.status_code < 400:
            raise WodupError("outcome_unknown", log_detail=f"mutation refused redirect {response.status_code}")

        if response.status_code == 401:
            raise WodupError("session_expired", log_detail="HTTP 401 on mutation")

        if response.status_code in (403, 429):
            retry_after = _parse_retry_after(response.headers.get("Retry-After"))
            seconds = self._state.pause(f"http_{response.status_code}", retry_after=retry_after)
            if self._shared is not None:
                self._shared.pause(f"http_{response.status_code}", retry_after=retry_after)
            raise WodupError(
                "rate_limited",
                log_detail=f"HTTP {response.status_code} on mutation",
                retry_after_seconds=seconds,
            )

        if response.status_code == 408 or response.status_code >= 500:
            if response.status_code >= 500:
                self._state.pause(f"http_{response.status_code}")
                if self._shared is not None:
                    self._shared.pause(f"http_{response.status_code}")
            raise WodupError("outcome_unknown", log_detail=f"HTTP {response.status_code} on mutation")

        if response.status_code != 200:
            raise WodupError("rejected", log_detail=f"HTTP {response.status_code} on mutation")

        if len(response.content) > MAX_RESPONSE_BYTES:
            raise WodupError("outcome_unknown", log_detail="mutation response exceeded size limit")

        try:
            payload = response.json()
        except ValueError as exc:
            raise WodupError("outcome_unknown", log_detail="non-JSON mutation response") from exc

        if not isinstance(payload, dict):
            raise WodupError("outcome_unknown", log_detail="mutation payload is not an object")

        errors = payload.get("errors")
        data = payload.get("data")
        if isinstance(errors, list) and errors:
            if _looks_unauthenticated(errors):
                raise WodupError("session_expired", log_detail="GraphQL unauthenticated mutation error")
            has_non_null_data = isinstance(data, dict) and any(v is not None for v in data.values())
            if has_non_null_data or _looks_uncertain(errors):
                raise WodupError("outcome_unknown", log_detail=f"uncertain GraphQL mutation errors ({len(errors)})")
            err_keys: list[str] = []
            for e in errors[:5]:
                if not isinstance(e, dict):
                    continue
                ext = e.get("extensions")
                raw_key = e.get("key") or (ext.get("code") if isinstance(ext, dict) else None) or "validation"
                err_keys.append(clean_text(raw_key, max_len=64) or "validation")
            log.warning("GraphQL mutation %s rejected (%d errors): keys=%s", operation_name, len(errors), err_keys)
            raise WodupError("rejected", log_detail=f"GraphQL mutation validation errors ({len(errors)})")

        if not isinstance(data, dict):
            raise WodupError("outcome_unknown", log_detail="mutation response missing data object")

        self._state.session_proven()
        return data

    def download_media(self, url: str) -> bytes:
        """Download an allowlisted WodUp progress photo (HTTPS only, no redirects, max 16 MiB)."""
        check_media_target(url)
        self._wait_pace()
        client = self._get_client()
        try:
            response = client.get(url, headers={"User-Agent": DEFAULT_UA})
        except httpx.TimeoutException as exc:
            raise WodupError("upstream_error", log_detail="media download timeout") from exc
        except httpx.HTTPError as exc:
            raise WodupError("upstream_error", log_detail=f"media download error: {type(exc).__name__}") from exc
        finally:
            client.cookies.clear()
        if response.status_code != 200:
            raise WodupError("upstream_error", log_detail=f"media download HTTP {response.status_code}")
        if len(response.content) > MAX_MEDIA_BYTES:
            raise WodupError("upstream_error", log_detail="media download exceeded size limit")
        return bytes(response.content)


def _looks_uncertain(errors: list[Any]) -> bool:
    for err in errors:
        if not isinstance(err, dict):
            continue
        msg = str(err.get("message") or "").lower()
        code = str((err.get("extensions") or {}).get("code") or "").lower()
        if any(tok in msg or tok in code for tok in ("timeout", "internal", "unavailable", "deadlock", "connection")):
            return True
    return False


def _parse_retry_after(raw: str | None) -> int | None:
    if not raw:
        return None
    try:
        val = int(raw.strip())
    except ValueError:
        return None
    return val if val > 0 else None


def _looks_unauthenticated(errors: list[Any]) -> bool:
    for err in errors:
        if not isinstance(err, dict):
            continue
        msg = str(err.get("message") or "").lower()
        code = str((err.get("extensions") or {}).get("code") or "").lower()
        if any(tok in msg or tok in code for tok in ("unauth", "not signed in", "login", "forbidden", "expired")):
            return True
    return False
