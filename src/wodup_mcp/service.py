"""Synchronous service core and multi-user ``Accounts`` manager.

``WodupService`` speaks only to a ``WodupBackend`` Protocol (default: ``WodupGraphQLClient``), keeping a clean
seam to adopt WodUp's official Athlete REST API once it adds results, PRs, and gym WOD schedules.
"""

from __future__ import annotations

import json
import os
import re
import threading
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Protocol

from account_connections.controls import Controls
from account_connections.people import Identity, People

from .config import Settings
from .errors import WodupError, invalid
from .graphql import (
    clean_text,
    normalize_movement_history,
    normalize_profile,
    normalize_progress_photos,
    normalize_prs,
    normalize_schedule,
    normalize_timeline,
    normalize_weigh_in,
    normalize_weigh_ins,
    normalize_wod_detail,
)
from .session import LocalSession
from .site import WodupGraphQLClient
from .state import StateStore, iso
from .writes import (
    DEFAULT_VISIBILITY,
    MAX_ENTRIES_PER_LOG,
    VALID_SCALING,
    VALID_VISIBILITY,
    WriteLedger,
    _component_movement_id,
    _payload_hash,
    _resolve_component,
    _utc_now_iso,
    _validate_sets,
    build_update_patch,
    build_weigh_in_update_patch,
    format_preview_text,
    format_weigh_in_preview,
    prior_loads_by_movement,
    require_weigh_in_measurement,
    validate_weigh_in_fields,
    wod_preview_url,
)

NAMESPACE = "wodup"
PERSON_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
WOD_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
MAX_TIMELINE_DAYS = 90
MAX_SCHEDULE_DAYS = 31
MAX_LIMIT = 100


class WodupBackend(Protocol):
    def execute(self, operation_name: str, variables: dict[str, Any] | None = None) -> dict[str, Any]: ...
    def execute_mutation(self, operation_name: str, variables: dict[str, Any]) -> dict[str, Any]: ...


def check_person_id(person_id: str) -> str:
    clean = person_id.strip()
    if not PERSON_ID_RE.fullmatch(clean):
        raise WodupError("not_connected", log_detail="invalid person_id format")
    return clean


def _parse_iso_date(raw: str, name: str) -> date:
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        raise invalid(f"{name} must be YYYY-MM-DD (e.g. 2026-12-01)") from None


def _date_window(
    start_date: str | None,
    end_date: str | None,
    *,
    default_days: int,
    max_days: int,
    forward: bool = False,
) -> tuple[str, str]:
    today = date.today()
    if start_date is None and end_date is None:
        if forward:
            start, end = today, today + timedelta(days=default_days)
        else:
            start, end = today - timedelta(days=default_days), today
    elif start_date is not None and end_date is None:
        start = _parse_iso_date(start_date, "start_date")
        end = start + timedelta(days=default_days) if forward else today
    elif start_date is None and end_date is not None:
        end = _parse_iso_date(end_date, "end_date")
        start = end - timedelta(days=default_days)
    else:
        assert start_date is not None and end_date is not None
        start = _parse_iso_date(start_date, "start_date")
        end = _parse_iso_date(end_date, "end_date")

    if end < start:
        raise invalid("end_date must be on or after start_date")
    if (end - start).days > max_days:
        raise invalid(f"date range cannot exceed {max_days} days")
    return start.isoformat(), end.isoformat()


class WodupService:
    """Per-account synchronous service core."""

    def __init__(
        self,
        *,
        person_id: str,
        session: LocalSession,
        state: StateStore,
        shared_state: StateStore | None = None,
        backend: WodupBackend | None = None,
        public_url: str | None = None,
        is_disconnected: Any | None = None,
        writes_enabled: bool = False,
        daily_write_cap: int = 20,
        freeze_path: Path | None = None,
        person_dir: Path | None = None,
    ) -> None:
        self.person_id = person_id
        self.session = session
        self.state = state
        self.shared_state = shared_state
        self.public_url = public_url
        self._is_disconnected = is_disconnected
        self._writes_enabled = writes_enabled
        self._freeze_path = freeze_path
        self._write_ledger = WriteLedger(person_dir or state.path.parent, daily_cap=daily_write_cap)
        self._backend: WodupBackend = backend or WodupGraphQLClient(session, state, shared_state=shared_state)

    def _check_writes_allowed(self) -> None:
        if not self._writes_enabled:
            raise WodupError("write_disabled", log_detail="WODUP_WRITES_ENABLED is false")
        if self._freeze_path is not None and self._freeze_path.exists():
            raise WodupError("write_disabled", log_detail="writes.frozen is present")

    def _check_connected(self) -> None:
        if self._is_disconnected is not None and self._is_disconnected():
            raise WodupError("connection_disconnected")

    def connect_info(self) -> dict[str, Any]:
        if self.public_url:
            url = f"{self.public_url.rstrip('/')}/connections/"
            return {
                "url": url,
                "expires_at": None,
                "how": f"Open {url} in your browser, sign in, and click Connect WodUp.",
            }
        return {
            "url": None,
            "expires_at": None,
            "how": (
                'Run `uvx --from "wodup-mcp[login]" wodup-mcp login` (or `uv run --extra login wodup-mcp login`) '
                "on your machine and sign in to WodUp in the browser window."
            ),
        }

    def status(self, *, check: bool = False) -> dict[str, Any]:
        disconnected = bool(self._is_disconnected()) if self._is_disconnected is not None else False
        sess = None if disconnected else self.session.load()
        snap = self.state.snapshot()
        result: dict[str, Any] = {
            "signed_in": sess is not None,
            "disconnected": disconnected,
            "generation": sess.generation if sess else 0,
            "saved_at": iso(sess.saved_at) if sess else None,
            "provider_user_id": sess.provider_user_id if sess else None,
            "budget": snap["budget"],
            "paused_until": snap["paused_until"],
            "last_error": snap["last_error"],
        }
        if self.shared_state is not None:
            shared = self.shared_state.snapshot()
            result["shared_budget"] = shared["budget"]
            if shared["paused_until"] and not result["paused_until"]:
                result["paused_until"] = shared["paused_until"]

        if check:
            self._check_connected()
            try:
                data = self._backend.execute("CurrentUserProfile")
                user = data.get("currentUser")
                if not isinstance(user, dict):
                    raise WodupError("schema_changed", log_detail="missing currentUser")
                result["live_check"] = {"ok": True, "profile": normalize_profile(user)}
                self.state.succeed("wodup_status")
            except WodupError as exc:
                self.state.fail("wodup_status", exc.code)
                raise
        return result

    def get_timeline(
        self,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
        response_format: str = "concise",
        limit: int = 25,
    ) -> dict[str, Any]:
        self._check_connected()
        if response_format not in ("concise", "detailed"):
            raise invalid("response_format must be 'concise' or 'detailed'")
        if not 1 <= limit <= MAX_LIMIT:
            raise invalid(f"limit must be between 1 and {MAX_LIMIT}")
        start, end = _date_window(start_date, end_date, default_days=14, max_days=MAX_TIMELINE_DAYS)
        try:
            data = self._backend.execute("TimelineRange", {"startDate": start, "endDate": end})
            user = data.get("currentUser")
            if not isinstance(user, dict):
                raise WodupError("schema_changed", log_detail="missing currentUser")
            days = user.get("activityTimeline") or []
            workouts, truncated = normalize_timeline(days, detailed=(response_format == "detailed"), limit=limit)
            self.state.succeed("wodup_get_timeline")
            return {
                "start_date": start,
                "end_date": end,
                "count": len(workouts),
                "truncated": truncated,
                "workouts": workouts,
            }
        except WodupError as exc:
            self.state.fail("wodup_get_timeline", exc.code)
            raise

    def get_schedule(
        self,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        self._check_connected()
        if not 1 <= limit <= MAX_LIMIT:
            raise invalid(f"limit must be between 1 and {MAX_LIMIT}")
        start, end = _date_window(start_date, end_date, default_days=6, max_days=MAX_SCHEDULE_DAYS, forward=True)
        try:
            data = self._backend.execute("GymSchedule", {"startDate": start, "endDate": end})
            user = data.get("currentUser")
            if not isinstance(user, dict):
                raise WodupError("schema_changed", log_detail="missing currentUser")
            gyms = user.get("subscribedGyms") or []
            wods, truncated = normalize_schedule(gyms, limit=limit)
            self.state.succeed("wodup_get_schedule")
            return {
                "start_date": start,
                "end_date": end,
                "count": len(wods),
                "truncated": truncated,
                "wods": wods,
            }
        except WodupError as exc:
            self.state.fail("wodup_get_schedule", exc.code)
            raise

    def get_workout(self, *, wod_id: str) -> dict[str, Any]:
        self._check_connected()
        wid = wod_id.strip()
        if not WOD_ID_RE.fullmatch(wid):
            raise invalid("wod_id must be a non-empty WodUp workout ID")
        try:
            data = self._backend.execute("WodDetail", {"id": wid})
            wod = data.get("wod")
            if wod is None:
                raise WodupError("not_found")
            if not isinstance(wod, dict):
                raise WodupError("schema_changed", log_detail="wod is not an object")
            self.state.succeed("wodup_get_workout")
            return normalize_wod_detail(wod)
        except WodupError as exc:
            self.state.fail("wodup_get_workout", exc.code)
            raise

    def get_prs(
        self,
        *,
        movement: str | None = None,
        duration_days: int = 90,
        limit: int = 30,
    ) -> dict[str, Any]:
        self._check_connected()
        if not 1 <= duration_days <= 3650:
            raise invalid("duration_days must be between 1 and 3650")
        if not 1 <= limit <= MAX_LIMIT:
            raise invalid(f"limit must be between 1 and {MAX_LIMIT}")
        try:
            data = self._backend.execute("AthletePrsAndStats", {"duration": duration_days})
            user = data.get("currentUser")
            if not isinstance(user, dict):
                raise WodupError("schema_changed", log_detail="missing currentUser")
            self.state.succeed("wodup_get_prs")
            return normalize_prs(user, movement_filter=movement, limit=limit)
        except WodupError as exc:
            self.state.fail("wodup_get_prs", exc.code)
            raise

    def _logged_movements(self) -> list[tuple[int, dict[str, Any]]]:
        """Return the athlete's logged movements from AthletePrsAndStats as ``(result_count, movement_dict)``."""
        try:
            prs = self._backend.execute("AthletePrsAndStats", {"duration": 3650})
        except WodupError:
            return []
        user = prs.get("currentUser")
        if not isinstance(user, dict):
            return []
        by_id: dict[str, tuple[int, dict[str, Any]]] = {}
        for stat in user.get("movementStats") or []:
            if not isinstance(stat, dict):
                continue
            mov = stat.get("movement")
            if isinstance(mov, dict) and mov.get("id"):
                mid = str(mov["id"])
                count = int(stat.get("resultCount") or 0)
                by_id[mid] = (count, mov)
        for hl in user.get("heaviestLoadStats") or []:
            if not isinstance(hl, dict):
                continue
            mov = hl.get("movement")
            if isinstance(mov, dict) and mov.get("id"):
                mid = str(mov["id"])
                if mid not in by_id:
                    by_id[mid] = (1, mov)
        return list(by_id.values())

    def get_movement_history(self, *, movement: str, limit: int = 25) -> dict[str, Any]:
        self._check_connected()
        raw = movement.strip()
        terms = [t for t in raw.split() if t]
        if not terms:
            raise invalid("movement must be a non-empty movement name or ID (e.g. 'Back Squat' or '2')")
        if not 1 <= limit <= MAX_LIMIT:
            raise invalid(f"limit must be between 1 and {MAX_LIMIT}")
        try:
            candidates: list[dict[str, Any]] = []
            chosen: dict[str, Any] | None = None

            if raw.isdigit():
                chosen = {"id": raw, "name": None, "slug": None, "category": None}
            else:
                logged = self._logged_movements()
                needle = raw.casefold()
                # Prefer the athlete's own logged movements so canonical movements (e.g. "Back Squat")
                # are not shadowed by alphabetically earlier custom gym variants ("½ Back Squat").
                logged_matches: list[tuple[tuple[int, int, int, int], dict[str, Any]]] = []
                for count, mov in logged:
                    name = str(mov.get("name") or "").strip()
                    low = name.casefold()
                    if low == needle or all(t.casefold() in low for t in terms):
                        rank = (
                            0 if low == needle else 1,
                            0 if low.startswith(needle) else 1,
                            -count,
                            len(name),
                        )
                        logged_matches.append((rank, mov))
                if logged_matches:
                    logged_matches.sort(key=lambda item: item[0])
                    candidates = [mov for _rank, mov in logged_matches]
                    chosen = candidates[0]
                else:
                    search = self._backend.execute("SearchMovements", {"terms": terms, "limit": 25})
                    candidates = [m for m in (search.get("searchMovements") or []) if isinstance(m, dict)]
                    if not candidates:
                        raise WodupError("not_found")

                    def _search_rank(m: dict[str, Any]) -> tuple[int, int, int]:
                        name = str(m.get("name") or "").strip()
                        mid_str = str(m.get("id") or "")
                        mid_num = int(mid_str) if mid_str.isdigit() else 10**9
                        return (0 if name.casefold() == needle else 1, len(name), mid_num)

                    candidates.sort(key=_search_rank)
                    chosen = candidates[0]

            mid = str(chosen.get("id") or "")
            if not mid:
                raise WodupError("schema_changed", log_detail="movement missing id")
            hist = self._backend.execute("MovementHistory", {"movementId": mid})
            user = hist.get("currentUser")
            if not isinstance(user, dict):
                raise WodupError("schema_changed", log_detail="missing currentUser")
            self.state.succeed("wodup_get_movement_history")
            out = normalize_movement_history(chosen, user, limit=limit)
            if len(candidates) > 1:
                out["other_matches"] = [
                    {"id": str(m.get("id") or ""), "name": m.get("name")}
                    for m in candidates
                    if str(m.get("id") or "") != mid
                ][:5]
            return out
        except WodupError as exc:
            self.state.fail("wodup_get_movement_history", exc.code)
            raise

    def prepare_wod_log(
        self,
        *,
        wod_id: str,
        entries: list[dict[str, Any]],
        done_on: str | None = None,
        visibility: str | None = None,
    ) -> dict[str, Any]:
        """Validate and prepare a Strength WOD log, returning a preview and 10-minute single-use confirm_token."""
        self._check_connected()
        self._check_writes_allowed()
        sess = self.session.load()
        if sess is None:
            raise WodupError("not_signed_in")
        wid = wod_id.strip()
        if not WOD_ID_RE.fullmatch(wid):
            raise invalid("wod_id must be an alphanumeric WodUp WOD identifier")
        if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_ENTRIES_PER_LOG:
            raise invalid(f"entries must contain 1 to {MAX_ENTRIES_PER_LOG} component log entries")
        explicit_visibility = visibility.strip().upper() if visibility is not None else None
        if explicit_visibility is not None and explicit_visibility not in VALID_VISIBILITY:
            raise invalid(f"visibility must be one of {sorted(VALID_VISIBILITY)}")
        vis = explicit_visibility or DEFAULT_VISIBILITY
        if done_on is not None:
            done_on = _parse_iso_date(done_on, "done_on").isoformat()

        try:
            ctx_data = self._backend.execute("PrepareWodLogContext", {"id": wid})
            wod = ctx_data.get("wod")
            if not isinstance(wod, dict):
                raise WodupError("not_found")
            if wod.get("currentUserCanLog") is False:
                raise WodupError("rejected", detail="WodUp reports currentUserCanLog=false for this WOD")

            user = ctx_data.get("currentUser")
            if not isinstance(user, dict) or not user.get("id"):
                raise WodupError("schema_changed", log_detail="missing currentUser.id")
            user_id = str(user["id"])
            if sess.provider_user_id and str(sess.provider_user_id) != user_id:
                raise WodupError("session_expired", log_detail="currentUser.id mismatch against pinned session")
            raw_gym = wod.get("gym")
            gym: dict[str, Any] = raw_gym if isinstance(raw_gym, dict) else {}
            tz = str(user.get("timeZone") or gym.get("timeZone") or "UTC")
            raw_units = user.get("unitDefaults")
            unit_defaults: dict[str, Any] = raw_units if isinstance(raw_units, dict) else {}
            default_unit = str(unit_defaults.get("load") or "kg").strip().lower()
            if default_unit not in {"kg", "lb"}:
                default_unit = "kg"

            prior_loads = prior_loads_by_movement({"currentUser": user})

            components = [c for c in (wod.get("wodComponents") or []) if isinstance(c, dict)]
            existing_results = [r for r in (wod.get("results") or []) if isinstance(r, dict)]
            existing_by_comp: dict[str, list[dict[str, Any]]] = {}
            for r in existing_results:
                cid = str(r.get("wodComponentId") or "")
                if cid:
                    existing_by_comp.setdefault(cid, []).append(r)

            effective_done_on = done_on or str(wod.get("occursOn") or "") or date.today().isoformat()
            done_at = _utc_now_iso()
            prepared_entries: list[dict[str, Any]] = []
            preview_items: list[dict[str, Any]] = []
            seen_comp_ids: set[str] = set()

            for idx, raw_entry in enumerate(entries, 1):
                if not isinstance(raw_entry, dict):
                    raise invalid(f"entries[{idx}] must be an object")
                selector = str(raw_entry.get("component") or "").strip()
                comp = _resolve_component(components, selector)
                comp_id = str(comp.get("id") or "")
                comp_prefix = clean_text(comp.get("prefix"), max_len=32)
                if comp_id in seen_comp_ids:
                    raise invalid(f"Duplicate entry for component {comp_prefix or comp_id}")
                seen_comp_ids.add(comp_id)

                raw_workout = comp.get("workout")
                workout: dict[str, Any] = raw_workout if isinstance(raw_workout, dict) else {}
                wtype = clean_text(workout.get("type"), max_len=64) or ""
                if wtype != "Strength":
                    raise invalid(
                        f"Component {comp_prefix or comp_id} has workout_type '{wtype or 'unknown'}'; "
                        "only Strength components are supported for MCP logging"
                    )
                movement_id, movement_name = _component_movement_id(comp)
                sets = _validate_sets(raw_entry.get("sets"), default_unit=default_unit, movement_id=movement_id)

                raw_scaling = raw_entry.get("scaling")
                explicit_scaling: str | None = None
                if raw_scaling is not None:
                    explicit_scaling = str(raw_scaling).strip().lower()
                    if explicit_scaling not in VALID_SCALING:
                        raise invalid(f"entries[{idx}].scaling must be 'rx' or 'scaled'")
                scaling = explicit_scaling or "rx"

                rpe = raw_entry.get("rpe")
                if rpe is not None and (isinstance(rpe, bool) or not isinstance(rpe, int) or not 0 <= rpe <= 10):
                    raise invalid(f"entries[{idx}].rpe must be an integer between 0 and 10")
                notes = raw_entry.get("notes")
                if notes is not None and (not isinstance(notes, str) or len(notes) > 2000):
                    raise invalid(f"entries[{idx}].notes must be a string up to 2000 characters")

                existing_id_raw = raw_entry.get("existing_result_id")
                existing_id = str(existing_id_raw).strip() if existing_id_raw is not None else None
                comp_existing = existing_by_comp.get(comp_id, [])
                if existing_id:
                    matched = [r for r in comp_existing if str(r.get("id") or "") == existing_id]
                    if not matched:
                        comp_label = comp_prefix or comp_id
                        raise invalid(f"existing_result_id '{existing_id}' was not found on component {comp_label}")
                    action = "update"
                elif comp_existing:
                    ids = ", ".join(str(r.get("id") or "") for r in comp_existing)
                    raise invalid(
                        f"Component {comp_prefix or comp_id} already has logged result(s) ({ids}); "
                        "pass existing_result_id explicitly to update instead of duplicating"
                    )
                else:
                    action = "create"

                explicit_overrides: dict[str, Any] = {}
                if explicit_visibility is not None:
                    explicit_overrides["visibility"] = explicit_visibility
                if explicit_scaling is not None:
                    explicit_overrides["scaling"] = explicit_scaling
                if done_on is not None:
                    explicit_overrides["doneOn"] = done_on
                if rpe is not None:
                    explicit_overrides["perceivedExertion"] = rpe
                if notes is not None:
                    explicit_overrides["notes"] = notes

                result_input: dict[str, Any] = {
                    "details": {"rest": {"type": "as_needed"}, "sets": sets},
                    "doneAt": done_at,
                    "doneOn": effective_done_on,
                    "scaling": scaling,
                    "status": "completed",
                    "timeZone": tz,
                    "type": "StrengthResult",
                    "userId": user_id,
                    "visibility": vis,
                    "wodId": wid,
                    "wodComponentId": comp_id,
                }
                if workout.get("id"):
                    result_input["workoutId"] = str(workout["id"])
                if gym.get("id"):
                    result_input["gymId"] = str(gym["id"])
                if comp_prefix:
                    result_input["prefix"] = comp_prefix
                if rpe is not None:
                    result_input["perceivedExertion"] = rpe
                if notes is not None:
                    result_input["notes"] = notes

                prepared_entries.append(
                    {
                        "action": action,
                        "wod_component_id": comp_id,
                        "prefix": comp_prefix,
                        "movement_id": movement_id,
                        "movement_name": movement_name,
                        "existing_result_id": existing_id,
                        "explicit_overrides": explicit_overrides,
                        "result_input": result_input,
                    }
                )
                preview_items.append(
                    {
                        "action": action,
                        "wod_component_id": comp_id,
                        "prefix": comp_prefix,
                        "movement_id": movement_id,
                        "movement_name": movement_name,
                        "existing_result_id": existing_id,
                        "sets": sets,
                        "scaling": explicit_scaling if action == "update" else scaling,
                        "rpe": rpe,
                        "notes": notes,
                        "prior_best": prior_loads.get(movement_id),
                    }
                )

            wod_name = clean_text(wod.get("name"), max_len=160) or wid
            gym_slug = clean_text(gym.get("slug"), max_len=120)
            preview_vis = explicit_visibility or (
                "existing (preserved on update)" if all(e["action"] == "update" for e in prepared_entries) else vis
            )
            preview = {
                "wod_id": wid,
                "wod_name": wod_name,
                "url": wod_preview_url(wid, gym_slug),
                "done_on": effective_done_on,
                "visibility": preview_vis,
                "items": preview_items,
            }
            used_today, cap = self._write_ledger.remaining_cap()
            token, expires_at = self._write_ledger.store_prepared(
                person_id=self.person_id,
                session_id=sess.session_id,
                session_generation=sess.generation,
                provider_user_id=user_id,
                wod_id=wid,
                gym_slug=gym_slug,
                payload_hash=_payload_hash(wid, prepared_entries),
                preview=preview,
                prepared_entries=prepared_entries,
            )
            self.state.succeed("wodup_prepare_wod_log")
            return {
                "confirm_token": token,
                "expires_at": expires_at,
                "writes_today": used_today,
                "daily_write_cap": cap,
                "preview": preview,
                "summary": format_preview_text(wod_name, wid, effective_done_on, preview_vis, preview_items),
            }
        except WodupError as exc:
            self.state.fail("wodup_prepare_wod_log", exc.code)
            raise

    def commit_wod_log(self, *, confirm_token: str) -> dict[str, Any]:
        """Commit a previously prepared Strength WOD log using its 10-minute single-use confirm_token."""
        self._check_connected()
        self._check_writes_allowed()
        sess = self.session.load()
        if sess is None:
            raise WodupError("not_signed_in")
        tok = confirm_token.strip()
        if not tok:
            raise invalid("confirm_token is required")

        mode, rec = self._write_ledger.claim_for_commit(
            token=tok,
            person_id=self.person_id,
            session_id=sess.session_id,
            session_generation=sess.generation,
            provider_user_id=sess.provider_user_id,
        )
        if mode == "replay":
            return {**rec, "replayed": True}

        wod_id = str(rec["wod_id"])
        gym_slug = clean_text(rec.get("gym_slug"), max_len=120)
        entries = list(rec.get("entries") or [])
        outcomes: list[dict[str, Any]] = []
        breaker_tripped = False

        try:
            # Live TOCTOU re-check for any create entries before submitting mutations (fail closed).
            has_creates = any(str(e.get("action") or "") == "create" for e in entries)
            live_existing_by_comp: dict[str, list[str]] = {}
            live_can_log = True
            live_wod_error: WodupError | None = None
            if has_creates:
                try:
                    live_wod_data = self._backend.execute("WodDetail", {"id": wod_id})
                    live_wod = live_wod_data.get("wod")
                    if not isinstance(live_wod, dict):
                        live_wod_error = WodupError("not_found", log_detail="WodDetail returned null wod during commit")
                    else:
                        if live_wod.get("currentUserCanLog") is False:
                            live_can_log = False
                        for r in live_wod.get("results") or []:
                            if isinstance(r, dict) and r.get("wodComponentId"):
                                live_existing_by_comp.setdefault(str(r["wodComponentId"]), []).append(
                                    str(r.get("id") or "")
                                )
                except WodupError as exc:
                    live_wod_error = exc
                    if exc.code == "rate_limited":
                        breaker_tripped = True

            for entry in entries:
                action = str(entry["action"])
                comp_id = str(entry["wod_component_id"])
                prefix = clean_text(entry.get("prefix"), max_len=32)
                if breaker_tripped:
                    outcome: dict[str, Any] = {
                        "wod_component_id": comp_id,
                        "prefix": prefix,
                        "action": action,
                        "status": "skipped_after_breaker",
                    }
                    outcomes.append(outcome)
                    self._write_ledger.record_entry_progress(token=tok, outcome=outcome)
                    continue
                try:
                    # Re-check disconnect barrier and operator freeze before every mutation in a batch.
                    self._check_connected()
                    self._check_writes_allowed()

                    if action == "update":
                        existing_id = str(entry["existing_result_id"])
                        detail_data = self._backend.execute("ResultDetail", {"id": existing_id})
                        existing_obj = detail_data.get("result")
                        if not isinstance(existing_obj, dict):
                            raise WodupError("not_found", log_detail=f"ResultDetail missing for {existing_id}")
                        expected_uid = str(entry["result_input"]["userId"])
                        if str(existing_obj.get("userId") or "") != expected_uid:
                            raise WodupError("rejected", detail="existing_result_id does not belong to current user")
                        if str(existing_obj.get("type") or "") != "StrengthResult":
                            raise WodupError("rejected", detail="existing_result_id is not a StrengthResult")
                        if (
                            str(existing_obj.get("wodId") or "") != wod_id
                            or str(existing_obj.get("wodComponentId") or "") != comp_id
                        ):
                            raise WodupError(
                                "rejected", detail="existing_result_id does not match target WOD component"
                            )
                        patch = build_update_patch(existing_obj, entry)
                        wire_patch = {
                            **patch,
                            "details": (
                                json.dumps(patch["details"], separators=(",", ":"))
                                if isinstance(patch.get("details"), dict)
                                else patch.get("details")
                            ),
                        }
                        resp = self._backend.execute_mutation(
                            "UpdateStrengthResult",
                            {"input": {"resultId": existing_id, "patch": wire_patch}},
                        )
                        raw_upd = resp.get("updateResult")
                        res_obj = raw_upd.get("result") if isinstance(raw_upd, dict) else None
                        if not isinstance(res_obj, dict) or not res_obj.get("id"):
                            raise WodupError("outcome_unknown", log_detail="updateResult returned null/missing result")
                        outcome = {
                            "wod_component_id": comp_id,
                            "prefix": prefix,
                            "action": "update",
                            "status": "updated",
                            "result_id": str(res_obj["id"]),
                            "pr": bool(res_obj.get("pr")) if isinstance(res_obj.get("pr"), bool) else None,
                            "description": clean_text(res_obj.get("description"), max_len=300),
                        }
                    else:
                        if live_wod_error is not None:
                            raise live_wod_error
                        if not live_can_log:
                            raise WodupError("rejected", detail="WodUp reports currentUserCanLog=false for this WOD")
                        if live_existing_by_comp.get(comp_id):
                            ids = ", ".join(live_existing_by_comp[comp_id])
                            raise WodupError(
                                "rejected",
                                detail=(
                                    f"Component {prefix or comp_id} already has logged result(s) ({ids}) since prepare"
                                ),
                            )
                        raw_input = entry["result_input"]
                        wire_result = {
                            **raw_input,
                            "details": (
                                json.dumps(raw_input["details"], separators=(",", ":"))
                                if isinstance(raw_input.get("details"), dict)
                                else raw_input.get("details")
                            ),
                        }
                        resp = self._backend.execute_mutation(
                            "CreateStrengthResult",
                            {"input": {"result": wire_result}},
                        )
                        raw_crt = resp.get("createResult")
                        res_obj = raw_crt.get("result") if isinstance(raw_crt, dict) else None
                        if not isinstance(res_obj, dict) or not res_obj.get("id"):
                            raise WodupError("outcome_unknown", log_detail="createResult returned null/missing result")
                        outcome = {
                            "wod_component_id": comp_id,
                            "prefix": prefix,
                            "action": "create",
                            "status": "created",
                            "result_id": str(res_obj["id"]),
                            "pr": bool(res_obj.get("pr")) if isinstance(res_obj.get("pr"), bool) else None,
                            "description": clean_text(res_obj.get("description"), max_len=300),
                        }
                except WodupError as exc:
                    if exc.code == "rate_limited":
                        breaker_tripped = True
                    outcome = {
                        "wod_component_id": comp_id,
                        "prefix": prefix,
                        "action": action,
                        "status": "outcome_unknown" if exc.code == "outcome_unknown" else "failed",
                        "error": exc.payload(),
                    }
                outcomes.append(outcome)
                self._write_ledger.record_entry_progress(token=tok, outcome=outcome)
        except BaseException:
            # Finalize any remaining entries as outcome_unknown so the token never wedges in_progress.
            done_cids = {str(o.get("wod_component_id") or "") for o in outcomes}
            for entry in entries:
                cid = str(entry["wod_component_id"])
                if cid not in done_cids:
                    outcomes.append(
                        {
                            "wod_component_id": cid,
                            "prefix": clean_text(entry.get("prefix"), max_len=32),
                            "action": str(entry["action"]),
                            "status": "outcome_unknown",
                            "error": WodupError("outcome_unknown").payload(),
                        }
                    )
            crash_receipt: dict[str, Any] = {
                "wod_id": wod_id,
                "url": wod_preview_url(wod_id, gym_slug),
                "replayed": False,
                "committed_count": sum(1 for o in outcomes if o["status"] in {"created", "updated"}),
                "failed_count": sum(1 for o in outcomes if o["status"] not in {"created", "updated"}),
                "verified_result_ids": [],
                "outcomes": outcomes,
            }
            self._write_ledger.finish_commit(token=tok, receipt=crash_receipt)
            self._write_ledger.append_audit({"event": "commit_aborted", "wod_id": wod_id, "outcomes": outcomes})
            raise

        # Best-effort read-back verification against WodDetail.
        verified_ids: list[str] = []
        if not breaker_tripped:
            try:
                rb = self._backend.execute("WodDetail", {"id": wod_id})
                raw_rb_wod = rb.get("wod")
                rb_wod: dict[str, Any] = raw_rb_wod if isinstance(raw_rb_wod, dict) else {}
                rb_ids = {str(r.get("id") or "") for r in (rb_wod.get("results") or []) if isinstance(r, dict)}
                verified_ids = [
                    str(o["result_id"]) for o in outcomes if o.get("result_id") and str(o["result_id"]) in rb_ids
                ]
            except WodupError:
                verified_ids = []

        receipt: dict[str, Any] = {
            "wod_id": wod_id,
            "url": wod_preview_url(wod_id, gym_slug),
            "replayed": False,
            "committed_count": sum(1 for o in outcomes if o["status"] in {"created", "updated"}),
            "failed_count": sum(1 for o in outcomes if o["status"] not in {"created", "updated"}),
            "verified_result_ids": verified_ids,
            "outcomes": outcomes,
        }
        self._write_ledger.finish_commit(token=tok, receipt=receipt)
        self._write_ledger.append_audit(
            {
                "event": "commit",
                "wod_id": wod_id,
                "committed_count": receipt["committed_count"],
                "failed_count": receipt["failed_count"],
                "verified_result_ids": verified_ids,
            }
        )
        if receipt["failed_count"] == 0:
            self.state.succeed("wodup_commit_wod_log")
        else:
            first_code = next(
                (str((o.get("error") or {}).get("code") or "") for o in outcomes if o.get("error")),
                "rate_limited" if breaker_tripped else "rejected",
            )
            self.state.fail("wodup_commit_wod_log", first_code if first_code else "rejected")
        return receipt

    def get_weigh_ins(self, *, limit: int = 25) -> dict[str, Any]:
        self._check_connected()
        if not 1 <= limit <= MAX_LIMIT:
            raise invalid(f"limit must be between 1 and {MAX_LIMIT}")
        try:
            data = self._backend.execute("WeighIns")
            user = data.get("currentUser")
            if not isinstance(user, dict):
                raise WodupError("schema_changed", log_detail="missing currentUser")
            self.state.succeed("wodup_get_weigh_ins")
            return normalize_weigh_ins(user, limit=limit)
        except WodupError as exc:
            self.state.fail("wodup_get_weigh_ins", exc.code)
            raise

    def get_progress_photos(self, *, limit: int = 25) -> dict[str, Any]:
        self._check_connected()
        if not 1 <= limit <= MAX_LIMIT:
            raise invalid(f"limit must be between 1 and {MAX_LIMIT}")
        try:
            data = self._backend.execute("ProgressPhotos")
            user = data.get("currentUser")
            if not isinstance(user, dict):
                raise WodupError("schema_changed", log_detail="missing currentUser")
            self.state.succeed("wodup_get_progress_photos")
            return normalize_progress_photos(user, limit=limit)
        except WodupError as exc:
            self.state.fail("wodup_get_progress_photos", exc.code)
            raise

    def prepare_weigh_in(
        self,
        *,
        weight: float | None = None,
        body_fat_percent: float | None = None,
        waist: float | None = None,
        chest: float | None = None,
        arm: float | None = None,
        thigh: float | None = None,
        hip: float | None = None,
        weight_unit: str | None = None,
        measurement_unit: str | None = None,
        taken_at: str | None = None,
        notes: str | None = None,
        existing_weigh_in_id: str | None = None,
        clear_fields: list[str] | None = None,
    ) -> dict[str, Any]:
        """Validate and prepare a WodUp weigh-in create/update, minting a 10m single-use confirm_token."""
        self._check_connected()
        self._check_writes_allowed()
        sess = self.session.load()
        if sess is None:
            raise WodupError("not_signed_in")
        existing_id = existing_weigh_in_id.strip() if existing_weigh_in_id is not None else None
        if existing_id is not None and not WOD_ID_RE.fullmatch(existing_id):
            raise invalid("existing_weigh_in_id must be a valid WodUp weigh-in identifier")

        try:
            data = self._backend.execute("WeighIns")
            user = data.get("currentUser")
            if not isinstance(user, dict) or not user.get("id"):
                raise WodupError("schema_changed", log_detail="missing currentUser.id")
            user_id = str(user["id"])
            if sess.provider_user_id and str(sess.provider_user_id) != user_id:
                raise WodupError("session_expired", log_detail="currentUser.id mismatch against pinned session")
            tz = str(user.get("timeZone") or "UTC")
            raw_units = user.get("unitDefaults")
            unit_defaults: dict[str, Any] = raw_units if isinstance(raw_units, dict) else {}
            default_w_unit = str(unit_defaults.get("load") or "kg").strip().lower()
            if default_w_unit not in {"kg", "lb"}:
                default_w_unit = "kg"
            raw_height = str(unit_defaults.get("height") or "cm").strip().lower()
            default_m_unit = "cm" if raw_height == "cm" else "in"

            create_params, explicit_overrides = validate_weigh_in_fields(
                measurements={
                    "weight": weight,
                    "body_fat_percent": body_fat_percent,
                    "waist": waist,
                    "chest": chest,
                    "arm": arm,
                    "thigh": thigh,
                    "hip": hip,
                },
                weight_unit=weight_unit,
                measurement_unit=measurement_unit,
                default_weight_unit=default_w_unit,
                default_measurement_unit=default_m_unit,
                taken_at=taken_at,
                time_zone=tz,
                notes=notes,
                clear_fields=tuple(clear_fields or ()),
                is_update=existing_id is not None,
            )
            cleared = list(dict.fromkeys(clear_fields or ()))

            existing_list = [w for w in (user.get("weighIns") or []) if isinstance(w, dict)]
            existing_list.sort(key=lambda w: str(w.get("takenAt") or ""), reverse=True)
            latest_norm = normalize_weigh_in(existing_list[0]) if existing_list else None
            existing_ids = [str(w.get("id") or "") for w in existing_list if w.get("id")]

            if existing_id:
                matched = next((w for w in existing_list if str(w.get("id") or "") == existing_id), None)
                if matched is None:
                    raise invalid(f"existing_weigh_in_id '{existing_id}' was not found on your WodUp account")
                action = "update"
                preview_params = build_weigh_in_update_patch(matched, explicit_overrides, defaults=create_params)
                require_weigh_in_measurement(preview_params)
            else:
                action = "create"
                preview_params = create_params

            prepared_entry: dict[str, Any] = {
                "action": action,
                "existing_weigh_in_id": existing_id,
                "existing_ids_before": existing_ids,
                "create_params": create_params,
                "explicit_overrides": explicit_overrides,
            }
            preview: dict[str, Any] = {
                "action": action,
                "existing_weigh_in_id": existing_id,
                "weigh_in": preview_params,
                "latest": latest_norm,
            }
            used_today, cap = self._write_ledger.remaining_cap()
            token, expires_at = self._write_ledger.store_prepared(
                person_id=self.person_id,
                session_id=sess.session_id,
                session_generation=sess.generation,
                provider_user_id=user_id,
                wod_id=f"weigh_in:{existing_id or 'new'}",
                payload_hash=_payload_hash("weigh_in", [prepared_entry]),
                preview=preview,
                prepared_entries=[prepared_entry],
                kind="weigh_in",
                token_prefix="wwin_",
            )
            self.state.succeed("wodup_prepare_weigh_in")
            return {
                "confirm_token": token,
                "expires_at": expires_at,
                "writes_today": used_today,
                "daily_write_cap": cap,
                "preview": preview,
                "summary": format_weigh_in_preview(
                    action=action,
                    params=preview_params,
                    existing_id=existing_id,
                    latest=latest_norm,
                    changes=explicit_overrides if existing_id else {},
                    cleared=cleared,
                ),
            }
        except WodupError as exc:
            self.state.fail("wodup_prepare_weigh_in", exc.code)
            raise

    def commit_weigh_in(self, *, confirm_token: str) -> dict[str, Any]:
        """Commit a prepared WodUp weigh-in using its 10-minute single-use confirm_token."""
        self._check_connected()
        self._check_writes_allowed()
        sess = self.session.load()
        if sess is None:
            raise WodupError("not_signed_in")
        tok = confirm_token.strip()
        if not tok:
            raise invalid("confirm_token is required")

        mode, rec = self._write_ledger.claim_for_commit(
            token=tok,
            person_id=self.person_id,
            session_id=sess.session_id,
            session_generation=sess.generation,
            provider_user_id=sess.provider_user_id,
            expected_kind="weigh_in",
        )
        if mode == "replay":
            return {**rec, "replayed": True}

        entries = list(rec.get("entries") or [])
        entry: dict[str, Any] = entries[0] if entries and isinstance(entries[0], dict) else {}
        action = str(entry.get("action") or "create")

        try:
            try:
                self._check_connected()
                self._check_writes_allowed()
                if action == "update":
                    existing_id = str(entry.get("existing_weigh_in_id") or "")
                    live_data = self._backend.execute("WeighIns")
                    live_user = live_data.get("currentUser")
                    if not isinstance(live_user, dict):
                        raise WodupError("schema_changed", log_detail="missing currentUser on WeighIns")
                    expected_puid = str(rec.get("provider_user_id") or "")
                    if expected_puid and str(live_user.get("id") or "") != expected_puid:
                        raise WodupError("session_expired", log_detail="currentUser.id mismatch on weigh-in update")
                    live_list = [w for w in (live_user.get("weighIns") or []) if isinstance(w, dict)]
                    existing_obj = next((w for w in live_list if str(w.get("id") or "") == existing_id), None)
                    if existing_obj is None:
                        raise WodupError("not_found", log_detail=f"weigh-in {existing_id} missing on update")
                    patch = build_weigh_in_update_patch(
                        existing_obj,
                        dict(entry.get("explicit_overrides") or {}),
                        defaults=dict(entry.get("create_params") or {}),
                    )
                    require_weigh_in_measurement(patch)
                    resp = self._backend.execute_mutation(
                        "UpdateWeighIn",
                        {"input": {"weighInId": existing_id, "patch": patch}},
                    )
                    raw_upd = resp.get("updateWeighIn")
                    upd_user = raw_upd.get("currentUser") if isinstance(raw_upd, dict) else None
                    if not isinstance(upd_user, dict):
                        raise WodupError("outcome_unknown", log_detail="updateWeighIn returned null currentUser")
                    upd_list = [w for w in (upd_user.get("weighIns") or []) if isinstance(w, dict)]
                    matched = next((w for w in upd_list if str(w.get("id") or "") == existing_id), None)
                    if matched is None:
                        raise WodupError("outcome_unknown", log_detail="updated weigh-in missing from response")
                    receipt: dict[str, Any] = {
                        "action": "update",
                        "replayed": False,
                        "status": "updated",
                        "weigh_in": normalize_weigh_in(matched),
                    }
                else:
                    before_ids = {str(i) for i in (entry.get("existing_ids_before") or [])}
                    target_taken_at = str((entry.get("create_params") or {}).get("takenAt") or "")
                    resp = self._backend.execute_mutation(
                        "CreateWeighIn",
                        {"input": {"weighIn": entry["create_params"]}},
                    )
                    raw_crt = resp.get("createWeighIn")
                    crt_user = raw_crt.get("currentUser") if isinstance(raw_crt, dict) else None
                    if not isinstance(crt_user, dict):
                        raise WodupError("outcome_unknown", log_detail="createWeighIn returned null currentUser")
                    crt_list = [w for w in (crt_user.get("weighIns") or []) if isinstance(w, dict)]
                    new_items = [w for w in crt_list if w.get("id") and str(w["id"]) not in before_ids]
                    if not new_items:
                        raise WodupError("outcome_unknown", log_detail="created weigh-in not found in response")
                    new_items.sort(
                        key=lambda w: (
                            1 if str(w.get("takenAt") or "") == target_taken_at else 0,
                            str(w.get("takenAt") or ""),
                        ),
                        reverse=True,
                    )
                    receipt = {
                        "action": "create",
                        "replayed": False,
                        "status": "created",
                        "weigh_in": normalize_weigh_in(new_items[0]),
                    }
            except WodupError as exc:
                receipt = {
                    "action": action,
                    "replayed": False,
                    "status": "outcome_unknown" if exc.code == "outcome_unknown" else "failed",
                    "weigh_in": None,
                    "error": exc.payload(),
                }
        except BaseException:
            crash_receipt: dict[str, Any] = {
                "action": action,
                "replayed": False,
                "status": "outcome_unknown",
                "weigh_in": None,
                "error": WodupError("outcome_unknown").payload(),
            }
            self._write_ledger.finish_commit(token=tok, receipt=crash_receipt)
            self._write_ledger.append_audit({"event": "weigh_in_aborted", "action": action})
            raise

        self._write_ledger.finish_commit(token=tok, receipt=receipt)
        self._write_ledger.append_audit(
            {
                "event": "weigh_in_commit",
                "action": action,
                "status": receipt["status"],
                "weigh_in_id": (receipt.get("weigh_in") or {}).get("id"),
            }
        )
        if receipt["status"] in {"created", "updated"}:
            self.state.succeed("wodup_commit_weigh_in")
        else:
            err_code = str((receipt.get("error") or {}).get("code") or "rejected")
            self.state.fail("wodup_commit_weigh_in", err_code)
        return receipt


class Accounts:
    """Multi-user per-person service registry backed by ``account-connections`` (personal-only, ``max_shares=0``)."""

    def __init__(
        self,
        settings: Settings,
        *,
        backend_factory: Any | None = None,
    ) -> None:
        self.settings = settings
        self._backend_factory = backend_factory
        self._lock = threading.RLock()
        self._services: dict[str, WodupService] = {}
        self.settings.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name != "nt":
            os.chmod(self.settings.state_dir, 0o700)
        self.shared_state = StateStore(
            settings.state_dir,
            budget=settings.total_daily_budget if settings.people_mode else settings.daily_budget,
            name="shared.json",
        )
        self._authority_root = settings.state_dir / "connection-authority"
        self._authority_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name != "nt":
            os.chmod(self._authority_root, 0o700)
        self.people = People(self._authority_root)
        self.controls = Controls(self.people)

    def person_dir(self, person_id: str) -> Path:
        pid = check_person_id(person_id)
        if not self.settings.people_mode and pid == "default":
            return self.settings.state_dir
        people_root = self.settings.state_dir / "people"
        people_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = people_root / pid
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name != "nt":
            os.chmod(people_root, 0o700)
            os.chmod(path, 0o700)
        return path

    def ensure_person(
        self,
        person_id: str,
        *,
        identity: Identity | None = None,
        label: str | None = None,
        explicit: bool = False,
    ) -> None:
        pid = check_person_id(person_id)
        self.people.contact(
            pid,
            namespaces=[NAMESPACE],
            identity=identity,
            label=label,
            explicit=explicit,
            retained_credentials=False,
        )

    def is_disconnected(self, person_id: str) -> bool:
        pid = check_person_id(person_id)
        try:
            st = self.controls.status(pid, NAMESPACE)
        except FileNotFoundError:
            return False
        except Exception:
            # Fail closed on unreadable, corrupted, or permission-violating control records.
            return True
        return str(st.get("state") or "") in {"disconnected", "disconnecting"}

    def is_signed_in(self, person_id: str) -> bool:
        pid = check_person_id(person_id)
        return self.for_person(pid).session.load() is not None and not self.is_disconnected(pid)

    def begin_connect(self, person_id: str) -> str:
        """Start a fenced sign-in attempt and return its attempt token."""
        pid = check_person_id(person_id)
        self.ensure_person(pid)
        return self.controls.begin(pid, NAMESPACE)

    def disconnect(self, person_id: str) -> None:
        """Persist durable disconnect barrier first, then clear saved session."""
        pid = check_person_id(person_id)
        self.ensure_person(pid)
        svc = self.for_person(pid)

        def _clear() -> None:
            svc.session.clear()

        self.controls.disconnect(pid, NAMESPACE, delete=_clear)

    def publish_session(
        self,
        person_id: str,
        *,
        user_agent: str,
        cookies: list[dict[str, Any]],
        provider_user_id: str | None = None,
        account_hint: str | None = None,
        expected_attempt: str | None = None,
    ) -> bool:
        """Publish a verified session under the ``account-connections`` fence."""
        pid = check_person_id(person_id)
        self.ensure_person(pid)
        svc = self.for_person(pid)
        attempt = expected_attempt if expected_attempt is not None else self.controls.begin(pid, NAMESPACE)

        def _write() -> None:
            svc.session.write(
                user_agent=user_agent,
                cookies=cookies,
                provider_user_id=provider_user_id,
                account_hint=account_hint,
            )

        try:
            self.controls.publish(pid, NAMESPACE, attempt, _write, require_staged=False)
            return True
        except Exception:
            return False

    def for_person(self, person_id: str) -> WodupService:
        pid = check_person_id(person_id)
        with self._lock:
            existing = self._services.get(pid)
            if existing is not None:
                return existing
            self.ensure_person(pid)
            pdir = self.person_dir(pid)
            sess_name = "session.bin" if self.settings.session_key else "session.json"

            def _disconnected() -> bool:
                return self.is_disconnected(pid)

            session = LocalSession(
                pdir / sess_name,
                person_id=pid,
                session_key=self.settings.session_key,
                is_disconnected=_disconnected,
            )
            state = StateStore(
                pdir,
                budget=self.settings.account_daily_budget if self.settings.people_mode else self.settings.daily_budget,
            )
            backend = self._backend_factory(pid, session, state) if self._backend_factory else None
            svc = WodupService(
                person_id=pid,
                session=session,
                state=state,
                shared_state=self.shared_state if self.settings.people_mode else None,
                backend=backend,
                public_url=self.settings.public_url,
                is_disconnected=_disconnected,
                writes_enabled=self.settings.writes_enabled,
                daily_write_cap=self.settings.daily_write_cap,
                freeze_path=self.settings.freeze_path,
                person_dir=pdir,
            )
            self._services[pid] = svc
            return svc
