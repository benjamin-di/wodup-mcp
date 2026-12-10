"""Comprehensive R2 Strength WOD logging safety, durability, and edge-case tests."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import fixtures
import pytest

from wodup_mcp import cli
from wodup_mcp.errors import WodupError
from wodup_mcp.service import WodupService
from wodup_mcp.session import LocalSession
from wodup_mcp.state import StateStore
from wodup_mcp.writes import PROCESS_INSTANCE_ID, WriteLedger, build_update_patch


def _strength_wod(
    *,
    wod_id: str = "wod-701",
    can_log: bool = True,
    existing_results: list[dict[str, Any]] | None = None,
    two_components: bool = False,
) -> dict[str, Any]:
    comps: list[dict[str, Any]] = [
        {
            "id": "comp-a1",
            "prefix": "A1",
            "workout": {
                "id": "wk-a1",
                "type": "Strength",
                "name": "Back Squat",
                "description": "4 x 6 @ 80 kg",
                "details": {"movements": [{"id": 2, "load": "80", "loadUnit": "kg", "reps": "6"}]},
                "movements": [{"id": "2", "name": "Back Squat"}],
            },
        }
    ]
    if two_components:
        comps.append(
            {
                "id": "comp-a2",
                "prefix": "A2",
                "workout": {
                    "id": "wk-a2",
                    "type": "Strength",
                    "name": "Deadlift",
                    "description": "3 x 5 @ 110 kg",
                    "details": {"movements": [{"id": 5, "load": "110", "loadUnit": "kg", "reps": "5"}]},
                    "movements": [{"id": "5", "name": "Deadlift"}],
                },
            }
        )
    return {
        "wod": {
            "id": wod_id,
            "name": "Lower Strength",
            "occursOn": "2026-12-02",
            "published": True,
            "currentUserCanLog": can_log,
            "coachNotes": None,
            "preNotes": None,
            "postNotes": None,
            "gym": {
                "id": "gym-1",
                "name": "Harbour Strength",
                "slug": "harbour-strength",
                "timeZone": "Asia/Hong_Kong",
            },
            "wodComponents": comps,
            "results": existing_results if existing_results is not None else [],
        }
    }


def _existing_result_detail(
    *,
    result_id: str = "res-901",
    user_id: str = "user-101",
    res_type: str = "StrengthResult",
    wod_id: str = "wod-701",
    comp_id: str = "comp-a1",
    visibility: str = "PRIVATE",
    scaling: str = "scaled",
) -> dict[str, Any]:
    return {
        "result": {
            "id": result_id,
            "type": res_type,
            "score": "75 kg",
            "pr": False,
            "scaling": scaling,
            "visibility": visibility,
            "status": "completed",
            "doneOn": "2026-12-01",
            "doneAt": "2026-12-01T08:30:00Z",
            "timeZone": "Asia/Hong_Kong",
            "userId": user_id,
            "wodId": wod_id,
            "wodComponentId": comp_id,
            "workoutId": "wk-a1",
            "gymId": "gym-1",
            "prefix": "A1",
            "perceivedExertion": 7,
            "notes": "existing note",
            "description": "4 x 6 @ 75 kg",
            "details": {
                "rest": {"type": "fixed", "seconds": 120},
                "sets": [{"load": 75, "loadUnit": "kg", "movementId": 2, "reps": 6}],
            },
            "isAlternating": False,
            "feeling": None,
        }
    }


class _ScriptedBackend:
    """Deterministic WodupBackend test double with programmable operation handlers."""

    def __init__(self, handlers: dict[str, Any]) -> None:
        self.handlers = handlers
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def _dispatch(self, operation_name: str, variables: dict[str, Any] | None) -> dict[str, Any]:
        vars_dict = dict(variables or {})
        self.calls.append((operation_name, vars_dict))
        handler = self.handlers.get(operation_name)
        if callable(handler):
            return handler(vars_dict)
        if isinstance(handler, Exception):
            raise handler
        if isinstance(handler, dict):
            return handler
        raise AssertionError(f"Unhandled GraphQL operation: {operation_name}")

    def execute(self, operation_name: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._dispatch(operation_name, variables)

    def execute_mutation(self, operation_name: str, variables: dict[str, Any]) -> dict[str, Any]:
        return self._dispatch(operation_name, variables)


def _base_handlers(wod_payload: dict[str, Any] | None = None) -> dict[str, Any]:
    wod_obj = wod_payload if wod_payload is not None else _strength_wod()

    def _prepare_ctx(_v: dict[str, Any]) -> dict[str, Any]:
        wd = wod_obj(_v) if callable(wod_obj) else wod_obj
        user = {
            **fixtures.CURRENT_USER_DATA["currentUser"],
            "heaviestLoadStats": fixtures.PRS_DATA["currentUser"]["heaviestLoadStats"],
        }
        return {"wod": wd.get("wod"), "currentUser": user}

    return {
        "CurrentUserProfile": fixtures.CURRENT_USER_DATA,
        "WodDetail": wod_obj,
        "PrepareWodLogContext": _prepare_ctx,
        "AthletePrsAndStats": fixtures.PRS_DATA,
        "WeighIns": {
            "currentUser": {
                "id": "user-101",
                "timeZone": "Asia/Hong_Kong",
                "unitDefaults": {"load": "kg", "distance": "meters", "height": "cm"},
                "weighIns": [
                    {
                        "id": "wi-100",
                        "takenAt": "2026-11-15T07:30:00Z",
                        "weight": 82.5,
                        "weightUnit": "kg",
                        "bodyFatPercent": 15.2,
                        "waist": 84.0,
                        "chest": None,
                        "arm": None,
                        "thigh": None,
                        "hip": None,
                        "measurementUnit": "cm",
                        "timeZone": "Asia/Hong_Kong",
                        "notes": "Morning scale",
                    }
                ],
            }
        },
        "CreateWeighIn": lambda v: {
            "createWeighIn": {
                "currentUser": {
                    "id": "user-101",
                    "weighIns": [
                        {"id": "wi-new-1", **v["input"]["weighIn"]},
                        {
                            "id": "wi-100",
                            "takenAt": "2026-11-15T07:30:00Z",
                            "weight": 82.5,
                            "weightUnit": "kg",
                            "bodyFatPercent": 15.2,
                            "waist": 84.0,
                            "measurementUnit": "cm",
                            "timeZone": "Asia/Hong_Kong",
                            "notes": "Morning scale",
                        },
                    ],
                }
            }
        },
        "UpdateWeighIn": lambda v: {
            "updateWeighIn": {
                "currentUser": {
                    "id": "user-101",
                    "weighIns": [{"id": v["input"]["weighInId"], **v["input"]["patch"]}],
                }
            }
        },
        "CreateStrengthResult": lambda v: {
            "createResult": {
                "result": {
                    "id": "res-new-1",
                    "type": "StrengthResult",
                    "score": "80 kg",
                    "pr": False,
                    "scaling": "rx",
                    "visibility": "PROGRAM_COACHES",
                    "doneOn": "2026-12-02",
                    "doneAt": "2026-12-02T00:00:00Z",
                    "description": "4 x 6 @ 80 kg",
                    "details": v["input"]["result"]["details"],
                }
            }
        },
        "UpdateStrengthResult": lambda v: {
            "updateResult": {
                "result": {
                    "id": v["input"]["resultId"],
                    "type": "StrengthResult",
                    "score": "85 kg",
                    "pr": False,
                    "scaling": v["input"]["patch"]["scaling"],
                    "visibility": v["input"]["patch"]["visibility"],
                    "doneOn": v["input"]["patch"]["doneOn"],
                    "doneAt": v["input"]["patch"]["doneAt"],
                    "description": "4 x 6 @ 85 kg",
                    "details": v["input"]["patch"]["details"],
                }
            }
        },
        "ResultDetail": _existing_result_detail(),
    }


def _make_service(
    tmp_path: Path,
    handlers: dict[str, Any],
    *,
    writes_enabled: bool = True,
    daily_write_cap: int = 20,
    disconnected_flag: dict[str, bool] | None = None,
) -> tuple[WodupService, LocalSession]:
    person_dir = tmp_path / "people" / "local"
    person_dir.mkdir(parents=True, exist_ok=True)
    session = LocalSession(person_dir / "session.json")
    session.write(
        user_agent="test-ua",
        cookies=[{"name": "session_token", "value": "tok-valid", "domain": "www.wodup.com", "path": "/"}],
        provider_user_id="user-101",
    )
    state = StateStore(person_dir, budget=500)
    flag = disconnected_flag if disconnected_flag is not None else {"value": False}
    svc = WodupService(
        person_id="local",
        session=session,
        state=state,
        backend=_ScriptedBackend(handlers),
        is_disconnected=lambda: flag["value"],
        writes_enabled=writes_enabled,
        daily_write_cap=daily_write_cap,
        freeze_path=tmp_path / "writes.frozen",
        person_dir=person_dir,
    )
    return svc, session


def test_confirm_token_ttl_expiry(tmp_path: Path) -> None:
    ledger = WriteLedger(tmp_path / "people" / "local", daily_cap=20)
    token, _ = ledger.store_prepared(
        person_id="local",
        session_generation=1,
        provider_user_id="u-100",
        wod_id="wod-701",
        payload_hash="h1",
        preview={},
        prepared_entries=[{"wod_component_id": "comp-a1", "action": "create"}],
        now=1000.0,
    )
    with pytest.raises(WodupError) as exc:
        ledger.claim_for_commit(
            token=token,
            person_id="local",
            session_generation=1,
            provider_user_id="u-100",
            now=1601.0,
        )
    assert exc.value.code == "confirm_token_expired"


def test_over_cap_and_utc_day_rollover(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ledger = WriteLedger(tmp_path / "people" / "local", daily_cap=1)
    monkeypatch.setattr("wodup_mcp.writes._utc_today", lambda: "2026-12-02")
    t1, _ = ledger.store_prepared(
        person_id="local",
        session_generation=1,
        provider_user_id="u-100",
        wod_id="wod-701",
        payload_hash="h1",
        preview={},
        prepared_entries=[{"wod_component_id": "comp-a1", "action": "create"}],
    )
    t2, _ = ledger.store_prepared(
        person_id="local",
        session_generation=1,
        provider_user_id="u-100",
        wod_id="wod-701",
        payload_hash="h2",
        preview={},
        prepared_entries=[{"wod_component_id": "comp-a1", "action": "create"}],
    )
    mode, _ = ledger.claim_for_commit(token=t1, person_id="local", session_generation=1, provider_user_id="u-100")
    assert mode == "execute"
    with pytest.raises(WodupError) as exc:
        ledger.claim_for_commit(token=t2, person_id="local", session_generation=1, provider_user_id="u-100")
    assert exc.value.code == "over_cap"

    # Next UTC day resets writes_today so t2 can now be claimed.
    monkeypatch.setattr("wodup_mcp.writes._utc_today", lambda: "2026-12-03")
    mode2, _ = ledger.claim_for_commit(token=t2, person_id="local", session_generation=1, provider_user_id="u-100")
    assert mode2 == "execute"


def test_corrupt_write_ledger_fails_closed(tmp_path: Path) -> None:
    ledger = WriteLedger(tmp_path / "people" / "local", daily_cap=20)
    ledger.path.parent.mkdir(parents=True, exist_ok=True)
    ledger.path.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(WodupError) as exc:
        ledger.remaining_cap()
    assert exc.value.code == "internal_error"

    ledger.path.write_text('{"tokens": "not-a-dict"}', encoding="utf-8")
    with pytest.raises(WodupError) as exc2:
        ledger.remaining_cap()
    assert exc2.value.code == "internal_error"


def test_crashed_in_progress_hold_recovers_as_outcome_unknown_not_busy(tmp_path: Path) -> None:
    ledger = WriteLedger(tmp_path / "people" / "local", daily_cap=20)
    token, _ = ledger.store_prepared(
        person_id="local",
        session_generation=1,
        provider_user_id="u-100",
        wod_id="wod-701",
        payload_hash="h1",
        preview={},
        prepared_entries=[
            {"wod_component_id": "comp-a1", "prefix": "A1", "action": "create"},
            {"wod_component_id": "comp-a2", "prefix": "A2", "action": "create"},
        ],
    )
    mode, _ = ledger.claim_for_commit(token=token, person_id="local", session_generation=1, provider_user_id="u-100")
    assert mode == "execute"
    ledger.record_entry_progress(
        token=token,
        outcome={
            "wod_component_id": "comp-a1",
            "prefix": "A1",
            "action": "create",
            "status": "created",
            "result_id": "res-1",
        },
    )

    # While same process owns the hold, concurrent replay returns busy.
    with pytest.raises(WodupError) as busy_exc:
        ledger.claim_for_commit(token=token, person_id="local", session_generation=1, provider_user_id="u-100")
    assert busy_exc.value.code == "busy"

    # Simulate process restart by rewriting owner_instance to a different process id.
    raw = json.loads(ledger.path.read_text(encoding="utf-8"))
    for rec in raw["tokens"].values():
        assert rec["owner_instance"] == PROCESS_INSTANCE_ID
        rec["owner_instance"] = "dead-process-instance"
    ledger.path.write_text(json.dumps(raw), encoding="utf-8")

    replay_mode, receipt = ledger.claim_for_commit(
        token=token, person_id="local", session_generation=1, provider_user_id="u-100"
    )
    assert replay_mode == "replay"
    assert receipt["replayed"] is True
    assert receipt["committed_count"] == 1
    assert receipt["failed_count"] == 1
    assert receipt["outcomes"][0]["status"] == "created"
    assert receipt["outcomes"][0]["result_id"] == "res-1"
    assert receipt["outcomes"][1]["status"] == "outcome_unknown"
    assert receipt["outcomes"][1]["error"]["retryable"] is False


def test_disconnect_and_reconnect_fences_confirm_token(tmp_path: Path) -> None:
    flag = {"value": False}
    svc, session = _make_service(tmp_path, _base_handlers(), disconnected_flag=flag)
    prep = svc.prepare_wod_log(
        wod_id="wod-701",
        entries=[{"component": "A1", "sets": [{"reps": 6, "load": 80}]}],
    )
    token = prep["confirm_token"]

    # Disconnect (clears session file just like Accounts.disconnect()) -> commit fails with connection_disconnected.
    flag["value"] = True
    session.clear()
    with pytest.raises(WodupError) as exc1:
        svc.commit_wod_log(confirm_token=token)
    assert exc1.value.code == "connection_disconnected"

    # Reconnect after clear() resets generation back to 1, yet fresh session_id still fences old confirm_token.
    flag["value"] = False
    session.write(
        user_agent="test-ua",
        cookies=[{"name": "session_token", "value": "tok-new", "domain": "www.wodup.com", "path": "/"}],
        provider_user_id="user-101",
    )
    reloaded = session.load()
    assert reloaded is not None and reloaded.generation == 1
    with pytest.raises(WodupError) as exc2:
        svc.commit_wod_log(confirm_token=token)
    assert exc2.value.code == "confirm_token_expired"


def test_commit_wod_detail_fails_closed_and_does_not_wedge(tmp_path: Path) -> None:
    # 1. WodDetail raising upstream_error on commit must fail closed (never execute CreateStrengthResult).
    calls1 = {"n": 0, "mutated": False}

    def wod_err(_v: dict[str, Any]) -> dict[str, Any]:
        calls1["n"] += 1
        if calls1["n"] == 1:
            return _strength_wod()
        raise WodupError("upstream_error")

    h1 = _base_handlers(wod_err)
    h1["CreateStrengthResult"] = lambda _v: calls1.__setitem__("mutated", True) or {}
    svc1, _ = _make_service(tmp_path / "err", h1)
    prep1 = svc1.prepare_wod_log(wod_id="wod-701", entries=[{"component": "A1", "sets": [{"reps": 6, "load": 80}]}])
    r1 = svc1.commit_wod_log(confirm_token=prep1["confirm_token"])
    assert calls1["mutated"] is False
    assert r1["committed_count"] == 0
    assert r1["outcomes"][0]["error"]["code"] == "upstream_error"

    # 2. WodDetail returning null wod on commit must fail closed with not_found.
    calls2 = {"n": 0, "mutated": False}

    def wod_null(_v: dict[str, Any]) -> dict[str, Any]:
        calls2["n"] += 1
        return _strength_wod() if calls2["n"] == 1 else {"wod": None}

    h2 = _base_handlers(wod_null)
    h2["CreateStrengthResult"] = lambda _v: calls2.__setitem__("mutated", True) or {}
    svc2, _ = _make_service(tmp_path / "null", h2)
    prep2 = svc2.prepare_wod_log(wod_id="wod-701", entries=[{"component": "A1", "sets": [{"reps": 6, "load": 80}]}])
    r2 = svc2.commit_wod_log(confirm_token=prep2["confirm_token"])
    assert calls2["mutated"] is False
    assert r2["committed_count"] == 0
    assert r2["outcomes"][0]["error"]["code"] == "not_found"

    # 3. Unexpected BaseException during WodDetail must finalize as outcome_unknown instead of wedging busy.
    calls3 = {"n": 0}

    def wod_crash(_v: dict[str, Any]) -> dict[str, Any]:
        calls3["n"] += 1
        if calls3["n"] == 1:
            return _strength_wod()
        raise RuntimeError("boom")

    h3 = _base_handlers(wod_crash)
    svc3, _ = _make_service(tmp_path / "crash", h3)
    prep3 = svc3.prepare_wod_log(wod_id="wod-701", entries=[{"component": "A1", "sets": [{"reps": 6, "load": 80}]}])
    with pytest.raises(RuntimeError, match="boom"):
        svc3.commit_wod_log(confirm_token=prep3["confirm_token"])
    replay = svc3.commit_wod_log(confirm_token=prep3["confirm_token"])
    assert replay["replayed"] is True
    assert replay["outcomes"][0]["status"] == "outcome_unknown"


def test_toctou_duplicate_creation_blocked_on_commit(tmp_path: Path) -> None:
    wod_calls = {"n": 0}

    def wod_handler(_v: dict[str, Any]) -> dict[str, Any]:
        wod_calls["n"] += 1
        if wod_calls["n"] == 1:
            return _strength_wod(existing_results=[])
        # Second call (live re-check during commit) reveals a result was created externally.
        return _strength_wod(
            existing_results=[
                {"id": "res-race", "wodComponentId": "comp-a1", "score": "80 kg", "type": "StrengthResult"}
            ]
        )

    handlers = _base_handlers(wod_handler)
    svc, _ = _make_service(tmp_path, handlers)
    prep = svc.prepare_wod_log(
        wod_id="wod-701",
        entries=[{"component": "A1", "sets": [{"reps": 6, "load": 80}]}],
    )
    receipt = svc.commit_wod_log(confirm_token=prep["confirm_token"])
    assert receipt["committed_count"] == 0
    assert receipt["failed_count"] == 1
    assert receipt["outcomes"][0]["status"] == "failed"
    assert receipt["outcomes"][0]["error"]["code"] == "rejected"


def test_result_detail_ownership_and_target_mismatch_refused(tmp_path: Path) -> None:
    for idx, bad_detail in enumerate(
        (
            _existing_result_detail(user_id="u-other"),
            _existing_result_detail(res_type="MetconResult"),
            _existing_result_detail(wod_id="wod-other"),
            _existing_result_detail(comp_id="comp-other"),
        )
    ):
        sub = tmp_path / f"case-{idx}"
        handlers = _base_handlers(
            _strength_wod(
                existing_results=[
                    {"id": "res-901", "wodComponentId": "comp-a1", "score": "75 kg", "type": "StrengthResult"}
                ]
            )
        )
        handlers["ResultDetail"] = bad_detail
        svc, _ = _make_service(sub, handlers)
        prep = svc.prepare_wod_log(
            wod_id="wod-701",
            entries=[{"component": "A1", "sets": [{"reps": 6, "load": 82.5}], "existing_result_id": "res-901"}],
        )
        receipt = svc.commit_wod_log(confirm_token=prep["confirm_token"])
        assert receipt["committed_count"] == 0
        assert receipt["outcomes"][0]["status"] == "failed"
        assert receipt["outcomes"][0]["error"]["code"] == "rejected"


def test_null_mutation_payload_returns_outcome_unknown(tmp_path: Path) -> None:
    handlers = _base_handlers()
    handlers["CreateStrengthResult"] = lambda _v: {"createResult": None}
    svc, _ = _make_service(tmp_path, handlers)
    prep = svc.prepare_wod_log(
        wod_id="wod-701",
        entries=[{"component": "A1", "sets": [{"reps": 6, "load": 80}]}],
    )
    receipt = svc.commit_wod_log(confirm_token=prep["confirm_token"])
    assert receipt["committed_count"] == 0
    assert receipt["failed_count"] == 1
    assert receipt["outcomes"][0]["status"] == "outcome_unknown"
    assert receipt["outcomes"][0]["error"]["code"] == "outcome_unknown"
    assert receipt["outcomes"][0]["error"]["retryable"] is False


def test_cli_freeze_and_unfreeze_block_and_unblock_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WODUP_STATE_DIR", str(tmp_path))
    svc, _ = _make_service(tmp_path, _base_handlers())
    prep = svc.prepare_wod_log(
        wod_id="wod-701",
        entries=[{"component": "A1", "sets": [{"reps": 6, "load": 80}]}],
    )

    assert cli.main(["freeze"]) == 0
    with pytest.raises(WodupError) as frozen_exc:
        svc.commit_wod_log(confirm_token=prep["confirm_token"])
    assert frozen_exc.value.code == "write_disabled"

    assert cli.main(["unfreeze"]) == 0
    receipt = svc.commit_wod_log(confirm_token=prep["confirm_token"])
    assert receipt["committed_count"] == 1
    assert receipt["outcomes"][0]["status"] == "created"

    # Verify append-only write-audit.jsonl exists, has 0600 perms, and contains no confirm_token.
    audit_path = tmp_path / "people" / "local" / "write-audit.jsonl"
    assert audit_path.exists()
    if os.name != "nt":
        assert (audit_path.stat().st_mode & 0o777) == 0o600
    audit_text = audit_path.read_text(encoding="utf-8")
    assert prep["confirm_token"] not in audit_text
    records = [json.loads(line) for line in audit_text.splitlines() if line.strip()]
    assert any(r.get("event") == "commit" and r.get("committed_count") == 1 for r in records)


def test_current_user_can_log_false_blocked(tmp_path: Path) -> None:
    svc, _ = _make_service(tmp_path, _base_handlers(_strength_wod(can_log=False)))
    with pytest.raises(WodupError) as exc:
        svc.prepare_wod_log(
            wod_id="wod-701",
            entries=[{"component": "A1", "sets": [{"reps": 6, "load": 80}]}],
        )
    assert exc.value.code == "rejected"


def test_multi_entry_skipped_after_breaker(tmp_path: Path) -> None:
    handlers = _base_handlers(_strength_wod(two_components=True))
    handlers["CreateStrengthResult"] = WodupError("rate_limited")
    svc, _ = _make_service(tmp_path, handlers)
    prep = svc.prepare_wod_log(
        wod_id="wod-701",
        entries=[
            {"component": "A1", "sets": [{"reps": 6, "load": 80}]},
            {"component": "A2", "sets": [{"reps": 5, "load": 110}]},
        ],
    )
    receipt = svc.commit_wod_log(confirm_token=prep["confirm_token"])
    assert receipt["committed_count"] == 0
    assert receipt["failed_count"] == 2
    assert receipt["outcomes"][0]["status"] == "failed"
    assert receipt["outcomes"][0]["error"]["code"] == "rate_limited"
    assert receipt["outcomes"][1]["status"] == "skipped_after_breaker"


def test_build_update_patch_preserves_private_and_untouched_fields() -> None:
    existing = _existing_result_detail(visibility="PRIVATE", scaling="scaled")["result"]
    entry_spec = {
        "explicit_overrides": {},
        "result_input": {
            "details": {
                "rest": {"type": "as_needed"},
                "sets": [{"load": 82.5, "loadUnit": "kg", "movementId": 2, "reps": 6}],
            },
            "doneAt": "2026-12-02T00:00:00Z",
            "doneOn": "2026-12-02",
            "scaling": "rx",
            "status": "completed",
            "timeZone": "Asia/Hong_Kong",
            "type": "StrengthResult",
            "userId": "u-100",
            "visibility": "PROGRAM_COACHES",
        },
    }
    patch = build_update_patch(existing, entry_spec)
    assert patch["visibility"] == "PRIVATE"
    assert patch["scaling"] == "scaled"
    assert patch["doneOn"] == "2026-12-01"
    assert patch["doneAt"] == "2026-12-01T08:30:00Z"
    assert patch["notes"] == "existing note"
    assert patch["perceivedExertion"] == 7
    assert patch["details"]["rest"] == {"type": "fixed", "seconds": 120}
    assert patch["details"]["sets"] == [{"load": 82.5, "loadUnit": "kg", "movementId": 2, "reps": 6}]

    # Explicit overrides take effect when provided.
    entry_spec["explicit_overrides"] = {
        "visibility": "COACHES",
        "scaling": "rx",
        "doneOn": "2026-12-02",
        "notes": "updated",
    }
    patch2 = build_update_patch(existing, entry_spec)
    assert patch2["visibility"] == "COACHES"
    assert patch2["scaling"] == "rx"
    assert patch2["doneOn"] == "2026-12-02"
    assert patch2["notes"] == "updated"


def test_weigh_in_read_prepare_commit_update_and_cross_token_fencing(tmp_path: Path) -> None:
    svc, _ = _make_service(tmp_path, _base_handlers())
    listed = svc.get_weigh_ins(limit=10)
    assert listed["count"] == 1
    assert listed["weigh_ins"][0]["id"] == "wi-100"

    # Prepare & commit create.
    prep = svc.prepare_weigh_in(weight=83.1, body_fat_percent=14.9, taken_at="2026-12-02", notes="Withings")
    assert prep["confirm_token"].startswith("wwin_")
    assert prep["preview"]["action"] == "create"

    # Cross-token fencing: wodup_commit_wod_log must refuse a wwin_ token.
    with pytest.raises(WodupError) as cross_exc:
        svc.commit_wod_log(confirm_token=prep["confirm_token"])
    assert cross_exc.value.code == "confirm_token_expired"

    receipt = svc.commit_weigh_in(confirm_token=prep["confirm_token"])
    assert receipt["status"] == "created"
    assert receipt["weigh_in"]["id"] == "wi-new-1"
    assert receipt["weigh_in"]["weight"] == 83.1
    assert receipt["weigh_in"]["weight_unit"] == "kg"
    assert receipt["weigh_in"]["measurement_unit"] == "cm"

    # Replay is idempotent.
    replay = svc.commit_weigh_in(confirm_token=prep["confirm_token"])
    assert replay["replayed"] is True
    assert replay["weigh_in"]["id"] == "wi-new-1"

    # Update preserves untouched fields (bodyFatPercent, waist, notes, takenAt).
    prep_upd = svc.prepare_weigh_in(weight=82.0, existing_weigh_in_id="wi-100")
    assert prep_upd["preview"]["action"] == "update"
    upd_receipt = svc.commit_weigh_in(confirm_token=prep_upd["confirm_token"])
    assert upd_receipt["status"] == "updated"
    assert upd_receipt["weigh_in"]["weight"] == 82.0
    assert upd_receipt["weigh_in"]["body_fat_percent"] == 15.2
    assert upd_receipt["weigh_in"]["waist"] == 84.0
    assert upd_receipt["weigh_in"]["notes"] == "Morning scale"

    # Null mutation payload -> outcome_unknown.
    h_null = _base_handlers()
    h_null["CreateWeighIn"] = lambda _v: {"createWeighIn": None}
    svc_null, _ = _make_service(tmp_path / "null_wi", h_null)
    p_null = svc_null.prepare_weigh_in(weight=81.0)
    r_null = svc_null.commit_weigh_in(confirm_token=p_null["confirm_token"])
    assert r_null["status"] == "outcome_unknown"
    assert r_null["error"]["code"] == "outcome_unknown"


def test_weigh_in_update_clears_fields_with_explicit_null(tmp_path: Path) -> None:
    captured: list[dict[str, Any]] = []
    handlers = _base_handlers()
    orig_update = handlers["UpdateWeighIn"]

    def _cap_update(v: dict[str, Any]) -> dict[str, Any]:
        captured.append(v["input"]["patch"])
        return orig_update(v)

    handlers["UpdateWeighIn"] = _cap_update
    svc, _ = _make_service(tmp_path, handlers)

    # Clear-only update: no new measurement, only removal of a wrong-method body fat value.
    prep = svc.prepare_weigh_in(existing_weigh_in_id="wi-100", clear_fields=["body_fat_percent"])
    assert prep["preview"]["weigh_in"]["bodyFatPercent"] is None
    assert prep["preview"]["weigh_in"]["weight"] == 82.5
    assert "cleared=body_fat_percent" in prep["summary"]
    receipt = svc.commit_weigh_in(confirm_token=prep["confirm_token"])
    assert receipt["status"] == "updated"
    # WodUp must receive an explicit null; an omitted key would keep the old value.
    assert "bodyFatPercent" in captured[0]
    assert captured[0]["bodyFatPercent"] is None
    assert receipt["weigh_in"]["body_fat_percent"] is None
    assert receipt["weigh_in"]["weight"] == 82.5
    assert receipt["weigh_in"]["waist"] == 84.0
    assert receipt["weigh_in"]["notes"] == "Morning scale"

    # A notes-only change to an existing weigh-in is a legitimate update.
    prep_notes = svc.prepare_weigh_in(existing_weigh_in_id="wi-100", notes="DXA")
    assert "DXA" in prep_notes["summary"]
    assert prep_notes["preview"]["weigh_in"]["notes"] == "DXA"
    assert prep_notes["preview"]["weigh_in"]["bodyFatPercent"] == 15.2

    prep_date = svc.prepare_weigh_in(existing_weigh_in_id="wi-100", taken_at="2026-12-01")
    assert "taken_at=2026-12-01" in prep_date["summary"]


@pytest.mark.parametrize("notes", ["", "   "])
def test_weigh_in_update_rejects_blank_notes(tmp_path: Path, notes: str) -> None:
    svc, _ = _make_service(tmp_path, _base_handlers())
    with pytest.raises(WodupError) as exc:
        svc.prepare_weigh_in(existing_weigh_in_id="wi-100", notes=notes)
    assert exc.value.code == "invalid_argument"


def test_weigh_in_clear_rechecks_that_a_measurement_remains(tmp_path: Path) -> None:
    handlers = _base_handlers()

    def unexpected_update(_variables: dict[str, Any]) -> dict[str, Any]:
        pytest.fail("UpdateWeighIn would clear the only remaining measurement")

    handlers["UpdateWeighIn"] = unexpected_update
    svc, _ = _make_service(tmp_path, handlers)
    prep = svc.prepare_weigh_in(existing_weigh_in_id="wi-100", clear_fields=["body_fat_percent"])
    live = handlers["WeighIns"]["currentUser"]["weighIns"][0]
    live.update(weight=None, waist=None)
    receipt = svc.commit_weigh_in(confirm_token=prep["confirm_token"])
    assert receipt["status"] == "failed"
    assert receipt["error"]["code"] == "invalid_argument"


@pytest.mark.parametrize(
    ("kwargs", "fragment"),
    [
        ({"clear_fields": ["body_fat_percent"]}, "existing_weigh_in_id"),
        (
            {"existing_weigh_in_id": "wi-100", "body_fat_percent": 14.0, "clear_fields": ["body_fat_percent"]},
            "both set and cleared",
        ),
        ({"existing_weigh_in_id": "wi-100", "clear_fields": ["weight", "body_fat_percent", "waist"]}, "measurement"),
        ({"existing_weigh_in_id": "wi-100", "clear_fields": ["shoe_size"]}, "clear_fields"),
        ({"existing_weigh_in_id": "wi-100"}, "change"),
        ({}, "measurement"),
    ],
)
def test_weigh_in_clear_fields_rejects_invalid_requests(tmp_path: Path, kwargs: dict[str, Any], fragment: str) -> None:
    svc, _ = _make_service(tmp_path, _base_handlers())
    with pytest.raises(WodupError) as exc:
        svc.prepare_weigh_in(**kwargs)
    assert exc.value.code == "invalid_argument"
    assert fragment in str(exc.value.payload())


def test_create_and_update_serialize_details_as_json_string_and_support_timed_holds(tmp_path: Path) -> None:
    captured: list[tuple[str, dict[str, Any]]] = []
    handlers = _base_handlers()
    orig_create = handlers["CreateStrengthResult"]
    orig_update = handlers["UpdateStrengthResult"]

    def _cap_create(v: dict[str, Any]) -> dict[str, Any]:
        captured.append(("create", v))
        # WodUp Absinthe Json! scalar requires a JSON-encoded string, never a raw dict.
        assert isinstance(v["input"]["result"]["details"], str)
        return orig_create(v)

    def _cap_update(v: dict[str, Any]) -> dict[str, Any]:
        captured.append(("update", v))
        assert isinstance(v["input"]["patch"]["details"], str)
        return orig_update(v)

    handlers["CreateStrengthResult"] = _cap_create
    handlers["UpdateStrengthResult"] = _cap_update
    svc, _ = _make_service(tmp_path, handlers)

    # Timed-hold sets (e.g. planks: duration + optional load)
    prep = svc.prepare_wod_log(
        wod_id="wod-701",
        entries=[
            {
                "component": "A1",
                "sets": [
                    {"duration": 45, "duration_unit": "seconds", "load": 0},
                    {"duration": 45, "load": 5},
                ],
            }
        ],
    )
    assert "45s, 45s@5kg" in prep["summary"]
    receipt = svc.commit_wod_log(confirm_token=prep["confirm_token"])
    assert receipt["committed_count"] == 1
    assert captured[0][0] == "create"
    decoded = json.loads(captured[0][1]["input"]["result"]["details"])
    assert decoded["sets"] == [
        {"duration": 45, "durationUnit": "seconds", "load": 0, "loadUnit": "kg", "movementId": 2},
        {"duration": 45, "durationUnit": "seconds", "load": 5, "loadUnit": "kg", "movementId": 2},
    ]

    # Passing both reps and duration (or neither) is rejected cleanly.
    with pytest.raises(WodupError) as both_exc:
        svc.prepare_wod_log(
            wod_id="wod-701",
            entries=[{"component": "A1", "sets": [{"reps": 6, "duration": 30, "load": 10}]}],
        )
    assert both_exc.value.code == "invalid_argument"
    with pytest.raises(WodupError) as neither_exc:
        svc.prepare_wod_log(wod_id="wod-701", entries=[{"component": "A1", "sets": [{"load": 10}]}])
    assert neither_exc.value.code == "invalid_argument"


def test_weigh_in_crash_recovery_post_claim_freeze_and_eviction_pinning(tmp_path: Path) -> None:
    # 1. Crashed in_progress weigh-in hold recovers as outcome_unknown receipt and is pinned against eviction.
    ledger = WriteLedger(tmp_path / "people" / "local", daily_cap=200)
    wi_tok, _ = ledger.store_prepared(
        person_id="local",
        session_id="sid-1",
        session_generation=1,
        provider_user_id="user-101",
        wod_id="weigh_in:new",
        payload_hash="hw1",
        preview={},
        prepared_entries=[{"action": "create"}],
        kind="weigh_in",
        token_prefix="wwin_",
        now=100.0,
    )
    mode, _ = ledger.claim_for_commit(
        token=wi_tok,
        person_id="local",
        session_id="sid-1",
        session_generation=1,
        provider_user_id="user-101",
        expected_kind="weigh_in",
        now=101.0,
    )
    assert mode == "execute"
    raw = json.loads(ledger.path.read_text(encoding="utf-8"))
    for rec in raw["tokens"].values():
        rec["owner_instance"] = "dead-instance"
    ledger.path.write_text(json.dumps(raw), encoding="utf-8")

    replay_mode, rec_receipt = ledger.claim_for_commit(
        token=wi_tok,
        person_id="local",
        session_id="sid-1",
        session_generation=1,
        provider_user_id="user-101",
        expected_kind="weigh_in",
        now=102.0,
    )
    assert replay_mode == "replay"
    assert rec_receipt["status"] == "outcome_unknown"
    assert rec_receipt["error"]["retryable"] is False

    # Flood ledger past MAX_LEDGER_RECORDS -> weigh_in outcome_unknown receipt must NOT be evicted.
    for i in range(110):
        ledger.store_prepared(
            person_id="local",
            session_id="sid-1",
            session_generation=1,
            provider_user_id="user-101",
            wod_id=f"wod-{i}",
            payload_hash=f"h-{i}",
            preview={},
            prepared_entries=[{"wod_component_id": "c1", "action": "create"}],
            now=200.0 + i,
        )
    still_mode, still_rec = ledger.claim_for_commit(
        token=wi_tok,
        person_id="local",
        session_id="sid-1",
        session_generation=1,
        provider_user_id="user-101",
        expected_kind="weigh_in",
        now=500.0,
    )
    assert still_mode == "replay"
    assert still_rec["status"] == "outcome_unknown"

    # 2. Post-claim disconnect in commit_weigh_in records failed (NOT outcome_unknown) since no mutation ran.
    flag = {"value": False}
    svc, _ = _make_service(tmp_path / "post_claim", _base_handlers(), disconnected_flag=flag)
    prep = svc.prepare_weigh_in(weight=82.0)

    orig_claim = svc._write_ledger.claim_for_commit

    def _claim_then_disconnect(**kwargs: Any) -> tuple[str, dict[str, Any]]:
        res = orig_claim(**kwargs)
        flag["value"] = True
        return res

    svc._write_ledger.claim_for_commit = _claim_then_disconnect  # type: ignore[method-assign]
    r = svc.commit_weigh_in(confirm_token=prep["confirm_token"])
    assert r["status"] == "failed"
    assert r["error"]["code"] == "connection_disconnected"


def test_wod_log_preview_commit_and_recovery_use_gym_scoped_url(tmp_path: Path) -> None:
    expected_url = "https://www.wodup.com/gyms/harbour-strength/wods/wod-701"
    svc, _ = _make_service(tmp_path / "ok", _base_handlers())
    prep = svc.prepare_wod_log(
        wod_id="wod-701",
        entries=[{"component": "A1", "sets": [{"reps": 6, "load": 80}]}],
    )
    assert prep["preview"]["url"] == expected_url
    receipt = svc.commit_wod_log(confirm_token=prep["confirm_token"])
    assert receipt["url"] == expected_url

    # Crashed in_progress commit recovery also preserves the gym-scoped WOD URL.
    ledger = WriteLedger(tmp_path / "recover")
    tok, _ = ledger.store_prepared(
        person_id="local",
        session_id="sid-1",
        session_generation=1,
        provider_user_id="user-101",
        wod_id="wod-701",
        gym_slug="harbour-strength",
        payload_hash="h-1",
        preview={"url": expected_url},
        prepared_entries=[{"wod_component_id": "comp-a1", "prefix": "A1", "action": "create"}],
        now=100.0,
    )
    mode, _ = ledger.claim_for_commit(
        token=tok,
        person_id="local",
        session_id="sid-1",
        session_generation=1,
        provider_user_id="user-101",
        now=101.0,
    )
    assert mode == "execute"
    raw = json.loads(ledger.path.read_text(encoding="utf-8"))
    for rec in raw["tokens"].values():
        rec["owner_instance"] = "dead-instance"
    ledger.path.write_text(json.dumps(raw), encoding="utf-8")

    replay_mode, recovered = ledger.claim_for_commit(
        token=tok,
        person_id="local",
        session_id="sid-1",
        session_generation=1,
        provider_user_id="user-101",
        now=102.0,
    )
    assert replay_mode == "replay"
    assert recovered["url"] == expected_url
