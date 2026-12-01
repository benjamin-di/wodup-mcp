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
    from wodup_mcp.config import Settings
    from wodup_mcp.server import build_server

    with tempfile.TemporaryDirectory() as tmp:
        mcp, _ = build_server(Settings(state_dir=Path(tmp)))
        tools = asyncio.run(mcp.list_tools())
    out: list[dict[str, Any]] = []
    for tool in sorted(tools, key=lambda t: t.name):
        params = sorted((tool.parameters or {}).get("properties", {}).keys())
        out.append({"name": tool.name, "parameters": params})
    return out


def extract() -> dict[str, Any]:
    tools = _extract_tools()
    web = list(WEB_ROUTES)
    return {
        "schema": 1,
        "service": "wodup-mcp",
        "coverage": {
            "tools": len(tools),
            "prompts": 0,
            "resources": 0,
            "resource_templates": 0,
            "instructions": 0,
            "cli": 0,
            "environment": 0,
            "configuration": 0,
            "profiles": 0,
            "web": len(web),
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
