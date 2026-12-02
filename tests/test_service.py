"""Unit tests for ``WodupService``, GraphQL normalizers, sanitization, and budget/breaker behavior."""

from __future__ import annotations

from pathlib import Path

import pytest
from fixtures import SAMPLE_COOKIE, FakeBackend

from wodup_mcp.config import Settings
from wodup_mcp.errors import WodupError
from wodup_mcp.graphql import clean_text, wod_url
from wodup_mcp.service import Accounts


def _make_accounts(tmp_path: Path, backend: FakeBackend | None = None) -> tuple[Accounts, FakeBackend]:
    fb = backend or FakeBackend()
    accounts = Accounts(Settings(state_dir=tmp_path), backend_factory=lambda _pid, _s, _st: fb)
    accounts.publish_session("default", user_agent="TestUA/1.0", cookies=SAMPLE_COOKIE, provider_user_id="user-101")
    return accounts, fb


def test_clean_text_strips_ansi_and_control_chars() -> None:
    assert clean_text("Focus\x1b[31m!\x1b[0m\x07\x00 now") == "Focus! now"
    assert clean_text("   ") is None


def test_status_and_live_check(tmp_path: Path) -> None:
    accounts, fb = _make_accounts(tmp_path)
    svc = accounts.for_person("default")
    st = svc.status(check=False)
    assert st["signed_in"] is True
    assert st["provider_user_id"] == "user-101"
    assert fb.calls == []

    st_live = svc.status(check=True)
    assert st_live["live_check"]["ok"] is True
    assert st_live["live_check"]["profile"]["username"] == "alexr"
    assert fb.calls == [("CurrentUserProfile", None)]


def test_timeline_schedule_workout_prs_and_movement_history(tmp_path: Path) -> None:
    accounts, _ = _make_accounts(tmp_path)
    svc = accounts.for_person("default")

    tl = svc.get_timeline(start_date="2026-11-25", end_date="2026-12-01", response_format="detailed")
    assert tl["count"] == 1
    assert tl["workouts"][0]["coach_notes"] == "Focus on depth!"
    assert tl["workouts"][0]["url"] == "https://www.wodup.com/gyms/harbour-strength/wods/wod-501"

    sched = svc.get_schedule(start_date="2026-12-01", end_date="2026-12-07")
    assert sched["count"] == 1
    assert sched["wods"][0]["name"] == "Wednesday Conditioning"
    assert sched["wods"][0]["url"] == "https://www.wodup.com/gyms/harbour-strength/wods/wod-502"

    detail = svc.get_workout(wod_id="wod-501")
    assert detail["wod_id"] == "wod-501"
    assert detail["url"] == "https://www.wodup.com/gyms/harbour-strength/wods/wod-501"
    assert detail["components"][0]["name"] == "Back Squat"

    prs = svc.get_prs(movement="squat")
    assert len(prs["heaviest_loads"]) == 1
    assert prs["heaviest_loads"][0]["movement"] == "Back Squat"
    assert prs["heaviest_loads"][0]["load"] == 135.0

    hist = svc.get_movement_history(movement="Back Squat")
    assert hist["movement"]["id"] == "mov-1"
    assert hist["strength_prs"][0]["load"] == 135.0
    assert hist["results"][0]["wod_id"] == "wod-501"
    assert hist["results"][0]["url"] == "https://www.wodup.com/gyms/harbour-strength/wods/wod-501"

    # Unlogged movement falls back to SearchMovements and surfaces other_matches.
    pause_hist = svc.get_movement_history(movement="Pause Back Squat")
    assert pause_hist["movement"]["id"] == "mov-9"
    assert pause_hist["other_matches"][0]["name"] == "Back Squat"


def test_date_range_and_id_validation(tmp_path: Path) -> None:
    accounts, _ = _make_accounts(tmp_path)
    svc = accounts.for_person("default")
    with pytest.raises(WodupError) as exc:
        svc.get_timeline(start_date="2026-01-01", end_date="2026-12-01")
    assert exc.value.code == "invalid_argument"

    with pytest.raises(WodupError) as exc2:
        svc.get_workout(wod_id="../bad/id")
    assert exc2.value.code == "invalid_argument"


def test_wod_url_requires_valid_gym_slug_and_wod_id() -> None:
    assert wod_url("wod-501", "harbour-strength") == "https://www.wodup.com/gyms/harbour-strength/wods/wod-501"
    assert wod_url("wod-501", None) is None
    assert wod_url("wod-501", "") is None
    assert wod_url(None, "harbour-strength") is None
    assert wod_url("wod-501", "../other") is None
    assert wod_url("wod-501", "bad/slug") is None
    assert wod_url("../bad", "harbour-strength") is None
