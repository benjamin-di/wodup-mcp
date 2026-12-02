"""Tests for full portable WodUp backup exporter (`wodup-mcp export`)."""

from __future__ import annotations

import csv
import json
import os
from datetime import date
from pathlib import Path
from typing import Any

import fixtures
import pytest

from wodup_mcp.errors import WodupError
from wodup_mcp.export import export_account
from wodup_mcp.service import WodupService
from wodup_mcp.session import LocalSession
from wodup_mcp.site import check_media_target
from wodup_mcp.state import StateStore


class _ExportBackend(fixtures.FakeBackend):
    def __init__(self, *, empty_after_first_timeline: bool = True) -> None:
        super().__init__()
        self.timeline_calls = 0
        self.empty_after_first = empty_after_first_timeline
        self.downloaded_urls: list[str] = []

    def execute(self, operation_name: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        if operation_name == "TimelineRange":
            self.timeline_calls += 1
            if self.empty_after_first and self.timeline_calls > 1:
                return {"currentUser": {"id": "user-101", "timeZone": "Asia/Hong_Kong", "activityTimeline": []}}
        return super().execute(operation_name, variables)

    def download_media(self, url: str) -> bytes:
        self.downloaded_urls.append(url)
        return b"\xff\xd8\xff\xe0synthetic-jpeg-bytes"


def test_export_account_writes_json_csv_and_photos_with_0600_perms(tmp_path: Path) -> None:
    person_dir = tmp_path / "state" / "people" / "local"
    person_dir.mkdir(parents=True, exist_ok=True)
    session = LocalSession(person_dir / "session.json")
    session.write(user_agent="TestUA/1.0", cookies=fixtures.SAMPLE_COOKIE, provider_user_id="user-101")
    state = StateStore(person_dir, budget=500)
    backend = _ExportBackend()
    svc = WodupService(person_id="local", session=session, state=state, backend=backend, person_dir=person_dir)

    out_dir = tmp_path / "backup"
    summary = export_account(
        svc,
        out_path=out_dir,
        write_csv=True,
        download_photos=True,
        today=date(2026, 12, 2),
    )

    assert summary["workouts"] >= 1
    assert summary["weigh_ins"] == 1
    assert summary["progress_photos"] == 1
    assert summary["downloaded_photos"] == 1
    # Stops after 2 consecutive empty 90-day windows (1 data window + 2 empty windows = 3 calls).
    assert backend.timeline_calls == 3

    json_path = Path(summary["json_path"])
    assert json_path.exists()
    if os.name != "nt":
        assert (json_path.stat().st_mode & 0o777) == 0o600
    archive = json.loads(json_path.read_text(encoding="utf-8"))
    assert archive["schema_version"] == 1
    assert archive["profile"]["id"] == "user-101"
    assert archive["weigh_ins"]["count"] == 1
    assert archive["progress_photos"]["count"] == 1
    photo_local = Path(archive["progress_photos"]["photos"][0]["local_file"])
    assert photo_local.exists()
    assert photo_local.read_bytes().startswith(b"\xff\xd8\xff\xe0")

    csv_path = Path(summary["csv_path"])
    assert csv_path.exists()
    with csv_path.open("r", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    assert rows[0][0] == "date"
    assert len(rows) >= 2


def test_media_download_allowlist_blocks_off_origin_hosts() -> None:
    check_media_target("https://bcdn.wodup.com/progress/images/abc.jpg")
    for bad in (
        "http://bcdn.wodup.com/progress/images/abc.jpg",
        "https://evil.example.com/progress/images/abc.jpg",
        "https://127.0.0.1/secret.jpg",
    ):
        with pytest.raises(WodupError) as exc:
            check_media_target(bad)
        assert exc.value.code == "internal_error"
