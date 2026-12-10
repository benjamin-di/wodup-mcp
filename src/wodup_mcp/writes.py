"""R2 Strength WOD logging: prepare -> single-use confirm_token -> durable commit.

Safety & durability invariants:
- Writes are off by default unless ``WODUP_WRITES_ENABLED=1`` and not frozen via ``wodup-mcp freeze``.
- Only ``Strength`` WOD components are accepted; non-Strength types fail cleanly in ``prepare``.
- ``prepare`` never mutates WodUp; it fetches live ``WodDetail``, ``CurrentUserProfile``, and prior
  logged loads, builds the exact ``StrengthResult`` payload, detects existing results to prevent
  silent overwrites, and mints a single-use 10-minute ``confirm_token`` bound to
  ``(person_id, session_generation, provider_user_id, payload_hash)``.
- ``commit`` persists per-entry intent under a per-account lock *before* any mutation I/O, records
  progress after each entry, fails closed on corrupt ledger files, converts crashed/abandoned
  ``in_progress`` holds into non-retryable ``outcome_unknown`` receipts, preserves untouched fields
  on ``updateResult`` full-merge, appends to a per-person audit log, enforces a daily UTC write cap,
  and returns the recorded receipt idempotently if the same ``confirm_token`` is replayed.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .errors import WodupError, invalid
from .fsio import atomic_write_json, locked
from .graphql import clean_text, wod_url

TOKEN_TTL_SECONDS = 600
MAX_ENTRIES_PER_LOG = 20
MAX_SETS_PER_ENTRY = 30
MAX_LEDGER_RECORDS = 100
VALID_LOAD_UNITS = frozenset({"kg", "lb"})
VALID_DURATION_UNITS = frozenset({"seconds", "minutes"})
VALID_MEASUREMENT_UNITS = frozenset({"cm", "in"})
VALID_SCALING = frozenset({"rx", "scaled"})
VALID_VISIBILITY = frozenset({"PROGRAM_COACHES", "COACHES", "GYMS", "PRIVATE"})
DEFAULT_VISIBILITY = "PROGRAM_COACHES"

WEIGH_IN_BOUNDS: dict[str, tuple[str, float, float]] = {
    "weight": ("weight", 20.0, 400.0),
    "body_fat_percent": ("bodyFatPercent", 1.0, 75.0),
    "waist": ("waist", 5.0, 250.0),
    "chest": ("chest", 5.0, 250.0),
    "arm": ("arm", 5.0, 250.0),
    "thigh": ("thigh", 5.0, 250.0),
    "hip": ("hip", 5.0, 250.0),
}
# Fields an update may explicitly clear (sent as GraphQL null; an omitted key keeps the stored value).
CLEARABLE_WEIGH_IN_FIELDS: dict[str, str] = {
    **{py_key: gql_key for py_key, (gql_key, _lo, _hi) in WEIGH_IN_BOUNDS.items()},
    "notes": "notes",
}
WEIGH_IN_METRIC_KEYS = tuple(gql_key for gql_key, _lo, _hi in WEIGH_IN_BOUNDS.values())

# Per-process opaque instance identifier used to detect abandoned in_progress holds after a crash/restart.
PROCESS_INSTANCE_ID = uuid.uuid4().hex


def _utc_today() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _payload_hash(wod_id: str, entries: list[dict[str, Any]]) -> str:
    canonical = json.dumps({"wod_id": wod_id, "entries": entries}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _parse_int_id(raw: Any) -> int | None:
    if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0:
        return raw
    if isinstance(raw, str) and raw.strip().isdigit():
        val = int(raw.strip())
        return val if val > 0 else None
    return None


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _component_movement_id(comp: dict[str, Any]) -> tuple[int, str]:
    workout = _as_dict(comp.get("workout"))
    details = _as_dict(workout.get("details"))
    raw_movs = _as_list(details.get("movements"))
    fallback_movs = _as_list(workout.get("movements"))
    name_by_id: dict[int, str] = {}
    for m in fallback_movs:
        if isinstance(m, dict):
            mid = _parse_int_id(m.get("id"))
            if mid is not None:
                name_by_id[mid] = str(clean_text(m.get("name"), max_len=120) or f"movement-{mid}")
    for m in raw_movs:
        if isinstance(m, dict):
            mid = _parse_int_id(m.get("id"))
            if mid is not None:
                return mid, name_by_id.get(mid, str(clean_text(workout.get("name"), max_len=120) or f"movement-{mid}"))
    for m in fallback_movs:
        if isinstance(m, dict):
            mid = _parse_int_id(m.get("id"))
            if mid is not None:
                return mid, name_by_id.get(mid, f"movement-{mid}")
    comp_label = clean_text(comp.get("prefix"), max_len=32) or str(comp.get("id") or "?")
    raise invalid(f"Component {comp_label} has no resolvable numeric movementId")


def _resolve_component(components: list[dict[str, Any]], selector: str) -> dict[str, Any]:
    needle = selector.strip()
    if not needle:
        raise invalid("component must be a non-empty prefix (e.g. 'A1') or wod_component_id")
    by_id = [c for c in components if str(c.get("id") or "") == needle]
    if len(by_id) == 1:
        return by_id[0]
    low = needle.casefold()
    by_prefix = [c for c in components if str(c.get("prefix") or "").strip().casefold() == low]
    if len(by_prefix) == 1:
        return by_prefix[0]
    if len(by_prefix) > 1:
        ids = ", ".join(str(c.get("id") or "") for c in by_prefix)
        raise invalid(f"Component prefix '{needle}' is ambiguous on this WOD; pass wod_component_id ({ids})")
    available = ", ".join(f"{clean_text(c.get('prefix'), max_len=32) or '?'} ({c.get('id')})" for c in components[:10])
    raise invalid(f"Component '{needle}' not found on this WOD (available: {available})")


def _validate_sets(raw_sets: Any, *, default_unit: str, movement_id: int) -> list[dict[str, Any]]:
    if not isinstance(raw_sets, list) or not 1 <= len(raw_sets) <= MAX_SETS_PER_ENTRY:
        raise invalid(f"sets must be a list of 1 to {MAX_SETS_PER_ENTRY} set objects")
    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_sets, 1):
        if not isinstance(item, dict):
            raise invalid(f"sets[{idx}] must be an object with reps or duration")
        reps = item.get("reps")
        duration = item.get("duration")
        if (reps is None) == (duration is None):
            raise invalid(f"sets[{idx}] must provide either reps or duration (not both)")
        load = item.get("load")
        if load is None:
            load = 0
        if isinstance(load, bool) or not isinstance(load, (int, float)) or not 0 <= float(load) <= 2000:
            raise invalid(f"sets[{idx}].load must be a number between 0 and 2000")
        unit = str(item.get("load_unit") or default_unit).strip().lower()
        if unit not in VALID_LOAD_UNITS:
            raise invalid(f"sets[{idx}].load_unit must be 'kg' or 'lb'")
        load_val: int | float = int(load) if float(load).is_integer() else round(float(load), 3)
        if reps is not None:
            if isinstance(reps, bool) or not isinstance(reps, int) or not 1 <= reps <= 1000:
                raise invalid(f"sets[{idx}].reps must be an integer between 1 and 1000")
            normalized.append({"load": load_val, "loadUnit": unit, "movementId": movement_id, "reps": reps})
        else:
            if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 1 <= float(duration) <= 7200:
                raise invalid(f"sets[{idx}].duration must be a number between 1 and 7200")
            dur_unit = str(item.get("duration_unit") or "seconds").strip().lower()
            if dur_unit not in VALID_DURATION_UNITS:
                raise invalid(f"sets[{idx}].duration_unit must be 'seconds' or 'minutes'")
            dur_val: int | float = int(duration) if float(duration).is_integer() else round(float(duration), 2)
            normalized.append(
                {
                    "duration": dur_val,
                    "durationUnit": dur_unit,
                    "load": load_val,
                    "loadUnit": unit,
                    "movementId": movement_id,
                }
            )
    return normalized


class WriteLedger:
    """Durable per-person write ledger (pending confirm tokens, daily write cap, commit receipts, audit log)."""

    def __init__(self, directory: Path, *, daily_cap: int = 20) -> None:
        self.path = Path(directory) / "write-ledger.json"
        self.audit_path = Path(directory) / "write-audit.jsonl"
        self._lock_path = self.path.with_name(".write-ledger.lock")
        self.daily_cap = daily_cap

    def _read_unlocked(self) -> dict[str, Any]:
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {"write_date": _utc_today(), "writes_today": 0, "tokens": {}}
        except OSError as exc:
            raise WodupError("internal_error", log_detail=f"write-ledger unreadable: {type(exc).__name__}") from exc
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise WodupError("internal_error", log_detail="write-ledger corrupted JSON") from exc
        if not isinstance(data, dict) or not isinstance(data.get("tokens"), dict):
            raise WodupError("internal_error", log_detail="write-ledger invalid schema")
        return data

    def _write_unlocked(self, data: dict[str, Any]) -> None:
        tokens = data.get("tokens")
        if isinstance(tokens, dict) and len(tokens) > MAX_LEDGER_RECORDS:
            # Never evict active in_progress holds or outcome_unknown receipts.
            pinned = {
                k: v
                for k, v in tokens.items()
                if isinstance(v, dict)
                and (
                    v.get("state") == "in_progress"
                    or _as_dict(v.get("receipt")).get("status") == "outcome_unknown"
                    or any(
                        isinstance(o, dict) and o.get("status") == "outcome_unknown"
                        for o in _as_list(_as_dict(v.get("receipt")).get("outcomes"))
                    )
                )
            }
            evictable = [(k, v) for k, v in tokens.items() if k not in pinned]
            evictable.sort(key=lambda kv: float(_as_dict(kv[1]).get("created_at") or 0.0))
            keep_count = max(0, MAX_LEDGER_RECORDS - len(pinned))
            kept = dict(evictable[-keep_count:]) if keep_count else {}
            data["tokens"] = {**kept, **pinned}
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        atomic_write_json(self.path, data)
        if os.name != "nt":
            os.chmod(self.path, 0o600)

    def append_audit(self, event: dict[str, Any]) -> None:
        """Append one durable audit record (no secrets) to per-person ``write-audit.jsonl``."""
        record = {"ts": _utc_now_iso(), **event}
        line = json.dumps(record, separators=(",", ":"), ensure_ascii=False) + "\n"
        with locked(self._lock_path):
            self.audit_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd = os.open(self.audit_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, line.encode("utf-8"))
                os.fsync(fd)
            finally:
                os.close(fd)

    def _roll_day(self, data: dict[str, Any]) -> None:
        today = _utc_today()
        if data.get("write_date") != today:
            data["write_date"] = today
            data["writes_today"] = 0

    def remaining_cap(self) -> tuple[int, int]:
        with locked(self._lock_path):
            data = self._read_unlocked()
            self._roll_day(data)
            used = int(data.get("writes_today") or 0)
            return used, self.daily_cap

    def store_prepared(
        self,
        *,
        person_id: str,
        session_generation: int,
        provider_user_id: str | None,
        wod_id: str,
        payload_hash: str,
        preview: dict[str, Any],
        prepared_entries: list[dict[str, Any]],
        gym_slug: str | None = None,
        session_id: str = "",
        kind: str = "wod_log",
        token_prefix: str = "wlog_",
        now: float | None = None,
    ) -> tuple[str, str]:
        ts = time.time() if now is None else now
        token = token_prefix + secrets.token_urlsafe(24)
        thash = _token_hash(token)
        expires_at = ts + TOKEN_TTL_SECONDS
        expires_iso = datetime.fromtimestamp(expires_at, tz=UTC).isoformat().replace("+00:00", "Z")
        with locked(self._lock_path):
            data = self._read_unlocked()
            self._roll_day(data)
            tokens = data.setdefault("tokens", {})
            tokens[thash] = {
                "kind": kind,
                "person_id": person_id,
                "session_id": session_id,
                "session_generation": session_generation,
                "provider_user_id": provider_user_id,
                "wod_id": wod_id,
                "gym_slug": gym_slug,
                "payload_hash": payload_hash,
                "created_at": ts,
                "expires_at": expires_at,
                "expires_iso": expires_iso,
                "state": "prepared",
                "preview": preview,
                "entries": prepared_entries,
                "partial_outcomes": [],
                "receipt": None,
            }
            self._write_unlocked(data)
        return token, expires_iso

    def claim_for_commit(
        self,
        *,
        token: str,
        person_id: str,
        session_generation: int,
        provider_user_id: str | None,
        session_id: str = "",
        expected_kind: str = "wod_log",
        now: float | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Atomically validate and mark intent ``in_progress`` before any provider I/O.

        Returns ``("replay", receipt)`` if the token was already committed (or recovered from a
        crashed ``in_progress`` hold into an ``outcome_unknown`` receipt), or ``("execute", record)``
        when freshly claimed.
        """
        ts = time.time() if now is None else now
        thash = _token_hash(token)
        with locked(self._lock_path):
            data = self._read_unlocked()
            self._roll_day(data)
            tokens = _as_dict(data.get("tokens"))
            rec = tokens.get(thash)
            if not isinstance(rec, dict) or rec.get("person_id") != person_id:
                raise WodupError("confirm_token_expired")
            rec_kind = str(rec.get("kind") or "wod_log")
            if rec_kind != expected_kind:
                raise WodupError("confirm_token_expired", log_detail=f"token kind mismatch: {rec_kind}")
            state = str(rec.get("state") or "")
            if state == "committed" and isinstance(rec.get("receipt"), dict):
                return "replay", dict(rec["receipt"])
            if state == "in_progress":
                owner_instance = str(rec.get("owner_instance") or "")
                if owner_instance == PROCESS_INSTANCE_ID:
                    raise WodupError("busy", log_detail="commit already in progress for confirm_token")
                # Abandoned by a crashed/restarted process -> finalize as non-retryable outcome_unknown receipt.
                if rec_kind == "weigh_in":
                    first_entry = _as_dict(_as_list(rec.get("entries"))[0]) if _as_list(rec.get("entries")) else {}
                    recovered_wi: dict[str, Any] = {
                        "action": str(first_entry.get("action") or "create"),
                        "replayed": True,
                        "status": "outcome_unknown",
                        "weigh_in": None,
                        "error": WodupError("outcome_unknown").payload(),
                    }
                    rec["state"] = "committed"
                    rec["finished_at"] = _utc_now_iso()
                    rec["receipt"] = recovered_wi
                    self._write_unlocked(data)
                    return "replay", recovered_wi
                recorded = list(_as_list(rec.get("partial_outcomes")))
                entries = list(_as_list(rec.get("entries")))
                done_comp_ids = {str(_as_dict(o).get("wod_component_id") or "") for o in recorded}
                for entry in entries:
                    if not isinstance(entry, dict):
                        continue
                    cid = str(entry.get("wod_component_id") or "")
                    if cid not in done_comp_ids:
                        recorded.append(
                            {
                                "wod_component_id": cid,
                                "prefix": entry.get("prefix"),
                                "action": entry.get("action"),
                                "status": "outcome_unknown",
                                "error": WodupError("outcome_unknown").payload(),
                            }
                        )
                recovered_receipt: dict[str, Any] = {
                    "wod_id": str(rec.get("wod_id") or ""),
                    "url": wod_preview_url(
                        str(rec.get("wod_id") or ""),
                        clean_text(rec.get("gym_slug"), max_len=120),
                    ),
                    "replayed": True,
                    "committed_count": sum(1 for o in recorded if o.get("status") in {"created", "updated"}),
                    "failed_count": sum(1 for o in recorded if o.get("status") not in {"created", "updated"}),
                    "verified_result_ids": [],
                    "outcomes": recorded,
                }
                rec["state"] = "committed"
                rec["finished_at"] = _utc_now_iso()
                rec["receipt"] = recovered_receipt
                self._write_unlocked(data)
                return "replay", recovered_receipt
            if float(rec.get("expires_at") or 0.0) < ts:
                raise WodupError("confirm_token_expired")
            # Fence stale writers across disconnect/reconnect or account change.
            expected_sid = str(rec.get("session_id") or "")
            if expected_sid and expected_sid != session_id:
                raise WodupError("confirm_token_expired", log_detail="session_id changed since prepare")
            if int(rec.get("session_generation") or 0) != session_generation:
                raise WodupError("confirm_token_expired", log_detail="session generation changed since prepare")
            expected_puid = rec.get("provider_user_id")
            if expected_puid and provider_user_id and str(expected_puid) != str(provider_user_id):
                raise WodupError("confirm_token_expired", log_detail="provider_user_id changed since prepare")
            entries = list(_as_list(rec.get("entries")))
            used = int(data.get("writes_today") or 0)
            if used + len(entries) > self.daily_cap:
                raise WodupError(
                    "over_cap",
                    log_detail=f"writes_today={used}, need={len(entries)}, cap={self.daily_cap}",
                )
            data["writes_today"] = used + len(entries)
            rec["state"] = "in_progress"
            rec["owner_instance"] = PROCESS_INSTANCE_ID
            rec["started_at"] = _utc_now_iso()
            rec["partial_outcomes"] = []
            self._write_unlocked(data)
            return "execute", json.loads(json.dumps(rec))

    def record_entry_progress(self, *, token: str, outcome: dict[str, Any]) -> None:
        thash = _token_hash(token)
        with locked(self._lock_path):
            data = self._read_unlocked()
            rec = _as_dict(data.get("tokens")).get(thash)
            if isinstance(rec, dict):
                partial = list(_as_list(rec.get("partial_outcomes")))
                partial.append(outcome)
                rec["partial_outcomes"] = partial
                self._write_unlocked(data)

    def finish_commit(self, *, token: str, receipt: dict[str, Any]) -> None:
        thash = _token_hash(token)
        with locked(self._lock_path):
            data = self._read_unlocked()
            rec = _as_dict(data.get("tokens")).get(thash)
            if isinstance(rec, dict):
                rec["state"] = "committed"
                rec["finished_at"] = _utc_now_iso()
                rec["receipt"] = receipt
                self._write_unlocked(data)


def build_update_patch(existing: dict[str, Any], entry_spec: dict[str, Any]) -> dict[str, Any]:
    """Full-merge ``UpdateResultInput.patch`` from an existing ``ResultDetail`` record.

    Preserves ``existing``'s ``visibility``, ``scaling``, ``doneOn``, ``doneAt``, ``notes``,
    ``perceivedExertion``, and sibling ``details`` keys unless the caller explicitly supplied overrides.
    """
    overrides = _as_dict(entry_spec.get("explicit_overrides"))
    base_input = _as_dict(entry_spec.get("result_input"))
    raw_existing_details = existing.get("details")
    if isinstance(raw_existing_details, str):
        try:
            raw_existing_details = json.loads(raw_existing_details)
        except ValueError:
            raw_existing_details = {}
    existing_details = dict(_as_dict(raw_existing_details))
    new_sets = _as_dict(base_input.get("details")).get("sets")
    merged_details = {**existing_details, "sets": new_sets}
    if "rest" not in merged_details:
        merged_details["rest"] = {"type": "as_needed"}

    merged: dict[str, Any] = {
        "details": merged_details,
        "doneAt": existing.get("doneAt") or base_input["doneAt"],
        "doneOn": overrides["doneOn"] if "doneOn" in overrides else (existing.get("doneOn") or base_input["doneOn"]),
        "scaling": overrides["scaling"] if "scaling" in overrides else (existing.get("scaling") or "rx"),
        "status": existing.get("status") or base_input.get("status") or "completed",
        "timeZone": existing.get("timeZone") or base_input.get("timeZone") or "UTC",
        "type": existing.get("type") or base_input["type"],
        "userId": str(existing.get("userId") or base_input["userId"]),
        "visibility": (
            overrides["visibility"] if "visibility" in overrides else (existing.get("visibility") or DEFAULT_VISIBILITY)
        ),
    }
    for key in ("wodId", "wodComponentId", "workoutId", "gymId", "prefix", "isAlternating", "feeling"):
        val = existing.get(key) if existing.get(key) is not None else base_input.get(key)
        if val is not None:
            merged[key] = val
    if "perceivedExertion" in overrides:
        merged["perceivedExertion"] = overrides["perceivedExertion"]
    elif existing.get("perceivedExertion") is not None:
        merged["perceivedExertion"] = existing["perceivedExertion"]
    if "notes" in overrides:
        merged["notes"] = overrides["notes"]
    elif existing.get("notes") is not None:
        merged["notes"] = existing["notes"]
    return merged


def prior_loads_by_movement(prs_data: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """Index the athlete's heaviest/most-recent logged load per numeric movement ID."""
    user = _as_dict(prs_data.get("currentUser"))
    out: dict[int, dict[str, Any]] = {}
    for item in _as_list(user.get("heaviestLoadStats")):
        if not isinstance(item, dict):
            continue
        mov = _as_dict(item.get("movement"))
        mid = _parse_int_id(mov.get("id"))
        if mid is not None:
            out[mid] = {
                "load": item.get("load"),
                "load_unit": clean_text(item.get("loadUnit"), max_len=16),
                "reps": item.get("reps"),
                "done_at": clean_text(item.get("doneAt"), max_len=64),
            }
    return out


def _format_set(s: dict[str, Any]) -> str:
    if "duration" in s:
        u = "s" if s.get("durationUnit") == "seconds" else "m"
        load = s.get("load")
        load_note = f"@{load}{s.get('loadUnit', 'kg')}" if load else ""
        return f"{s['duration']}{u}{load_note}"
    return f"{s['reps']}x{s['load']}{s['loadUnit']}"


def format_preview_text(wod_name: str, wod_id: str, done_on: str, visibility: str, items: list[dict[str, Any]]) -> str:
    lines = [f"Prepared WodUp log for {wod_name} (wod_id={wod_id}, date={done_on}, visibility={visibility}):"]
    for item in items:
        sets_str = ", ".join(_format_set(s) for s in item["sets"])
        prior = item.get("prior_best")
        prior_note = f" | prior best: {prior['reps']}x{prior['load']}{prior['load_unit']}" if prior else ""
        scaling_label = item.get("scaling") or "unchanged"
        lines.append(
            f"- [{item['action'].upper()}] {item['prefix'] or item['wod_component_id']} {item['movement_name']}: "
            f"{sets_str} ({scaling_label}){prior_note}"
        )
    lines.append("Confirm with the user, then call wodup_commit_wod_log(confirm_token=...) within 10 minutes.")
    return "\n".join(lines)


def wod_preview_url(wod_id: str, gym_slug: str | None = None) -> str | None:
    return wod_url(wod_id, gym_slug)


def parse_taken_at(raw: str | None) -> str:
    if raw is None:
        return _utc_now_iso()
    text = raw.strip()
    if not text:
        raise invalid("taken_at must be an ISO-8601 date (YYYY-MM-DD) or timestamp")
    if len(text) == 10:
        try:
            dt = datetime.fromisoformat(text + "T00:00:00+00:00")
        except ValueError:
            raise invalid("taken_at must be an ISO-8601 date (YYYY-MM-DD) or timestamp") from None
        return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")
    norm = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError:
        raise invalid("taken_at must be an ISO-8601 date (YYYY-MM-DD) or timestamp") from None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def validate_weigh_in_fields(
    *,
    measurements: dict[str, float | None],
    weight_unit: str | None,
    measurement_unit: str | None,
    default_weight_unit: str,
    default_measurement_unit: str,
    taken_at: str | None,
    time_zone: str,
    notes: str | None,
    clear_fields: list[str] | tuple[str, ...] = (),
    is_update: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Validate weigh-in inputs and return ``(create_params, explicit_overrides)``.

    Cleared fields appear in ``explicit_overrides`` with value ``None`` so the update patch sends an
    explicit GraphQL null; a missing argument means "keep the stored value", never "clear".
    """
    gql_values: dict[str, Any] = {}
    explicit: dict[str, Any] = {}
    has_metric = False
    for py_key, (gql_key, lo, hi) in WEIGH_IN_BOUNDS.items():
        val = measurements.get(py_key)
        if val is None:
            continue
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not lo <= float(val) <= hi:
            raise invalid(f"{py_key} must be a number between {lo:g} and {hi:g}")
        rounded = round(float(val), 2)
        gql_values[gql_key] = rounded
        explicit[gql_key] = rounded
        has_metric = True

    cleared = list(dict.fromkeys(clear_fields or ()))
    if cleared and not is_update:
        raise invalid("clear_fields requires existing_weigh_in_id; a new weigh-in has nothing to clear")
    for py_key in cleared:
        if py_key not in CLEARABLE_WEIGH_IN_FIELDS:
            raise invalid(f"clear_fields entries must be one of: {', '.join(CLEARABLE_WEIGH_IN_FIELDS)}")
        if measurements.get(py_key) is not None or (py_key == "notes" and notes is not None):
            raise invalid(f"{py_key} cannot be both set and cleared in one request")

    if not has_metric and not is_update:
        raise invalid(
            "At least one measurement (weight, body_fat_percent, waist, chest, arm, thigh, or hip) is required"
        )

    w_unit = (weight_unit or default_weight_unit).strip().lower()
    if w_unit not in VALID_LOAD_UNITS:
        raise invalid("weight_unit must be 'kg' or 'lb'")
    m_unit = (measurement_unit or default_measurement_unit).strip().lower()
    if m_unit not in VALID_MEASUREMENT_UNITS:
        raise invalid("measurement_unit must be 'cm' or 'in'")
    if weight_unit is not None:
        explicit["weightUnit"] = w_unit
    if measurement_unit is not None:
        explicit["measurementUnit"] = m_unit

    taken_iso = parse_taken_at(taken_at)
    if taken_at is not None:
        explicit["takenAt"] = taken_iso

    if notes is not None:
        if not isinstance(notes, str) or len(notes) > 500:
            raise invalid("notes must be a string up to 500 characters")
        cleaned = clean_text(notes, max_len=500)
        if is_update and cleaned is None:
            raise invalid("Blank notes on update. Omit notes to keep them or use clear_fields to remove them")
        gql_values["notes"] = cleaned
        explicit["notes"] = cleaned

    for py_key in cleared:
        explicit[CLEARABLE_WEIGH_IN_FIELDS[py_key]] = None
    if is_update and not explicit:
        raise invalid("An update needs at least one change: a new measurement, units, taken_at, notes, or clear_fields")

    create_params: dict[str, Any] = {
        **gql_values,
        "weightUnit": w_unit,
        "measurementUnit": m_unit,
        "takenAt": taken_iso,
        "timeZone": time_zone or "UTC",
    }
    return create_params, explicit


def require_weigh_in_measurement(params: dict[str, Any]) -> None:
    """Refuse an update that would leave the weigh-in without any measurement."""
    if not any(params.get(key) is not None for key in WEIGH_IN_METRIC_KEYS):
        raise invalid(
            "The update would leave no measurement on this weigh-in; keep at least one of weight, "
            "body_fat_percent, waist, chest, arm, thigh, or hip"
        )


def build_weigh_in_update_patch(
    existing: dict[str, Any],
    explicit_overrides: dict[str, Any],
    *,
    defaults: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Preserve untouched fields on ``UpdateWeighInParams`` unless explicitly overridden."""
    fallback = defaults or {}
    patch: dict[str, Any] = {}
    for key in (
        "weight",
        "weightUnit",
        "bodyFatPercent",
        "waist",
        "chest",
        "arm",
        "thigh",
        "hip",
        "measurementUnit",
        "takenAt",
        "timeZone",
        "notes",
    ):
        if key in explicit_overrides:
            patch[key] = explicit_overrides[key]
        elif existing.get(key) is not None:
            patch[key] = existing[key]
        elif key in ("weightUnit", "measurementUnit", "timeZone") and fallback.get(key) is not None:
            patch[key] = fallback[key]
    return patch


def format_weigh_in_preview(
    *,
    action: str,
    params: dict[str, Any],
    existing_id: str | None,
    latest: dict[str, Any] | None,
    changes: dict[str, Any],
    cleared: list[str] | tuple[str, ...] = (),
) -> str:
    parts: list[str] = []
    if params.get("weight") is not None:
        parts.append(f"weight={params['weight']}{params.get('weightUnit', 'kg')}")
    if params.get("bodyFatPercent") is not None:
        parts.append(f"body_fat={params['bodyFatPercent']}%")
    m_unit = params.get("measurementUnit", "cm")
    for k in ("waist", "chest", "arm", "thigh", "hip"):
        if params.get(k) is not None:
            parts.append(f"{k}={params[k]}{m_unit}")
    if "takenAt" in changes:
        parts.append(f"taken_at={changes['takenAt']}")
    if note_excerpt := clean_text(changes.get("notes"), max_len=80):
        parts.append(f"notes={note_excerpt!r}")
    if cleared:
        parts.append(f"cleared={'+'.join(cleared)}")
    metrics_str = ", ".join(parts)
    target = f"weigh_in_id={existing_id}" if existing_id else f"taken_at={params.get('takenAt')}"
    lines = [f"Prepared WodUp weigh-in [{action.upper()}] ({target}): {metrics_str}"]
    if latest and not existing_id:
        prev_w = (
            f"{latest.get('weight')}{latest.get('weight_unit') or ''}" if latest.get("weight") is not None else "n/a"
        )
        prev_bf = f", {latest.get('body_fat_percent')}% BF" if latest.get("body_fat_percent") is not None else ""
        lines.append(f"Latest on WodUp: {prev_w}{prev_bf} ({latest.get('taken_at')})")
    lines.append("Confirm with the user, then call wodup_commit_weigh_in(confirm_token=...) within 10 minutes.")
    return "\n".join(lines)
