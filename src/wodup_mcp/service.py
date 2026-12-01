"""Synchronous service core and multi-user ``Accounts`` manager.

``WodupService`` speaks only to a ``WodupBackend`` Protocol (default: ``WodupGraphQLClient``), keeping a clean
seam to adopt WodUp's official Athlete REST API once it adds results, PRs, and gym WOD schedules.
"""

from __future__ import annotations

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
    normalize_movement_history,
    normalize_profile,
    normalize_prs,
    normalize_schedule,
    normalize_timeline,
    normalize_wod_detail,
)
from .session import LocalSession
from .site import WodupGraphQLClient
from .state import StateStore, iso

NAMESPACE = "wodup"
PERSON_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
WOD_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
MAX_TIMELINE_DAYS = 90
MAX_SCHEDULE_DAYS = 31
MAX_LIMIT = 100


class WodupBackend(Protocol):
    def execute(self, operation_name: str, variables: dict[str, Any] | None = None) -> dict[str, Any]: ...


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
    ) -> None:
        self.person_id = person_id
        self.session = session
        self.state = state
        self.shared_state = shared_state
        self.public_url = public_url
        self._is_disconnected = is_disconnected
        self._backend: WodupBackend = backend or WodupGraphQLClient(session, state, shared_state=shared_state)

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
            logged = self._logged_movements()

            if raw.isdigit():
                for _cnt, mov in logged:
                    if str(mov.get("id") or "") == raw:
                        chosen = mov
                        break
                if chosen is None:
                    chosen = {"id": raw, "name": None, "slug": None, "category": None}
            else:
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
            )
            self._services[pid] = svc
            return svc
