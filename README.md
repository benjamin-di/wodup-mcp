# wodup-mcp

Read-only [Model Context Protocol](https://modelcontextprotocol.io/) (MCP) server
for [WodUp](https://www.wodup.com): workout history, gym WOD schedules, strength
PRs, and movement progression over WodUp's GraphQL API.

## What it does (and does not do)

- Reads your completed workouts, scores, scaling, RPE, PRs, and notes.
- Reads today's and upcoming programmed WODs across your subscribed gyms.
- Reads your strength PRs, heaviest loads, movement stats, and per-movement history.
- **Never** modifies, logs, or deletes workouts, results, memberships, or billing.
- **Never** stores your WodUp password or automates sign-in: humans sign in
  themselves via `wodup-mcp login` (local) or the hosted `signin-window`
  Connections page.

## Quick start (local stdio)

```bash
# 1. Sign in once in a real browser window (saves session cookies locally)
uvx --from "wodup-mcp[login]" wodup-mcp login

# 2. Run over stdio for Claude Code / Claude Desktop / Cursor
uvx wodup-mcp
```

## Tools

All v1 tools are **R0 read-only**:

| Tool | Class | Description |
|---|---|---|
| `wodup_status` | R0 read | Saved session freshness, bound athlete, daily budget & breaker; optional `check=true` canary |
| `wodup_connect` | R0 read | Static Connections URL or local login instructions (never starts a browser) |
| `wodup_get_timeline` | R0 read | Completed WODs, results, notes, scaling, RPE, and PR flags in a date range |
| `wodup_get_schedule` | R0 read | Programmed gym WODs and personal WODs for a date range across your subscribed gyms |
| `wodup_get_workout` | R0 read | Full WOD detail: components, movements, coach/pre/post instructions, and your results |
| `wodup_get_prs` | R0 read | Strength PRs, heaviest loads, movement counts, and summary stats |
| `wodup_get_movement_history` | R0 read | Search a movement and retrieve your chronological logged results for progression analysis |

## Documentation

- [docs/DESIGN.md](docs/DESIGN.md) — prior art, architecture, and tool contracts
- [docs/PERMISSIONS.md](docs/PERMISSIONS.md) — multi-user isolation and personal-only account model
- [docs/CONNECTIONS.md](docs/CONNECTIONS.md) — hosted `signin-window` Connections setup and trust model

## Provider terms & limits

Use `wodup-mcp` only on your own WodUp account at human pace. Requests are
paced (~1 req/s), budgeted per UTC day, and paused automatically on 429/403/5xx
pushback.
