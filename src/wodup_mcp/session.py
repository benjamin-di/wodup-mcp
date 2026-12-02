"""Per-person WodUp session storage with AES-GCM sealing (delegates to ``mcp-account-kit``)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from mcp_account_kit.session import (
    DEFAULT_UA,
    MAX_SESSION_BYTES,
    SessionData,
    SessionError,
)
from mcp_account_kit.session import (
    LocalSession as _BaseLocalSession,
)
from mcp_account_kit.session import (
    validate_cookies as _validate_cookies,
)

SEAL_MAGIC = b"WDPS1"
ALLOWED_DOMAINS = ("wodup.com",)


def validate_cookies(cookies: Any) -> list[dict[str, Any]]:
    """Accept only wodup.com cookies with well-formed fields."""
    return _validate_cookies(cookies, allowed_domains=ALLOWED_DOMAINS)


class LocalSession(_BaseLocalSession):
    def __init__(
        self,
        path: Path,
        *,
        person_id: str = "default",
        session_key: bytes | None = None,
        is_disconnected: Callable[[], bool] | None = None,
    ) -> None:
        super().__init__(
            path,
            seal_magic=SEAL_MAGIC,
            aad_prefix="wodup-mcp:session",
            allowed_domains=ALLOWED_DOMAINS,
            person_id=person_id,
            session_key=session_key,
            is_disconnected=is_disconnected,
        )

    write = _BaseLocalSession.save


__all__ = [
    "DEFAULT_UA",
    "MAX_SESSION_BYTES",
    "SEAL_MAGIC",
    "LocalSession",
    "SessionData",
    "SessionError",
    "validate_cookies",
]
