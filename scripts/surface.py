#!/usr/bin/env python3
"""Extract or update schema-1 surface.json for wodup-mcp (MCP tools, CLI commands, HTTP/web routes)."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SURFACE_PATH = ROOT / "surface.json"

SECTIONS = (
    "tools",
    "prompts",
    "resources",
    "resource_templates",
    "instructions",
    "cli",
    "environment",
    "configuration",
    "profiles",
    "web",
)

WEB_ROUTES: tuple[dict[str, str], ...] = (
    {"name": "GET /health", "description": "Unauthenticated container health probe"},
    {"name": "GET /", "description": "Root redirect to /connections/"},
    {"name": "GET /connections/", "description": "OIDC-guarded personal WodUp Connections status page"},
    {"name": "POST /connections/start", "description": "Start a fenced signin-window browser login attempt"},
    {"name": "POST /connections/disconnect", "description": "Persist durable disconnect barrier and clear session"},
    {"name": "GET /connect/{id}", "description": "Owner-authorized signin-window Relay page"},
)


def _extract_tools() -> list[dict[str, Any]]:
    """Full MCP tool declarations as clients see them, so release planning can compare input schemas."""
    from fastmcp import Client

    from wodup_mcp.config import Settings
    from wodup_mcp.server import build_server

    async def _list(mcp: Any) -> list[dict[str, Any]]:
        async with Client(mcp) as client:
            tools = await client.list_tools()
        return [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools]

    with tempfile.TemporaryDirectory() as tmp:
        mcp, _ = build_server(Settings(state_dir=Path(tmp)))
        tools = asyncio.run(_list(mcp))
    return sorted(tools, key=lambda t: t["name"])


def extract() -> dict[str, Any]:
    tools = _extract_tools()
    web = list(WEB_ROUTES)
    return {
        "schema": 1,
        "service": "wodup-mcp",
        # Fleet release contract vocabulary: complete | partial | unsupported | not-applicable.
        # Server instructions, CLI subcommands and WODUP_* environment variables exist but are not extracted.
        "coverage": {
            "tools": "complete",
            "prompts": "not-applicable",
            "resources": "not-applicable",
            "resource_templates": "not-applicable",
            "instructions": "unsupported",
            "cli": "unsupported",
            "environment": "unsupported",
            "configuration": "not-applicable",
            "profiles": "not-applicable",
            "web": "complete",
        },
        "tools": tools,
        "prompts": [],
        "resources": [],
        "resource_templates": [],
        "instructions": [],
        "cli": [],
        "environment": [],
        "configuration": [],
        "profiles": [],
        "web": web,
    }


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    data = extract()
    rendered = json.dumps(data, indent=2, sort_keys=False) + "\n"
    if args == ["update"]:
        SURFACE_PATH.write_text(rendered, encoding="utf-8")
        print(f"updated {SURFACE_PATH}")
        return 0
    if args == ["check"]:
        if not SURFACE_PATH.exists() or SURFACE_PATH.read_text(encoding="utf-8") != rendered:
            print("surface.json drifted; run `uv run python scripts/surface.py update`", file=sys.stderr)
            return 1
        return 0
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
