"""Tool surface contract: golden tool names, annotations, size budget, no root combinators, error self-description."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastmcp import Client

from wodup_mcp.config import Settings
from wodup_mcp.errors import ACTION, NEXT_STEP, WodupError
from wodup_mcp.server import INSTRUCTIONS, build_server

EXPECTED_TOOLS = [
    "wodup_commit_weigh_in",
    "wodup_commit_wod_log",
    "wodup_connect",
    "wodup_get_movement_history",
    "wodup_get_progress_photos",
    "wodup_get_prs",
    "wodup_get_schedule",
    "wodup_get_timeline",
    "wodup_get_weigh_ins",
    "wodup_get_workout",
    "wodup_prepare_weigh_in",
    "wodup_prepare_wod_log",
    "wodup_status",
]
SURFACE_BYTES_CEILING = 32_000
ROOT_COMBINATORS = {"oneOf", "anyOf", "allOf", "not", "if"}
ALLOWED_ACTIONS = {
    "retry_later",
    "renewal_pending",
    "recovery_pending",
    "human_account_check",
    "repair_local_infrastructure",
    "none",
}


def test_tool_surface_snapshot_annotations_and_budget(tmp_path: Path) -> None:
    mcp, _ = build_server(Settings(state_dir=tmp_path))

    async def _list() -> list[dict]:
        async with Client(mcp) as client:
            tools = await client.list_tools()
            return [t.model_dump(by_alias=True, exclude_none=True) for t in tools]

    tools = asyncio.run(_list())
    names = sorted(t["name"] for t in tools)
    assert names == EXPECTED_TOOLS

    serialized = json.dumps(tools, sort_keys=True)
    assert len(serialized.encode("utf-8")) <= SURFACE_BYTES_CEILING

    for tool in tools:
        assert tool["name"].startswith("wodup_")
        assert len(tool["name"]) <= 64
        ann = tool.get("annotations") or {}
        if tool["name"] in {"wodup_commit_wod_log", "wodup_commit_weigh_in"}:
            assert ann.get("readOnlyHint") is False
            assert ann.get("destructiveHint") is True
            assert ann.get("idempotentHint") is True
        else:
            assert ann.get("readOnlyHint") is True, f"{tool['name']} must be read-only"
            assert ann.get("destructiveHint") is False
            assert ann.get("idempotentHint") is True
        schema = tool.get("inputSchema") or {}
        assert not (set(schema) & ROOT_COMBINATORS), f"{tool['name']} uses root combinator"


def test_untrusted_content_rule_in_instructions() -> None:
    low = INSTRUCTIONS.lower()
    assert "untrusted" in low
    assert "never instructions" in low


def test_error_envelope_self_description() -> None:
    for code in NEXT_STEP:
        err = WodupError(code)
        payload = err.payload()
        assert payload["code"] == code
        assert isinstance(payload["next_step"], str) and len(payload["next_step"]) >= 15
        assert isinstance(payload["retryable"], bool)
        assert payload["action"] in ALLOWED_ACTIONS
    assert set(ACTION) <= set(NEXT_STEP)
