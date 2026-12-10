# Design record

Why `wodup-mcp` is built this way. [README.md](../README.md) is the user
contract; [PERMISSIONS.md](PERMISSIONS.md) documents multi-user isolation;
[CONNECTIONS.md](CONNECTIONS.md) documents hosted browser sign-in.

## Prior art (checked 2026-12-01)

Searches run before implementation:
- MCP Registry (`/v0/servers?search=wodup`): 0 servers.
- GitHub (`gh search repos "wodup mcp"` and code search): 0 MCP servers.
- PyPI (`wodup`, `wodup-mcp`): both available (`404`).
- npm (`wodup`): 0 packages.
- Official WodUp APIs inspected:
  - **WodUp Athlete API (`https://athlete-api.wodup.com/v1`, alpha, OpenAPI `v1.0.0`)**:
    Bearer `sk_athlete_...` keys created at `https://www.wodup.com/settings/api`.
    As of 2026-12-01, the OpenAPI spec exposes only 9 endpoints (`/v1/me`,
    `/v1/gyms`, `/v1/gyms/{id}/posts`, `/v1/workouts/benchmarks`,
    `/v1/workouts/{id}`, `POST /v1/nutrition_logs`) — no workout results,
    training sessions, PRs, or daily gym WOD schedules yet.
  - **WodUp Web GraphQL API (`https://www.wodup.com/api/graphql`)**:
    Live Elixir/Absinthe endpoint with public schema introspection and full
    athlete coverage (`activityTimeline`, `publishedWods`, `wod`,
    `heaviestLoadStats`, `strengthPrsForMovements`, `movementStats`,
    `resultsForMovement`, `searchMovements`, `resultStats`).
- Open-source references reviewed:
  - `chuckmag/WodUpExporter`: demonstrates `POST /api/graphql` with `session_token` cookie.
  - `herrerake/openhealth`: TypeScript connector for WodUp's gym/partner REST API.

Decision: **Build our own, publish as MIT (`benjamin-di/wodup-mcp`)**, with all
provider calls behind a `WodupBackend` Protocol so `athlete-api.wodup.com` can
be adopted cleanly once WodUp adds results/WOD endpoints.

## Tool classification

Read tools are **R0 read-only**; `v0.2.0` adds two-step **R2** Strength WOD logging
(off by default via `WODUP_WRITES_ENABLED=1`, with daily UTC cap `WODUP_DAILY_WRITE_CAP=20`
and operator kill-switch `wodup-mcp freeze` / `unfreeze`):

| Tool | Class | Notes |
|---|---|---|
| `wodup_status` | R0 read | Local state snapshot; optional budgeted GraphQL canary with `check=true` |
| `wodup_connect` | R0 read | Static Connections URL or local login instructions; starts nothing |
| `wodup_get_timeline` | R0 read | Bounded date window (max 90 days), `concise` or `detailed` |
| `wodup_get_schedule` | R0 read | Bounded date window (max 31 days) across subscribed gyms |
| `wodup_get_workout` | R0 read | Single WOD detail by id |
| `wodup_get_prs` | R0 read | Native server-side PR/load/movement stats; optional movement filter |
| `wodup_get_movement_history` | R0 read | Search movement by name + chronological logged results |
| `wodup_prepare_wod_log` | R0 read | Validates Strength WOD components/sets in 1 combined GraphQL query, mints 10m single-use `confirm_token` |
| `wodup_commit_wod_log` | R2 write | Durable per-person write ledger + append-only `write-audit.jsonl`, TOCTOU live re-check, full-merge update, replay idempotency |
| `wodup_get_weigh_ins` | R0 read | Logged bodyweight, body fat %, and circumference measurements |
| `wodup_prepare_weigh_in` | R0 read | Validates weigh-in create/update (updates may `clear_fields`, sent as explicit nulls; omitted fields are kept), previews against latest entry, mints 10m kind-fenced `wwin_` `confirm_token` |
| `wodup_commit_weigh_in` | R2 write | Durable R2 `CreateWeighIn`/`UpdateWeighIn` with full-merge update preservation and replay idempotency |
| `wodup_get_progress_photos` | R0 read | Logged progress photos metadata (date, angle, uploader, visibility, HTTPS image/thumbnail URLs) |

## Key decisions

| Decision | Why |
|---|---|
| `WodupBackend` Protocol over `www.wodup.com/api/graphql` | Gives full workout/PR/schedule coverage today while keeping a clean seam to swap in `athlete-api.wodup.com` later. |
| Human-only `signin-window[oidc]` + `account-connections` (`max_shares=0`) | Serving code never sees passwords or runs browser automation. Durable POSIX disconnect barriers and immutable OIDC subject binding from commit 1. |
| Single network module (`site.py`) | Structural boundary pinned by `tests/test_safety.py`: host allowlist `www.wodup.com`, path allowlist `/api/graphql`, no redirects off-allowlist, token-bucket pacing (burst 2, 0.5s refill), UTC daily budget, persisted 5m/30m breaker. |
| Native GraphQL stats queries instead of timeline scraping | `heaviestLoadStats`, `strengthPrsForMovements`, `movementStats`, and `resultsForMovement` answer PR and progression questions in 1–2 requests instead of scanning years of pages. |
| Open Pydantic output schemas (`extra="allow"`) + closed error envelope | Additive fields never break clients; exception text and raw provider bodies never reach the model. |
| Untrusted content sanitization | Workout descriptions, coach notes, and athlete notes have control/ANSI characters stripped and are declared untrusted data in server `instructions`. |
