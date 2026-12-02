"""Synthetic WodUp GraphQL fixtures for offline CI tests (zero real athlete data)."""

from __future__ import annotations

from typing import Any

SAMPLE_COOKIE = [
    {
        "name": "session_token",
        "value": "SFMyNTY.synthetic-token-for-tests",
        "domain": ".wodup.com",
        "path": "/",
        "secure": True,
        "expires": None,
    }
]

CURRENT_USER_DATA: dict[str, Any] = {
    "currentUser": {
        "id": "user-101",
        "name": "Alex Rivera",
        "email": "alex@example.com",
        "username": "alexr",
        "timeZone": "Asia/Hong_Kong",
        "timeZoneAbbreviation": "HKT",
        "unitDefaults": {"load": "kg", "distance": "meters", "height": "cm"},
        "prCount": 14,
        "resultsCount": 128,
        "subscribedGyms": [
            {
                "id": "gym-1",
                "name": "Harbour Strength",
                "slug": "harbour-strength",
                "timeZone": "Asia/Hong_Kong",
            }
        ],
    }
}

TIMELINE_DATA: dict[str, Any] = {
    "currentUser": {
        "id": "user-101",
        "timeZone": "Asia/Hong_Kong",
        "activityTimeline": [
            {
                "id": "day-2026-12-01",
                "date": "2026-12-01",
                "completedWodsOccursOnDate": [
                    {
                        "id": "wod-501",
                        "name": "Tuesday Strength & Metcon",
                        "occursOn": "2026-12-01",
                        "coachNotes": "Focus on depth\x1b[31m!\x1b[0m\x07",
                        "classType": {"id": "ct-1", "name": "CrossFit"},
                        "gym": {
                            "id": "gym-1",
                            "name": "Harbour Strength",
                            "slug": "harbour-strength",
                            "timeZone": "Asia/Hong_Kong",
                        },
                        "results": [
                            {
                                "id": "res-901",
                                "type": "StrengthResult",
                                "wodComponentId": "comp-1",
                                "pr": True,
                                "prAmount": 5.0,
                                "notes": "Felt solid on last set",
                                "description": "5x5 @ 110 kg",
                                "doneOn": "2026-12-01",
                                "doneAt": "2026-12-01T07:30:00Z",
                                "scaling": "rx",
                                "score": 110.0,
                                "tieBreak": None,
                                "perceivedExertion": 8,
                                "status": "completed",
                                "prefix": "A",
                                "details": {"sets": [{"reps": 5, "load": 110}]},
                                "workout": {
                                    "id": "wk-1",
                                    "name": "Back Squat 5x5",
                                    "type": "StrengthWorkout",
                                    "description": "5 sets of 5 Back Squats",
                                },
                            }
                        ],
                        "wodComponents": [
                            {
                                "id": "comp-1",
                                "prefix": "A",
                                "rowOrder": 1,
                                "name": "Back Squat",
                                "preInstructions": "Warm up to 80%",
                                "postInstructions": None,
                                "notes": "Rest 2 min",
                                "workout": {
                                    "id": "wk-1",
                                    "type": "StrengthWorkout",
                                    "name": "Back Squat 5x5",
                                    "description": "5 sets of 5 Back Squats",
                                    "movements": [
                                        {
                                            "id": "mov-1",
                                            "name": "Back Squat",
                                            "slug": "back-squat",
                                            "category": "weightlifting",
                                        }
                                    ],
                                },
                            }
                        ],
                    }
                ],
                "completedWodsOccursOnDifferentDate": [],
            }
        ],
    }
}

SCHEDULE_DATA: dict[str, Any] = {
    "currentUser": {
        "id": "user-101",
        "timeZone": "Asia/Hong_Kong",
        "subscribedGyms": [
            {
                "id": "gym-1",
                "name": "Harbour Strength",
                "slug": "harbour-strength",
                "timeZone": "Asia/Hong_Kong",
                "publishedWods": [
                    {
                        "id": "wod-502",
                        "name": "Wednesday Conditioning",
                        "occursOn": "2026-12-02",
                        "publishAt": "2026-12-01T12:00:00Z",
                        "coachNotes": "Pace the first 2 rounds",
                        "classType": {"id": "ct-1", "name": "CrossFit"},
                        "wodComponents": [
                            {
                                "id": "comp-2",
                                "prefix": "A",
                                "rowOrder": 1,
                                "name": "Fran",
                                "preInstructions": None,
                                "postInstructions": None,
                                "notes": None,
                                "workout": {
                                    "id": "wk-2",
                                    "type": "ForTimeWorkout",
                                    "name": "Fran",
                                    "description": "21-15-9 Thrusters & Pull-Ups",
                                    "movements": [
                                        {
                                            "id": "mov-2",
                                            "name": "Thruster",
                                            "slug": "thruster",
                                            "category": "weightlifting",
                                        }
                                    ],
                                },
                            }
                        ],
                    }
                ],
                "publishedPersonalWods": [],
            }
        ],
    }
}

WOD_DETAIL_DATA: dict[str, Any] = {
    "wod": {
        "id": "wod-501",
        "name": "Tuesday Strength & Metcon",
        "occursOn": "2026-12-01",
        "publishAt": "2026-11-30T12:00:00Z",
        "coachNotes": "Focus on depth",
        "currentUserCanLog": True,
        "classType": {"id": "ct-1", "name": "CrossFit"},
        "gym": {"id": "gym-1", "name": "Harbour Strength", "slug": "harbour-strength", "timeZone": "Asia/Hong_Kong"},
        "wodComponents": TIMELINE_DATA["currentUser"]["activityTimeline"][0]["completedWodsOccursOnDate"][0][
            "wodComponents"
        ],
        "results": TIMELINE_DATA["currentUser"]["activityTimeline"][0]["completedWodsOccursOnDate"][0]["results"],
    }
}

PRS_DATA: dict[str, Any] = {
    "currentUser": {
        "id": "user-101",
        "prCount": 14,
        "resultsCount": 128,
        "resultStats": {"prCount": 4, "resultDateCount": 42},
        "heaviestLoadStats": [
            {
                "id": "out-1",
                "load": 135.0,
                "loadUnit": "kg",
                "standardizedLoad": 135.0,
                "reps": 1,
                "doneAt": "2026-11-15T08:00:00Z",
                "resultId": "res-800",
                "movement": {"id": "mov-1", "name": "Back Squat", "slug": "back-squat", "category": "weightlifting"},
            },
            {
                "id": "out-2",
                "load": 165.0,
                "loadUnit": "kg",
                "standardizedLoad": 165.0,
                "reps": 1,
                "doneAt": "2026-11-20T08:00:00Z",
                "resultId": "res-805",
                "movement": {"id": "mov-3", "name": "Deadlift", "slug": "deadlift", "category": "weightlifting"},
            },
        ],
        "movementStats": [
            {
                "movementId": "mov-1",
                "resultCount": 24,
                "repsTotal": 420,
                "distanceTotal": None,
                "movement": {"id": "mov-1", "name": "Back Squat", "slug": "back-squat", "category": "weightlifting"},
            }
        ],
    }
}

SEARCH_MOVEMENTS_DATA: dict[str, Any] = {
    "searchMovements": [
        {
            "id": "mov-1",
            "name": "Back Squat",
            "slug": "back-squat",
            "category": "weightlifting",
            "hasLoad": True,
            "hasReps": True,
            "hasDistance": False,
            "hasDuration": False,
            "hasCalories": False,
            "isComplex": False,
        },
        {
            "id": "mov-9",
            "name": "Pause Back Squat",
            "slug": "pause-back-squat",
            "category": "weightlifting",
            "hasLoad": True,
            "hasReps": True,
            "hasDistance": False,
            "hasDuration": False,
            "hasCalories": False,
            "isComplex": False,
        },
    ]
}

MOVEMENT_HISTORY_DATA: dict[str, Any] = {
    "currentUser": {
        "id": "user-101",
        "strengthPrsForMovement": [
            {
                "id": "pr-1",
                "reps": 1,
                "load": 135.0,
                "loadUnit": "kg",
                "standardizedLoad": 135.0,
                "doneAt": "2026-11-15T08:00:00Z",
                "resultId": "res-800",
                "movement": {"id": "mov-1", "name": "Back Squat", "slug": "back-squat"},
            }
        ],
        "resultsForMovement": [
            {
                "id": "res-901",
                "type": "StrengthResult",
                "doneOn": "2026-12-01",
                "doneAt": "2026-12-01T07:30:00Z",
                "pr": True,
                "prAmount": 5.0,
                "scaling": "rx",
                "score": 110.0,
                "description": "5x5 @ 110 kg",
                "notes": "Felt solid",
                "perceivedExertion": 8,
                "details": {},
                "wodId": "wod-501",
                "wod": {"id": "wod-501", "gym": {"id": "gym-1", "slug": "harbour-strength"}},
                "workout": {"id": "wk-1", "name": "Back Squat 5x5", "type": "StrengthWorkout", "description": "5x5"},
                "outputs": [
                    {"id": "o-1", "reps": 5, "load": 110.0, "loadUnit": "kg", "doneAt": "2026-12-01T07:30:00Z"}
                ],
            }
        ],
    }
}


class FakeBackend:
    """In-memory ``WodupBackend`` serving synthetic GraphQL fixtures."""

    def __init__(self, responses: dict[str, Any] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any] | None]] = []
        self.mutations: list[tuple[str, dict[str, Any]]] = []
        self._responses: dict[str, Any] = {
            "CurrentUserProfile": CURRENT_USER_DATA,
            "TimelineRange": TIMELINE_DATA,
            "GymSchedule": SCHEDULE_DATA,
            "WodDetail": WOD_DETAIL_DATA,
            "AthletePrsAndStats": PRS_DATA,
            "SearchMovements": SEARCH_MOVEMENTS_DATA,
            "MovementHistory": MOVEMENT_HISTORY_DATA,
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
            "ProgressPhotos": {
                "currentUser": {
                    "id": "user-101",
                    "progressPhotos": [
                        {
                            "id": "pp-100",
                            "takenOn": "2026-09-04",
                            "angle": "front",
                            "visibility": "COACHES",
                            "createdByUser": {"id": "coach-1", "name": "Coach Taylor"},
                            "gym": {"id": "gym-1", "name": "Harbour Strength"},
                            "image": {
                                "id": "img-100",
                                "url": "https://cdn.example.com/photos/pp-100.jpg",
                                "thumbnail": "https://cdn.example.com/photos/pp-100-thumb.jpg",
                                "width": 1200,
                                "height": 1600,
                                "status": "complete",
                            },
                        }
                    ],
                }
            },
            "ResultDetail": {
                "result": {
                    "id": "res-901",
                    "type": "StrengthResult",
                    "status": "completed",
                    "scaling": "rx",
                    "visibility": "PROGRAM_COACHES",
                    "isAlternating": None,
                    "prefix": "A",
                    "perceivedExertion": 8,
                    "feeling": None,
                    "doneOn": "2026-12-01",
                    "doneAt": "2026-12-01T07:30:00Z",
                    "timeZone": "Asia/Hong_Kong",
                    "wodId": "wod-501",
                    "wodComponentId": "comp-1",
                    "workoutId": "wk-1",
                    "gymId": "gym-1",
                    "userId": "user-101",
                    "notes": "Original coach-visible note",
                    "details": {"rest": {"type": "as_needed"}, "sets": []},
                }
            },
        }
        if responses:
            self._responses.update(responses)

    def execute(self, operation_name: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append((operation_name, variables))
        if operation_name == "PrepareWodLogContext" and operation_name not in self._responses:
            wod_resp = self._responses["WodDetail"]
            prof_resp = self._responses["CurrentUserProfile"]
            prs_resp = self._responses["AthletePrsAndStats"]
            user = {
                **(prof_resp.get("currentUser") or {}),
                "heaviestLoadStats": (prs_resp.get("currentUser") or {}).get("heaviestLoadStats") or [],
            }
            return {"wod": wod_resp.get("wod"), "currentUser": user}
        return self._responses[operation_name]

    def execute_mutation(self, operation_name: str, variables: dict[str, Any]) -> dict[str, Any]:
        self.mutations.append((operation_name, variables))
        if operation_name in self._responses:
            val = self._responses[operation_name]
            return val(variables) if callable(val) else val
        if operation_name == "CreateStrengthResult":
            return {
                "createResult": {
                    "result": {
                        "id": f"res-new-{len(self.mutations)}",
                        "type": "StrengthResult",
                        "pr": False,
                        "description": "4x80 kg",
                    }
                }
            }
        if operation_name == "UpdateStrengthResult":
            rid = str(((variables.get("input") or {}).get("resultId")) or "res-901")
            return {
                "updateResult": {
                    "result": {
                        "id": rid,
                        "type": "StrengthResult",
                        "pr": True,
                        "description": "4x85 kg",
                    }
                }
            }
        if operation_name == "CreateWeighIn":
            wi = dict(((variables.get("input") or {}).get("weighIn")) or {})
            created = {"id": f"wi-new-{len(self.mutations)}", **wi}
            existing = list((self._responses["WeighIns"]["currentUser"].get("weighIns")) or [])
            return {"createWeighIn": {"currentUser": {"id": "user-101", "weighIns": [created, *existing]}}}
        if operation_name == "UpdateWeighIn":
            inp = variables.get("input") or {}
            wid = str(inp.get("weighInId") or "wi-100")
            patch = dict(inp.get("patch") or {})
            updated = {"id": wid, **patch}
            return {"updateWeighIn": {"currentUser": {"id": "user-101", "weighIns": [updated]}}}
        raise KeyError(operation_name)
