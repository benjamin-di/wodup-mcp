# wodup-mcp

[Model Context Protocol](https://modelcontextprotocol.io/) (MCP) server
for [WodUp](https://www.wodup.com): workout history, gym WOD schedules, strength
PRs, movement progression, and confirmed Strength WOD logging over WodUp's GraphQL API.

## What it does (and does not do)

- Reads your completed workouts, scores, scaling, RPE, PRs, and notes.
- Reads today's and upcoming programmed WODs across your subscribed gyms.
- Reads your strength PRs, heaviest loads, movement stats, and per-movement history.
- Optionally logs or updates **Strength** WOD sets/reps/holds/loads and **weigh-ins**
  (bodyweight, body fat %, circumferences) via a two-step `prepare -> confirm_token -> commit`
  flow (disabled by default; enable with `WODUP_WRITES_ENABLED=1`, pause anytime with `wodup-mcp freeze`).
- **Never** deletes workouts, results, or weigh-ins, or touches gym memberships or billing.
- **Never** stores your WodUp password or automates sign-in: humans sign in
  themselves via `wodup-mcp login` (local) or the hosted `signin-window`
  Connections page.

## Quick start (local stdio)

```bash
# 1. Sign in once in a real browser window (saves session cookies locally)
uvx --from "wodup-mcp[login]" wodup-mcp login

# 2. Run over stdio for Claude Code / Claude Desktop / Cursor
uvx wodup-mcp

# 3. Export a complete local JSON/CSV backup (optional)
uvx wodup-mcp export --out ./wodup-backup --csv --download-photos
```

## Tools

Read tools are **R0 read-only**; Strength WOD logging uses **R2 prepare + confirm_token + commit**:

| Tool | Class | Description |
|---|---|---|
| `wodup_status` | R0 read | Saved session freshness, bound athlete, daily budget & breaker; optional `check=true` canary |
| `wodup_connect` | R0 read | Static Connections URL or local login instructions (never starts a browser) |
| `wodup_get_timeline` | R0 read | Completed WODs, results, notes, scaling, RPE, and PR flags in a date range |
| `wodup_get_schedule` | R0 read | Programmed gym WODs and personal WODs for a date range across your subscribed gyms |
| `wodup_get_workout` | R0 read | Full WOD detail: components, movements, coach/pre/post instructions, and your results |
| `wodup_get_prs` | R0 read | Strength PRs, heaviest loads, movement counts, and summary stats |
| `wodup_get_movement_history` | R0 read | Search a movement and retrieve your chronological logged results for progression analysis |
| `wodup_prepare_wod_log` | R0 read | Validate Strength WOD sets/loads, show diff & prior best, mint a 10-minute `confirm_token` (no write) |
| `wodup_commit_wod_log` | R2 write | Commit a prepared Strength WOD log using a single-use `confirm_token` (requires `WODUP_WRITES_ENABLED=1`) |
| `wodup_get_weigh_ins` | R0 read | Read logged bodyweight, body fat %, and circumference measurements |
| `wodup_prepare_weigh_in` | R0 read | Validate bodyweight/biometrics, preview against latest weigh-in, mint a 10-minute `confirm_token`; updates can remove stored values with `clear_fields` |
| `wodup_commit_weigh_in` | R2 write | Commit a prepared weigh-in create/update using a single-use `confirm_token` (requires `WODUP_WRITES_ENABLED=1`) |
| `wodup_get_progress_photos` | R0 read | Read logged progress photos (date, angle, uploader, visibility, and image URLs) |

## Documentation

- [docs/DESIGN.md](docs/DESIGN.md) — prior art, architecture, and tool contracts
- [docs/PERMISSIONS.md](docs/PERMISSIONS.md) — multi-user isolation and personal-only account model
- [docs/CONNECTIONS.md](docs/CONNECTIONS.md) — hosted `signin-window` Connections setup and trust model

## Provider terms & limits

Use `wodup-mcp` only on your own WodUp account at human pace. Requests are
paced (burst 2, 0.5s refill), budgeted per UTC day, and paused automatically on 429/403/5xx
pushback.
