"""Configuration from environment variables."""

from __future__ import annotations

import base64
import binascii
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

BASE_URL = "https://www.wodup.com"


class ConfigError(Exception):
    """Bad or missing configuration; raised at startup only."""


def default_state_dir() -> Path:
    from platformdirs import user_state_dir

    return Path(user_state_dir("wodup-mcp", appauthor=False))


def parse_key(raw: str) -> bytes:
    """Decode a 32-byte AES-256 key from standard or urlsafe base64 (or 64 hex chars)."""
    text = raw.strip()
    if re.fullmatch(r"[0-9a-fA-F]{64}", text):
        return bytes.fromhex(text)
    try:
        padded = text + "=" * (-len(text) % 4)
        key = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, binascii.Error) as exc:
        raise ValueError("WODUP_SESSION_KEY must be 32 bytes in base64 or 64 hex characters") from exc
    if len(key) != 32:
        raise ValueError("WODUP_SESSION_KEY must decode to exactly 32 bytes")
    return key


@dataclass(frozen=True)
class Settings:
    state_dir: Path
    daily_budget: int = 500
    account_daily_budget: int = 300
    total_daily_budget: int = 1500
    session_key: bytes | None = field(default=None, repr=False)
    login_url: str | None = None
    login_token: str | None = field(default=None, repr=False)
    public_url: str | None = None
    trusted_person_header: str | None = None
    trusted_issuer_header: str | None = None
    trusted_subject_header: str | None = None
    trusted_issuers: tuple[str, ...] = ()
    allowed_hosts: tuple[str, ...] = ()
    writes_enabled: bool = False
    daily_write_cap: int = 20

    @property
    def base_url(self) -> str:
        return BASE_URL

    @property
    def freeze_path(self) -> Path:
        return self.state_dir / "writes.frozen"

    @property
    def subject_mode(self) -> bool:
        return self.trusted_issuer_header is not None and self.trusted_subject_header is not None

    @property
    def people_mode(self) -> bool:
        return self.trusted_person_header is not None or self.subject_mode

    @property
    def session_path(self) -> Path:
        return self.state_dir / ("session.bin" if self.session_key else "session.json")

    def __post_init__(self) -> None:
        if self.login_url and (not self.login_token or len(self.login_token) < 32 or not self.session_key):
            raise ConfigError("WODUP_LOGIN_URL needs WODUP_LOGIN_TOKEN (32+ characters) and WODUP_SESSION_KEY")
        if (self.trusted_issuer_header is None) != (self.trusted_subject_header is None):
            raise ConfigError("WODUP_TRUSTED_ISSUER_HEADER and WODUP_TRUSTED_SUBJECT_HEADER go together")
        if self.trusted_person_header is not None and self.subject_mode:
            raise ConfigError(
                "Choose either WODUP_TRUSTED_PERSON_HEADER or "
                "WODUP_TRUSTED_ISSUER_HEADER/WODUP_TRUSTED_SUBJECT_HEADER, not both"
            )
        for name, value in (
            ("WODUP_TRUSTED_PERSON_HEADER", self.trusted_person_header),
            ("WODUP_TRUSTED_ISSUER_HEADER", self.trusted_issuer_header),
            ("WODUP_TRUSTED_SUBJECT_HEADER", self.trusted_subject_header),
        ):
            if value is not None and not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9-]{0,63}", value):
                raise ConfigError(f"{name} must be a valid HTTP header name")
        if self.subject_mode and self.trusted_issuer_header == self.trusted_subject_header:
            raise ConfigError("WODUP_TRUSTED_ISSUER_HEADER and WODUP_TRUSTED_SUBJECT_HEADER must differ")
        if self.people_mode and self.session_key is None:
            raise ConfigError("People mode requires WODUP_SESSION_KEY")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        state_dir = (env.get("WODUP_STATE_DIR") or "").strip()
        raw_key = (env.get("WODUP_SESSION_KEY") or "").strip()
        session_key: bytes | None = None
        if raw_key:
            try:
                session_key = parse_key(raw_key)
            except ValueError as exc:
                raise ConfigError(str(exc)) from None
        header = (env.get("WODUP_TRUSTED_PERSON_HEADER") or "").strip().lower() or None
        public_url = (env.get("WODUP_PUBLIC_URL") or "").strip().rstrip("/") or None
        return cls(
            state_dir=Path(state_dir).expanduser() if state_dir else default_state_dir(),
            daily_budget=_int(env, "WODUP_DAILY_BUDGET", 500, 0, 50_000),
            account_daily_budget=_int(env, "WODUP_ACCOUNT_DAILY_BUDGET", 300, 0, 50_000),
            total_daily_budget=_int(env, "WODUP_TOTAL_DAILY_BUDGET", 1500, 0, 500_000),
            session_key=session_key,
            login_url=_internal_url(env),
            login_token=(env.get("WODUP_LOGIN_TOKEN") or "").strip() or None,
            public_url=public_url,
            trusted_person_header=header,
            trusted_issuer_header=(env.get("WODUP_TRUSTED_ISSUER_HEADER") or "").strip().lower() or None,
            trusted_subject_header=(env.get("WODUP_TRUSTED_SUBJECT_HEADER") or "").strip().lower() or None,
            trusted_issuers=_csv(env, "WODUP_TRUSTED_ISSUERS", strip_slash=True),
            allowed_hosts=_csv(env, "WODUP_ALLOWED_HOSTS"),
            writes_enabled=(env.get("WODUP_WRITES_ENABLED") or "").strip().lower() in {"1", "true", "yes"},
            daily_write_cap=_int(env, "WODUP_DAILY_WRITE_CAP", 20, 0, 200),
        )


def _csv(env: Mapping[str, str], name: str, *, strip_slash: bool = False) -> tuple[str, ...]:
    raw = (env.get(name) or "").strip()
    if not raw:
        return ()
    items = [part.strip() for part in raw.split(",") if part.strip()]
    if strip_slash:
        items = [item.rstrip("/") for item in items]
    return tuple(items)


def _internal_url(env: Mapping[str, str], name: str = "WODUP_LOGIN_URL") -> str | None:
    raw = (env.get(name) or "").strip().rstrip("/")
    if not raw:
        return None
    if not re.fullmatch(r"http://[a-z0-9][a-z0-9.-]{0,62}:[0-9]{2,5}", raw):
        raise ConfigError(f"{name} must name a private HTTP host and port")
    return raw


def _int(env: Mapping[str, str], name: str, default: int, minimum: int, maximum: int) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be an integer") from None
    if not minimum <= value <= maximum:
        raise ConfigError(f"{name} must be between {minimum} and {maximum}")
    return value
