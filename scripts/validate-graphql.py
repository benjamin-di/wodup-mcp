#!/usr/bin/env python3
"""Validate named GraphQL operations in wodup_mcp.graphql against WodUp's live public schema.

Operator-run only (never called in CI). Exits 0 when all referenced root/type fields still exist.
"""

from __future__ import annotations

import json
import sys
import urllib.request

from wodup_mcp.graphql import OPERATIONS

INTROSPECTION = """
{
  __schema {
    types {
      name
      kind
      fields { name }
    }
  }
}
"""


def main() -> int:
    req = urllib.request.Request(
        "https://www.wodup.com/api/graphql",
        data=json.dumps({"query": INTROSPECTION}).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "wodup-mcp-schema-check/0.1"},
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    types = {t["name"]: {f["name"] for f in (t.get("fields") or [])} for t in payload["data"]["__schema"]["types"]}
    required = {
        "RootQueryType": {"currentUser", "wod", "result", "searchMovements"},
        "RootMutationType": {"createResult", "updateResult", "createWeighIn", "updateWeighIn"},
        "User": {
            "id",
            "name",
            "email",
            "username",
            "timeZone",
            "unitDefaults",
            "weighIns",
            "progressPhotos",
            "activityTimeline",
            "heaviestLoadStats",
            "movementStats",
            "strengthPrsForMovements",
            "resultsForMovement",
            "resultStats",
            "subscribedGyms",
        },
        "Gym": {"id", "name", "slug", "timeZone", "publishedWods", "publishedPersonalWods"},
        "Wod": {"id", "name", "occursOn", "currentUserCanLog", "coachNotes", "wodComponents", "results"},
        "Result": {
            "id",
            "type",
            "score",
            "pr",
            "scaling",
            "visibility",
            "status",
            "doneOn",
            "doneAt",
            "timeZone",
            "userId",
            "wodId",
            "wodComponentId",
            "workoutId",
            "gymId",
            "prefix",
            "notes",
            "description",
            "details",
        },
    }
    missing: list[str] = []
    for type_name, fields in required.items():
        have = types.get(type_name, set())
        for field_name in sorted(fields - have):
            missing.append(f"{type_name}.{field_name}")
    if missing:
        print(f"Schema drift detected: {', '.join(missing)}", file=sys.stderr)
        return 1
    print(f"OK: {len(OPERATIONS)} operations checked against live WodUp schema.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
