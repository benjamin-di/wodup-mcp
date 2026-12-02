"""Named GraphQL operations for WodUp and response normalizers.

Every field and argument in ``OPERATIONS`` was verified against WodUp's live GraphQL schema
(``https://www.wodup.com/api/graphql``). All provider-controlled text fields pass through ``clean_text``
to strip ANSI escape sequences and control characters before reaching the model.
"""

from __future__ import annotations

import re
from typing import Any

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

CURRENT_USER_QUERY = """\
query CurrentUserProfile {
  currentUser {
    id
    name
    email
    username
    timeZone
    timeZoneAbbreviation
    unitDefaults
    prCount
    resultsCount
    subscribedGyms {
      id
      name
      slug
      timeZone
    }
  }
}
"""

TIMELINE_QUERY = """\
query TimelineRange($startDate: Date!, $endDate: Date!) {
  currentUser {
    id
    timeZone
    activityTimeline(startDate: $startDate, endDate: $endDate) {
      id
      date
      completedWodsOccursOnDate {
        id
        name
        occursOn
        coachNotes
        classType {
          id
          name
        }
        gym {
          id
          name
          slug
          timeZone
        }
        results(isExtraWork: false, currentUser: true) {
          id
          type
          wodComponentId
          pr
          prAmount
          notes
          description
          doneOn
          doneAt
          scaling
          score
          tieBreak
          perceivedExertion
          status
          prefix
          details
          workout {
            id
            name
            type
            description
          }
        }
        wodComponents {
          id
          prefix
          rowOrder
          name
          preInstructions
          postInstructions
          notes
          workout {
            id
            type
            name
            description
            movements {
              id
              name
              slug
              category
              videosArray {
                provider
                service
                videoId
              }
              currentUserMovementOverlays {
                videosArray {
                  provider
                  service
                  videoId
                }
              }
            }
          }
        }
      }
      completedWodsOccursOnDifferentDate {
        id
        name
        occursOn
      }
    }
  }
}
"""

SCHEDULE_QUERY = """\
query GymSchedule($startDate: Date!, $endDate: Date!) {
  currentUser {
    id
    timeZone
    subscribedGyms {
      id
      name
      slug
      timeZone
      publishedWods(startDate: $startDate, endDate: $endDate, limit: 60) {
        id
        name
        occursOn
        publishAt
        coachNotes
        classType {
          id
          name
        }
        wodComponents {
          id
          prefix
          rowOrder
          name
          preInstructions
          postInstructions
          notes
          workout {
            id
            type
            name
            description
            movements {
              id
              name
              slug
              category
              videosArray {
                provider
                service
                videoId
              }
              currentUserMovementOverlays {
                videosArray {
                  provider
                  service
                  videoId
                }
              }
            }
          }
        }
      }
      publishedPersonalWods(currentUser: true, startDate: $startDate, endDate: $endDate, limit: 60) {
        id
        name
        occursOn
        publishAt
        coachNotes
        classType {
          id
          name
        }
        wodComponents {
          id
          prefix
          rowOrder
          name
          preInstructions
          postInstructions
          notes
          workout {
            id
            type
            name
            description
            movements {
              id
              name
              slug
              category
              videosArray {
                provider
                service
                videoId
              }
              currentUserMovementOverlays {
                videosArray {
                  provider
                  service
                  videoId
                }
              }
            }
          }
        }
      }
    }
  }
}
"""

WOD_DETAIL_QUERY = """\
query WodDetail($id: ID!) {
  wod(id: $id) {
    id
    name
    occursOn
    publishAt
    coachNotes
    currentUserCanLog
    classType {
      id
      name
    }
    gym {
      id
      name
      slug
      timeZone
    }
    wodComponents {
      id
      prefix
      rowOrder
      name
      section
      level
      preInstructions
      postInstructions
      notes
      workout {
        id
        type
        name
        description
        officialInstructions
        details
        movements {
          id
          name
          slug
          category
          videosArray {
            provider
            service
            videoId
          }
          currentUserMovementOverlays {
            videosArray {
              provider
              service
              videoId
            }
          }
        }
      }
    }
    results(currentUser: true) {
      id
      type
      wodComponentId
      pr
      prAmount
      notes
      description
      doneOn
      doneAt
      scaling
      score
      tieBreak
      perceivedExertion
      status
      prefix
      details
    }
  }
}
"""

PRS_AND_STATS_QUERY = """\
query AthletePrsAndStats($duration: Int) {
  currentUser {
    id
    prCount
    resultsCount
    resultStats(duration: $duration) {
      prCount
      resultDateCount
    }
    heaviestLoadStats {
      id
      load
      loadUnit
      standardizedLoad
      reps
      doneAt
      resultId
      movement {
        id
        name
        slug
        category
      }
    }
    movementStats {
      movementId
      resultCount
      repsTotal
      distanceTotal
      movement {
        id
        name
        slug
        category
      }
    }
  }
}
"""

SEARCH_MOVEMENTS_QUERY = """\
query SearchMovements($terms: [String!]!, $limit: Int!) {
  searchMovements(nameContainsAll: $terms, limit: $limit) {
    id
    name
    slug
    category
    hasLoad
    hasReps
    hasDistance
    hasDuration
    hasCalories
    isComplex
    videosArray {
      provider
      service
      videoId
    }
    currentUserMovementOverlays {
      videosArray {
        provider
        service
        videoId
      }
    }
  }
}
"""

MOVEMENT_HISTORY_QUERY = """\
query MovementHistory($movementId: ID!) {
  currentUser {
    id
    strengthPrsForMovement(movementId: $movementId) {
      id
      reps
      load
      loadUnit
      standardizedLoad
      doneAt
      resultId
      movement {
        id
        name
        slug
        videosArray {
          provider
          service
          videoId
        }
        currentUserMovementOverlays {
          videosArray {
            provider
            service
            videoId
          }
        }
      }
    }
    resultsForMovement(movementId: $movementId) {
      id
      type
      doneOn
      doneAt
      pr
      prAmount
      scaling
      score
      description
      notes
      perceivedExertion
      details
      wodId
      wod {
        id
        gym {
          id
          slug
        }
      }
      workout {
        id
        name
        type
        description
      }
      outputs {
        id
        reps
        load
        loadUnit
        distance
        distanceUnit
        duration
        durationUnit
        doneAt
      }
    }
  }
}
"""

RESULT_DETAIL_QUERY = """\
query ResultDetail($id: ID!) {
  result(id: $id) {
    id
    type
    status
    scaling
    visibility
    isAlternating
    prefix
    perceivedExertion
    feeling
    doneOn
    doneAt
    timeZone
    wodId
    wodComponentId
    workoutId
    gymId
    userId
    notes
    details
  }
}
"""

CREATE_STRENGTH_RESULT_MUTATION = """\
mutation CreateStrengthResult($input: CreateResultInput!) {
  createResult(input: $input) {
    result {
      id
      type
      wodId
      wodComponentId
      workoutId
      doneOn
      doneAt
      scaling
      status
      prefix
      perceivedExertion
      visibility
      notes
      description
      pr
      score
      details
    }
  }
}
"""

UPDATE_STRENGTH_RESULT_MUTATION = """\
mutation UpdateStrengthResult($input: UpdateResultInput!) {
  updateResult(input: $input) {
    result {
      id
      type
      wodId
      wodComponentId
      workoutId
      doneOn
      doneAt
      scaling
      status
      prefix
      perceivedExertion
      visibility
      notes
      description
      pr
      score
      details
    }
  }
}
"""

PREPARE_WOD_LOG_CONTEXT_QUERY = """\
query PrepareWodLogContext($id: ID!) {
  wod(id: $id) {
    id
    name
    occursOn
    publishAt
    coachNotes
    currentUserCanLog
    gym {
      id
      name
      slug
      timeZone
    }
    wodComponents {
      id
      prefix
      rowOrder
      name
      workout {
        id
        type
        name
        description
        details
        movements {
          id
          name
          slug
          category
          videosArray {
            provider
            service
            videoId
          }
          currentUserMovementOverlays {
            videosArray {
              provider
              service
              videoId
            }
          }
        }
      }
    }
    results(currentUser: true) {
      id
      type
      wodComponentId
      pr
      notes
      description
      doneOn
      doneAt
      scaling
      score
    }
  }
  currentUser {
    id
    timeZone
    unitDefaults
    heaviestLoadStats {
      load
      loadUnit
      reps
      doneAt
      movement {
        id
        name
      }
    }
  }
}
"""

WEIGH_INS_QUERY = """\
query WeighIns {
  currentUser {
    id
    timeZone
    unitDefaults
    weighIns {
      id
      takenAt
      weight
      weightUnit
      bodyFatPercent
      waist
      chest
      arm
      thigh
      hip
      measurementUnit
      timeZone
      notes
    }
  }
}
"""

CREATE_WEIGH_IN_MUTATION = """\
mutation CreateWeighIn($input: CreateWeighInInput!) {
  createWeighIn(input: $input) {
    currentUser {
      id
      weighIns {
        id
        takenAt
        weight
        weightUnit
        bodyFatPercent
        waist
        chest
        arm
        thigh
        hip
        measurementUnit
        timeZone
        notes
      }
    }
  }
}
"""

UPDATE_WEIGH_IN_MUTATION = """\
mutation UpdateWeighIn($input: UpdateWeighInInput!) {
  updateWeighIn(input: $input) {
    currentUser {
      id
      weighIns {
        id
        takenAt
        weight
        weightUnit
        bodyFatPercent
        waist
        chest
        arm
        thigh
        hip
        measurementUnit
        timeZone
        notes
      }
    }
  }
}
"""

PROGRESS_PHOTOS_QUERY = """\
query ProgressPhotos {
  currentUser {
    id
    progressPhotos {
      id
      takenOn
      angle
      visibility
      createdByUser {
        id
        name
      }
      gym {
        id
        name
      }
      image {
        id
        url
        thumbnail
        width
        height
        status
      }
    }
  }
}
"""

OPERATIONS: dict[str, str] = {
    "CurrentUserProfile": CURRENT_USER_QUERY,
    "TimelineRange": TIMELINE_QUERY,
    "GymSchedule": SCHEDULE_QUERY,
    "WodDetail": WOD_DETAIL_QUERY,
    "PrepareWodLogContext": PREPARE_WOD_LOG_CONTEXT_QUERY,
    "AthletePrsAndStats": PRS_AND_STATS_QUERY,
    "SearchMovements": SEARCH_MOVEMENTS_QUERY,
    "MovementHistory": MOVEMENT_HISTORY_QUERY,
    "ResultDetail": RESULT_DETAIL_QUERY,
    "WeighIns": WEIGH_INS_QUERY,
    "ProgressPhotos": PROGRESS_PHOTOS_QUERY,
}

WRITE_OPERATIONS: dict[str, str] = {
    "CreateStrengthResult": CREATE_STRENGTH_RESULT_MUTATION,
    "UpdateStrengthResult": UPDATE_STRENGTH_RESULT_MUTATION,
    "CreateWeighIn": CREATE_WEIGH_IN_MUTATION,
    "UpdateWeighIn": UPDATE_WEIGH_IN_MUTATION,
}


def clean_text(value: Any, *, max_len: int = 2000) -> str | None:
    """Strip ANSI escape sequences and control characters from provider-supplied strings."""
    if value is None:
        return None
    text = str(value)
    text = _ANSI_RE.sub("", text)
    text = _CTRL_RE.sub("", text)
    text = text.strip()
    if not text:
        return None
    if len(text) > max_len:
        return text[: max_len - 1] + "…"
    return text


_SAFE_URL_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")


def _safe_url_segment(value: str | None) -> str | None:
    if not value:
        return None
    seg = value.strip()
    if ".." in seg or not _SAFE_URL_SEGMENT_RE.fullmatch(seg):
        return None
    return seg


def wod_url(wod_id: str | None, gym_slug: str | None = None) -> str | None:
    wid = _safe_url_segment(wod_id)
    slug = _safe_url_segment(gym_slug)
    if not wid or not slug:
        return None
    return f"https://www.wodup.com/gyms/{slug}/wods/{wid}"


def normalize_profile(user: dict[str, Any]) -> dict[str, Any]:
    gyms = [
        {
            "id": str(g.get("id") or ""),
            "name": clean_text(g.get("name"), max_len=120),
            "slug": clean_text(g.get("slug"), max_len=120),
            "time_zone": clean_text(g.get("timeZone"), max_len=64),
        }
        for g in (user.get("subscribedGyms") or [])
        if isinstance(g, dict)
    ]
    return {
        "id": str(user.get("id") or ""),
        "name": clean_text(user.get("name"), max_len=120),
        "username": clean_text(user.get("username"), max_len=120),
        "time_zone": clean_text(user.get("timeZone"), max_len=64),
        "pr_count": user.get("prCount"),
        "results_count": user.get("resultsCount"),
        "gyms": gyms,
    }


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,64}$")


def _normalize_videos(movement: dict[str, Any]) -> list[dict[str, str]]:
    """Build safe YouTube/Vimeo demo links from gym overlays + default movement videos."""
    raw_entries: list[dict[str, Any]] = []
    for overlay in movement.get("currentUserMovementOverlays") or []:
        if isinstance(overlay, dict):
            for v in overlay.get("videosArray") or []:
                if isinstance(v, dict):
                    raw_entries.append(v)
    for v in movement.get("videosArray") or []:
        if isinstance(v, dict):
            raw_entries.append(v)

    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for item in raw_entries:
        service = str(clean_text(item.get("service"), max_len=32) or "").lower()
        vid = str(item.get("videoId") or "").strip()
        if not _VIDEO_ID_RE.fullmatch(vid):
            continue
        if service == "youtube":
            url = f"https://www.youtube.com/watch?v={vid}"
        elif service == "vimeo":
            url = f"https://vimeo.com/{vid}"
        else:
            continue
        if url in seen:
            continue
        seen.add(url)
        entry: dict[str, str] = {"url": url, "service": service}
        prov = clean_text(item.get("provider"), max_len=32)
        if prov:
            entry["provider"] = prov
        out.append(entry)
    return out


def _normalize_component(comp: dict[str, Any], *, detailed: bool) -> dict[str, Any]:
    workout = _as_dict(comp.get("workout"))
    movements: list[dict[str, Any]] = []
    concise_videos: list[dict[str, str]] = []
    for m in workout.get("movements") or []:
        if not isinstance(m, dict):
            continue
        vids = _normalize_videos(m)
        m_name = clean_text(m.get("name"), max_len=120)
        mov_obj: dict[str, Any] = {
            "id": str(m.get("id") or ""),
            "name": m_name,
            "slug": clean_text(m.get("slug"), max_len=120),
            "category": clean_text(m.get("category"), max_len=64),
        }
        if vids:
            mov_obj["videos"] = vids
            for v in vids:
                cv = {"movement": m_name or mov_obj["id"], **v}
                concise_videos.append(cv)
        movements.append(mov_obj)
    out: dict[str, Any] = {
        "id": str(comp.get("id") or ""),
        "prefix": clean_text(comp.get("prefix"), max_len=32),
        "name": clean_text(comp.get("name") or workout.get("name"), max_len=160),
        "workout_type": clean_text(workout.get("type"), max_len=64),
        "description": clean_text(workout.get("description"), max_len=2000 if detailed else 400),
        "movements": [m["name"] for m in movements if m.get("name")] if not detailed else movements,
    }
    if not detailed and concise_videos:
        out["videos"] = concise_videos
    if detailed:
        out["workout_id"] = str(workout.get("id") or "") or None
        out["section"] = clean_text(comp.get("section"), max_len=64)
        out["level"] = clean_text(comp.get("level"), max_len=64)
        out["pre_instructions"] = clean_text(comp.get("preInstructions"), max_len=1200)
        out["post_instructions"] = clean_text(comp.get("postInstructions"), max_len=1200)
        out["notes"] = clean_text(comp.get("notes"), max_len=1200)
        out["official_instructions"] = clean_text(workout.get("officialInstructions"), max_len=1200)
        if workout.get("details") is not None:
            out["workout_details"] = _clean_obj(workout.get("details"))
    return {k: v for k, v in out.items() if v is not None and v != []}


def _clean_obj(value: Any, *, depth: int = 0) -> Any:
    """Recursively sanitize nested provider JSON payloads (details, tieBreak)."""
    if depth > 6:
        return None
    if isinstance(value, str):
        return clean_text(value, max_len=800)
    if isinstance(value, list):
        return [_clean_obj(item, depth=depth + 1) for item in value[:100]]
    if isinstance(value, dict):
        return {
            str(clean_text(k, max_len=80) or ""): _clean_obj(v, depth=depth + 1) for k, v in list(value.items())[:100]
        }
    return value


def _normalize_result(res: dict[str, Any], *, detailed: bool) -> dict[str, Any]:
    workout = _as_dict(res.get("workout"))
    out: dict[str, Any] = {
        "id": str(res.get("id") or ""),
        "type": clean_text(res.get("type"), max_len=64),
        "wod_component_id": str(res["wodComponentId"]) if res.get("wodComponentId") else None,
        "workout_name": clean_text(workout.get("name"), max_len=160),
        "done_on": clean_text(res.get("doneOn"), max_len=32),
        "done_at": clean_text(res.get("doneAt"), max_len=64),
        "scaling": clean_text(res.get("scaling"), max_len=32),
        "score": res.get("score"),
        "description": clean_text(res.get("description"), max_len=800 if detailed else 240),
        "pr": bool(res.get("pr")),
        "pr_amount": res.get("prAmount"),
        "perceived_exertion": res.get("perceivedExertion"),
        "notes": clean_text(res.get("notes"), max_len=1200 if detailed else 240),
    }
    if detailed and res.get("details") is not None:
        out["details"] = _clean_obj(res.get("details"))
    if detailed and res.get("tieBreak") is not None:
        out["tie_break"] = _clean_obj(res.get("tieBreak"))
    return {k: v for k, v in out.items() if v is not None}


def normalize_timeline(
    days: list[dict[str, Any]],
    *,
    detailed: bool = False,
    limit: int = 30,
) -> tuple[list[dict[str, Any]], bool]:
    workouts: list[dict[str, Any]] = []
    truncated = False
    for day in days:
        if not isinstance(day, dict):
            continue
        date_str = clean_text(day.get("date"), max_len=32)
        for wod in day.get("completedWodsOccursOnDate") or []:
            if not isinstance(wod, dict):
                continue
            if len(workouts) >= limit:
                truncated = True
                break
            wid = str(wod.get("id") or "")
            gym = _as_dict(wod.get("gym"))
            gym_slug = clean_text(gym.get("slug"), max_len=120)
            class_type = _as_dict(wod.get("classType"))
            entry: dict[str, Any] = {
                "wod_id": wid,
                "url": wod_url(wid, gym_slug),
                "date": clean_text(wod.get("occursOn") or date_str, max_len=32),
                "name": clean_text(wod.get("name"), max_len=160),
                "gym": clean_text(gym.get("name"), max_len=120),
                "class_type": clean_text(class_type.get("name"), max_len=80),
                "results": [
                    _normalize_result(r, detailed=detailed) for r in (wod.get("results") or []) if isinstance(r, dict)
                ],
                "components": [
                    _normalize_component(c, detailed=detailed)
                    for c in (wod.get("wodComponents") or [])
                    if isinstance(c, dict)
                ],
            }
            if detailed:
                entry["coach_notes"] = clean_text(wod.get("coachNotes"), max_len=1200)
            workouts.append({k: v for k, v in entry.items() if v is not None})
        if truncated:
            break
    return workouts, truncated


def normalize_schedule(gyms: list[dict[str, Any]], *, limit: int = 30) -> tuple[list[dict[str, Any]], bool]:
    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    truncated = False
    for gym in gyms:
        if not isinstance(gym, dict):
            continue
        gym_name = clean_text(gym.get("name"), max_len=120)
        gym_slug = clean_text(gym.get("slug"), max_len=120)
        for kind, field_name in (("gym", "publishedWods"), ("personal", "publishedPersonalWods")):
            for wod in gym.get(field_name) or []:
                if not isinstance(wod, dict):
                    continue
                wid = str(wod.get("id") or "")
                if wid and wid in seen_ids:
                    continue
                if len(items) >= limit:
                    truncated = True
                    break
                if wid:
                    seen_ids.add(wid)
                class_type = _as_dict(wod.get("classType"))
                entry: dict[str, Any] = {
                    "wod_id": wid,
                    "url": wod_url(wid, gym_slug),
                    "occurs_on": clean_text(wod.get("occursOn"), max_len=32),
                    "name": clean_text(wod.get("name"), max_len=160),
                    "gym": gym_name,
                    "kind": kind,
                    "class_type": clean_text(class_type.get("name"), max_len=80),
                    "coach_notes": clean_text(wod.get("coachNotes"), max_len=600),
                    "components": [
                        _normalize_component(c, detailed=False)
                        for c in (wod.get("wodComponents") or [])
                        if isinstance(c, dict)
                    ],
                }
                items.append({k: v for k, v in entry.items() if v is not None})
            if truncated:
                break
        if truncated:
            break
    items.sort(key=lambda item: (str(item.get("occurs_on") or ""), str(item.get("name") or "")))
    return items, truncated


def normalize_wod_detail(wod: dict[str, Any]) -> dict[str, Any]:
    wid = str(wod.get("id") or "")
    gym = _as_dict(wod.get("gym"))
    gym_slug = clean_text(gym.get("slug"), max_len=120)
    class_type = _as_dict(wod.get("classType"))
    out: dict[str, Any] = {
        "wod_id": wid,
        "url": wod_url(wid, gym_slug),
        "name": clean_text(wod.get("name"), max_len=160),
        "occurs_on": clean_text(wod.get("occursOn"), max_len=32),
        "publish_at": clean_text(wod.get("publishAt"), max_len=64),
        "gym": clean_text(gym.get("name"), max_len=120),
        "gym_id": str(gym.get("id") or "") or None,
        "gym_time_zone": clean_text(gym.get("timeZone"), max_len=64),
        "current_user_can_log": bool(wod["currentUserCanLog"])
        if isinstance(wod.get("currentUserCanLog"), bool)
        else None,
        "class_type": clean_text(class_type.get("name"), max_len=80),
        "coach_notes": clean_text(wod.get("coachNotes"), max_len=2000),
        "components": [
            _normalize_component(c, detailed=True) for c in (wod.get("wodComponents") or []) if isinstance(c, dict)
        ],
        "results": [_normalize_result(r, detailed=True) for r in (wod.get("results") or []) if isinstance(r, dict)],
    }
    return {k: v for k, v in out.items() if v is not None}


def normalize_prs(
    user: dict[str, Any],
    *,
    movement_filter: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    needle = (movement_filter or "").strip().casefold()
    loads: list[dict[str, Any]] = []
    for item in user.get("heaviestLoadStats") or []:
        if not isinstance(item, dict):
            continue
        mov = _as_dict(item.get("movement"))
        name = clean_text(mov.get("name"), max_len=120) or ""
        if needle and needle not in name.casefold():
            continue
        loads.append(
            {
                "movement_id": str(mov.get("id") or ""),
                "movement": name,
                "category": clean_text(mov.get("category"), max_len=64),
                "load": item.get("load"),
                "load_unit": clean_text(item.get("loadUnit"), max_len=16),
                "reps": item.get("reps"),
                "done_at": clean_text(item.get("doneAt"), max_len=64),
            }
        )
    loads.sort(key=lambda x: (str(x.get("movement") or "").casefold(), -(x.get("load") or 0)))

    stats: list[dict[str, Any]] = []
    for item in user.get("movementStats") or []:
        if not isinstance(item, dict):
            continue
        mov = _as_dict(item.get("movement"))
        name = clean_text(mov.get("name"), max_len=120) or ""
        if needle and needle not in name.casefold():
            continue
        stats.append(
            {
                "movement_id": str(mov.get("id") or item.get("movementId") or ""),
                "movement": name,
                "result_count": item.get("resultCount"),
                "reps_total": item.get("repsTotal"),
                "distance_total": item.get("distanceTotal"),
            }
        )
    stats.sort(key=lambda x: -(x.get("result_count") or 0))

    rstats = _as_dict(user.get("resultStats"))
    return {
        "summary": {
            "total_prs": user.get("prCount"),
            "total_results": user.get("resultsCount"),
            "window_prs": rstats.get("prCount"),
            "window_active_days": rstats.get("resultDateCount"),
        },
        "heaviest_loads": loads[:limit],
        "heaviest_loads_truncated": len(loads) > limit,
        "top_movements": stats[:limit],
        "top_movements_truncated": len(stats) > limit,
    }


def _epley_1rm(load: float, reps: int) -> float | None:
    if load <= 0 or reps <= 0:
        return None
    if reps == 1:
        return round(load, 1)
    return round(load * (1.0 + reps / 30.0), 1)


def _result_sets_for_analytics(r: dict[str, Any]) -> list[dict[str, Any]]:
    outputs = [o for o in (r.get("outputs") or []) if isinstance(o, dict)]
    if outputs:
        return outputs
    det = r.get("details")
    if isinstance(det, dict):
        return [s for s in (det.get("sets") or []) if isinstance(s, dict)]
    return []


def normalize_movement_history(
    movement: dict[str, Any],
    user: dict[str, Any],
    *,
    limit: int = 30,
) -> dict[str, Any]:
    prs = [
        {
            "reps": p.get("reps"),
            "load": p.get("load"),
            "load_unit": clean_text(p.get("loadUnit"), max_len=16),
            "done_at": clean_text(p.get("doneAt"), max_len=64),
        }
        for p in (user.get("strengthPrsForMovement") or [])
        if isinstance(p, dict)
    ]
    raw_results = [r for r in (user.get("resultsForMovement") or []) if isinstance(r, dict)]
    raw_results.sort(key=lambda r: str(r.get("doneAt") or r.get("doneOn") or ""), reverse=True)

    total_reps = 0
    total_volume = 0.0
    unit_counts: dict[str, int] = {}
    best_est_1rm: float | None = None
    per_result_1rm: dict[int, float] = {}
    for idx, r in enumerate(raw_results):
        best_here: float | None = None
        for s in _result_sets_for_analytics(r):
            reps = s.get("reps")
            load = s.get("load")
            if isinstance(reps, int) and not isinstance(reps, bool) and reps > 0:
                total_reps += reps
                if isinstance(load, (int, float)) and not isinstance(load, bool) and float(load) > 0:
                    total_volume += reps * float(load)
                    u = clean_text(s.get("loadUnit"), max_len=16)
                    if u:
                        unit_counts[u] = unit_counts.get(u, 0) + 1
                    est = _epley_1rm(float(load), reps)
                    if est is not None and (best_here is None or est > best_here):
                        best_here = est
        if best_here is not None:
            per_result_1rm[idx] = best_here
            if best_est_1rm is None or best_here > best_est_1rm:
                best_est_1rm = best_here

    volume_unit = max(unit_counts, key=unit_counts.__getitem__) if unit_counts else None
    truncated = len(raw_results) > limit
    results: list[dict[str, Any]] = []
    for idx, r in enumerate(raw_results[:limit]):
        norm = _normalize_result(r, detailed=False)
        if r.get("wodId"):
            wid = str(r["wodId"])
            norm["wod_id"] = wid
            wod_obj = _as_dict(r.get("wod"))
            gym_slug = clean_text(_as_dict(wod_obj.get("gym")).get("slug"), max_len=120)
            url = wod_url(wid, gym_slug)
            if url:
                norm["url"] = url
        if idx in per_result_1rm:
            norm["est_1rm"] = per_result_1rm[idx]
        outputs = [
            {
                k: v
                for k, v in {
                    "reps": o.get("reps"),
                    "load": o.get("load"),
                    "load_unit": clean_text(o.get("loadUnit"), max_len=16),
                    "distance": o.get("distance"),
                    "distance_unit": clean_text(o.get("distanceUnit"), max_len=16),
                    "duration": o.get("duration"),
                    "duration_unit": clean_text(o.get("durationUnit"), max_len=16),
                }.items()
                if v is not None
            }
            for o in (r.get("outputs") or [])
            if isinstance(o, dict)
        ]
        if outputs:
            norm["outputs"] = outputs
        results.append(norm)
    vids = _normalize_videos(movement)
    if not vids:
        for p in user.get("strengthPrsForMovement") or []:
            if isinstance(p, dict) and isinstance(p.get("movement"), dict):
                vids = _normalize_videos(p["movement"])
                if vids:
                    break
    mov_out: dict[str, Any] = {
        "id": str(movement.get("id") or ""),
        "name": clean_text(movement.get("name"), max_len=120),
        "slug": clean_text(movement.get("slug"), max_len=120),
        "category": clean_text(movement.get("category"), max_len=64),
    }
    if vids:
        mov_out["videos"] = vids
    analytics: dict[str, Any] = {
        "total_workouts": len(raw_results),
        "total_reps": total_reps,
        "total_volume": round(total_volume, 1),
        "volume_unit": volume_unit,
        "best_est_1rm": best_est_1rm,
    }
    return {
        "movement": mov_out,
        "analytics": analytics,
        "strength_prs": prs,
        "results": results,
        "truncated": truncated,
    }


def _safe_https_url(raw: Any) -> str | None:
    text = clean_text(raw, max_len=1000)
    if text and text.startswith("https://"):
        return text
    return None


def normalize_progress_photos(user: dict[str, Any], *, limit: int = 25) -> dict[str, Any]:
    raw_items = [p for p in (user.get("progressPhotos") or []) if isinstance(p, dict)]
    raw_items.sort(key=lambda p: str(p.get("takenOn") or ""), reverse=True)
    truncated = len(raw_items) > limit
    photos: list[dict[str, Any]] = []
    for p in raw_items[:limit]:
        img = _as_dict(p.get("image"))
        creator = _as_dict(p.get("createdByUser"))
        gym = _as_dict(p.get("gym"))
        item: dict[str, Any] = {
            "id": str(p.get("id") or ""),
            "taken_on": clean_text(p.get("takenOn"), max_len=32),
            "angle": clean_text(p.get("angle"), max_len=64),
            "visibility": clean_text(p.get("visibility"), max_len=64),
            "uploaded_by": clean_text(creator.get("name"), max_len=120),
            "gym": clean_text(gym.get("name"), max_len=120),
            "url": _safe_https_url(img.get("url")),
            "thumbnail_url": _safe_https_url(img.get("thumbnail")),
            "width": img.get("width"),
            "height": img.get("height"),
            "status": clean_text(img.get("status"), max_len=32),
        }
        photos.append({k: v for k, v in item.items() if v is not None})
    return {
        "count": len(photos),
        "total_count": len(raw_items),
        "truncated": truncated,
        "photos": photos,
    }


def normalize_weigh_in(raw: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(raw.get("id") or ""),
        "taken_at": clean_text(raw.get("takenAt"), max_len=64),
        "weight": raw.get("weight"),
        "weight_unit": clean_text(raw.get("weightUnit"), max_len=16),
        "body_fat_percent": raw.get("bodyFatPercent"),
        "waist": raw.get("waist"),
        "chest": raw.get("chest"),
        "arm": raw.get("arm"),
        "thigh": raw.get("thigh"),
        "hip": raw.get("hip"),
        "measurement_unit": clean_text(raw.get("measurementUnit"), max_len=16),
        "time_zone": clean_text(raw.get("timeZone"), max_len=64),
        "notes": clean_text(raw.get("notes"), max_len=500),
    }


def normalize_weigh_ins(user: dict[str, Any], *, limit: int = 25) -> dict[str, Any]:
    raw_items = [w for w in (user.get("weighIns") or []) if isinstance(w, dict)]
    raw_items.sort(key=lambda w: str(w.get("takenAt") or ""), reverse=True)
    truncated = len(raw_items) > limit
    items = [normalize_weigh_in(w) for w in raw_items[:limit]]
    return {
        "count": len(items),
        "total_count": len(raw_items),
        "truncated": truncated,
        "weigh_ins": items,
    }
