"""Multi-user isolation, AES-GCM AAD sealing, and durable disconnect barrier tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fixtures import SAMPLE_COOKIE, FakeBackend

from wodup_mcp.config import Settings
from wodup_mcp.errors import WodupError
from wodup_mcp.service import Accounts
from wodup_mcp.session import LocalSession, SessionError


def _people_settings(tmp_path: Path) -> Settings:
    return Settings(
        state_dir=tmp_path,
        session_key=os.urandom(32),
        trusted_person_header="x-fleet-person",
        public_url="https://wodup-mcp.example.com",
    )


def test_two_people_are_isolated_and_sessions_cannot_swap(tmp_path: Path) -> None:
    settings = _people_settings(tmp_path)
    accounts = Accounts(settings, backend_factory=lambda _pid, _s, _st: FakeBackend())

    assert accounts.publish_session("alice", user_agent="AliceUA", cookies=SAMPLE_COOKIE, provider_user_id="u-alice")
    alice = accounts.for_person("alice")
    bob = accounts.for_person("bob")

    assert alice.status()["signed_in"] is True
    assert bob.status()["signed_in"] is False

    # Swapping alice's sealed session.bin into bob's directory must fail decryption (AAD mismatch).
    bob_session_path = accounts.person_dir("bob") / "session.bin"
    bob_session_path.write_bytes((accounts.person_dir("alice") / "session.bin").read_bytes())
    bob_session = LocalSession(bob_session_path, person_id="bob", session_key=settings.session_key)
    with pytest.raises(SessionError):
        bob_session.load()


def test_disconnect_barrier_blocks_reads_and_stale_publish(tmp_path: Path) -> None:
    settings = _people_settings(tmp_path)
    accounts = Accounts(settings, backend_factory=lambda _pid, _s, _st: FakeBackend())

    attempt0 = accounts.begin_connect("alice")
    assert accounts.publish_session("alice", user_agent="UA", cookies=SAMPLE_COOKIE, expected_attempt=attempt0)

    # Start a second sign-in attempt, then disconnect before it finishes.
    stale_attempt = accounts.begin_connect("alice")
    accounts.disconnect("alice")
    assert accounts.is_disconnected("alice") is True
    assert accounts.for_person("alice").status()["signed_in"] is False
    with pytest.raises(WodupError) as exc:
        accounts.for_person("alice").get_timeline()
    assert exc.value.code == "connection_disconnected"

    # The stale sign-in attempt started before disconnect must be rejected.
    assert not accounts.publish_session("alice", user_agent="UA", cookies=SAMPLE_COOKIE, expected_attempt=stale_attempt)
    assert accounts.is_disconnected("alice") is True

    # A fresh sign-in started after disconnect succeeds and clears the barrier.
    fresh_attempt = accounts.begin_connect("alice")
    assert accounts.publish_session("alice", user_agent="UA", cookies=SAMPLE_COOKIE, expected_attempt=fresh_attempt)
    assert accounts.is_disconnected("alice") is False
    assert accounts.for_person("alice").status()["signed_in"] is True


def test_personal_only_no_sharing_routes(tmp_path: Path) -> None:
    settings = _people_settings(tmp_path)
    accounts = Accounts(settings, backend_factory=lambda _pid, _s, _st: FakeBackend())
    # Personal-only service never creates grants/offers; every person resolves only to themselves.
    assert not hasattr(accounts, "share")
    assert not hasattr(accounts, "offer")


def test_corrupted_control_record_fails_closed(tmp_path: Path) -> None:
    settings = _people_settings(tmp_path)
    accounts = Accounts(settings, backend_factory=lambda _pid, _s, _st: FakeBackend())
    attempt = accounts.begin_connect("alice")
    assert accounts.publish_session("alice", user_agent="UA", cookies=SAMPLE_COOKIE, expected_attempt=attempt)
    assert accounts.is_disconnected("alice") is False

    # Corrupt alice's authority record; is_disconnected must fail closed (True).
    for rec in (tmp_path / "connection-authority").rglob("*.json"):
        if "alice" in rec.name:
            rec.write_text("{corrupt", encoding="utf-8")
    assert accounts.is_disconnected("alice") is True
    assert accounts.for_person("alice").status()["signed_in"] is False
