"""Full portable backup exporter for WodUp (``wodup-mcp export``).

Exports profile, complete paginated workout/result history, PRs & movement stats,
weigh-ins, and progress photos into a lossless 0600 JSON archive (+ optional CSV
and optional allowlisted progress photo downloads).
"""

from __future__ import annotations

import csv
import io
import os
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import __version__
from .fsio import atomic_write_bytes, atomic_write_json
from .service import MAX_TIMELINE_DAYS, WodupService

_SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")
MAX_BACKFILL_YEARS = 5
EMPTY_WINDOW_STOP = 2


def _safe_slug(raw: str | None, fallback: str) -> str:
    cleaned = _SAFE_NAME_RE.sub("-", (raw or "").strip()).strip("-")
    return cleaned[:48] or fallback


def _collect_timeline(
    svc: WodupService,
    *,
    since: date | None = None,
    today: date | None = None,
) -> tuple[list[dict[str, Any]], str, str]:
    end_day = today or date.today()
    earliest_limit = since or (end_day - timedelta(days=365 * MAX_BACKFILL_YEARS))
    cursor_end = end_day
    empty_streak = 0
    by_key: dict[str, dict[str, Any]] = {}
    earliest_seen = end_day

    while cursor_end >= earliest_limit:
        cursor_start = max(earliest_limit, cursor_end - timedelta(days=MAX_TIMELINE_DAYS - 1))
        page = svc.get_timeline(
            start_date=cursor_start.isoformat(),
            end_date=cursor_end.isoformat(),
            response_format="detailed",
            limit=100,
        )
        workouts = list(page.get("workouts") or [])
        if not workouts:
            empty_streak += 1
            if since is None and empty_streak >= EMPTY_WINDOW_STOP:
                break
        else:
            empty_streak = 0
            earliest_seen = min(earliest_seen, cursor_start)
            for w in workouts:
                key = f"{w.get('date') or ''}:{w.get('wod_id') or w.get('name') or len(by_key)}"
                by_key[key] = w
        cursor_end = cursor_start - timedelta(days=1)

    ordered = sorted(by_key.values(), key=lambda w: (str(w.get("date") or ""), str(w.get("wod_id") or "")))
    return ordered, earliest_seen.isoformat(), end_day.isoformat()


def _render_results_csv(workouts: list[dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "date",
            "wod_id",
            "wod_name",
            "result_id",
            "result_type",
            "workout_name",
            "scaling",
            "score",
            "pr",
            "rpe",
            "description",
            "notes",
        ]
    )
    for w in workouts:
        wdate = str(w.get("date") or "")
        wid = str(w.get("wod_id") or "")
        wname = str(w.get("name") or "")
        for res in w.get("results") or []:
            if not isinstance(res, dict):
                continue
            writer.writerow(
                [
                    res.get("done_on") or wdate,
                    wid,
                    wname,
                    res.get("id") or "",
                    res.get("type") or "",
                    res.get("workout_name") or "",
                    res.get("scaling") or "",
                    "" if res.get("score") is None else res.get("score"),
                    "true" if res.get("pr") else "false",
                    "" if res.get("perceived_exertion") is None else res.get("perceived_exertion"),
                    res.get("description") or "",
                    res.get("notes") or "",
                ]
            )
    return buf.getvalue().encode("utf-8")


def export_account(
    svc: WodupService,
    *,
    out_path: Path,
    write_csv: bool = False,
    download_photos: bool = False,
    since: date | None = None,
    today: date | None = None,
) -> dict[str, Any]:
    """Export all readable WodUp data for ``svc`` to ``out_path`` (dir or .json file)."""
    end_day = today or date.today()
    if out_path.suffix.lower() == ".json":
        json_path = out_path
        base_dir = out_path.parent
    else:
        base_dir = out_path
        json_path = base_dir / f"wodup-export-{end_day.isoformat()}.json"

    base_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

    status = svc.status(check=True)
    profile = ((status.get("live_check") or {}).get("profile")) or {}
    workouts, start_iso, end_iso = _collect_timeline(svc, since=since, today=end_day)
    prs = svc.get_prs(duration_days=3650, limit=100)
    weigh_ins = svc.get_weigh_ins(limit=100)
    photos = svc.get_progress_photos(limit=100)

    downloaded_photos = 0
    if download_photos:
        downloader = getattr(svc._backend, "download_media", None)
        if callable(downloader):
            photos_dir = base_dir / "photos"
            photos_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            for item in photos.get("photos") or []:
                if not isinstance(item, dict) or not item.get("url"):
                    continue
                fname = (
                    f"{_safe_slug(item.get('taken_on'), 'unknown')}-"
                    f"{_safe_slug(item.get('id'), 'photo')}-"
                    f"{_safe_slug(item.get('angle'), 'img')}.jpg"
                )
                target = photos_dir / fname
                raw = downloader(str(item["url"]))
                atomic_write_bytes(target, raw)
                item["local_file"] = str(target)
                downloaded_photos += 1

    archive: dict[str, Any] = {
        "schema_version": 1,
        "exported_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "version": __version__,
        "person_id": svc.person_id,
        "date_range": {"start_date": start_iso, "end_date": end_iso},
        "profile": profile,
        "workouts": workouts,
        "prs": prs,
        "weigh_ins": weigh_ins,
        "progress_photos": photos,
    }
    atomic_write_json(json_path, archive)
    if os.name != "nt":
        os.chmod(json_path, 0o600)

    csv_path: Path | None = None
    if write_csv:
        csv_path = json_path.with_name(f"{json_path.stem}-results.csv")
        atomic_write_bytes(csv_path, _render_results_csv(workouts))

    total_results = sum(len(w.get("results") or []) for w in workouts)
    return {
        "json_path": str(json_path),
        "csv_path": str(csv_path) if csv_path else None,
        "workouts": len(workouts),
        "results": total_results,
        "weigh_ins": int(weigh_ins.get("count") or 0),
        "progress_photos": int(photos.get("count") or 0),
        "downloaded_photos": downloaded_photos,
    }
