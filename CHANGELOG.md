# Changelog

All notable changes to `wodup-mcp` are documented here.

## [0.5.3] - 2026-12-23

### Fixed

- Trying a sign-in again while another one is open no longer uses up the link: it keeps working once the other sign-in has ended.

### Upgrade

- Action required: None.
- Rollback: compatible with the previous version.

## [0.5.2] - 2026-12-22

### Fixed

- Keep a finished WodUp sign-in when the page was closed: the server now runs the sign-in relay for its whole life and closes open sign-in windows on shutdown. Before, only an open page noticed that the sign-in had finished.
- The login service cancels a sign-in window that nobody has followed for two minutes, so a crash no longer blocks the next sign-in until the time limit.
- Move to mcp-account-kit 0.4.2 and signin-window 1.0.

### Upgrade

- Action required: None.
- Rollback: compatible with the previous version.

## [0.5.1] - 2026-12-12

### Fixed

- Keep the application signed out after explicit logout until the user chooses to sign in again.

### Upgrade

- Action required: none.
- Rollback: compatible. Restore 0.5.0 with its locked dependencies.

## [0.5.0] - 2026-12-10

### Changed

- `surface.json` records full MCP tool declarations (input and output schemas) and per-section coverage status.

### Added

- `wodup_prepare_weigh_in` accepts `clear_fields` (update only) to remove stored measurements or notes from an existing weigh-in; cleared fields are sent to WodUp as explicit nulls and shown as `cleared=...` in the preview. Omitted arguments still keep stored values.

### Fixed

- Weigh-in updates that change only notes, units, `taken_at` or cleared fields are no longer rejected for missing a measurement; updates that would leave a weigh-in with no measurement are refused at prepare and re-checked at commit.

### Upgrade

- Action required: none.
- Rollback: compatible with 0.4.3.

## [0.4.3] - 2026-12-02

### Changed
- Adopted `mcp-account-kit[web]==0.1.0` for shared bearer auth, atomic file I/O, build identity, structured JSONL logging, error catalog, rate-limit/budget state, encrypted session storage, OIDC Connections UI, and login-service runtime.
- Rebased `Dockerfile.login` onto pinned `ghcr.io/benjamin-di/mcp-login-base` to share the locked-down Chrome, noVNC, and `browser-node` base layers.

## [0.4.2] - 2026-12-02

### Added
- `wodup-mcp export --out <path> [--csv] [--download-photos] [--since YYYY-MM-DD] [--person <id>]`
  CLI command for full portable backups (profile, paginated workout & result
  history, PRs/movement stats, weigh-ins, progress photos, optional CSV, and
  optional allowlisted progress photo downloads).

## [0.4.1] - 2026-12-02

### Fixed
- Generate gym-scoped WodUp workout URLs (`https://www.wodup.com/gyms/{gym_slug}/wods/{wod_id}`)
  across timeline, schedule, workout detail, movement history, and WOD log
  preview/commit/recovery responses instead of the 404 `/wods/{wod_id}` path.
- Fetch `wod { id gym { id slug } }` in `MovementHistory` so movement history
  results emit valid gym-scoped WOD links, and omit `url` when `gym_slug` or
  `wod_id` is missing or fails safe path-segment validation.

## [0.4.0] - 2026-12-02

### Added
- `wodup_get_progress_photos` (R0 read) listing logged WodUp progress photos
  (date, angle, visibility, uploader, gym, and HTTPS image/thumbnail URLs —
  useful for detecting coach-uploaded InBody scans).
- Movement Analytics summary (`total_workouts`, `total_reps`, `total_volume`,
  `volume_unit`, `best_est_1rm`, plus per-session `est_1rm`) on
  `wodup_get_movement_history` with zero extra API calls.

## [0.3.1] - 2026-12-02

### Added
- Expose normalized exercise demo video links (YouTube/Vimeo from WodUp's
  `videosArray` and `currentUserMovementOverlays`) on `wodup_get_workout`,
  `wodup_get_schedule`, and `wodup_get_movement_history` with zero extra API calls.

## [0.3.0] - 2026-12-02

### Fixed
- Serialize `ResultInput.details` as a JSON string for WodUp's Absinthe `Json!`
  scalar on both `CreateStrengthResult` and `UpdateStrengthResult` (fixes
  `rejected` validation failures on live WodUp commits).
- Support timed-hold Strength sets (`duration` + `duration_unit` with optional
  `load`, e.g. planks) alongside rep-based sets.
- Log sanitized GraphQL rejection error keys server-side in `site.py` without
  exposing raw provider text to the model.

### Added
- Bodyweight and biometrics (`WeighIn`) support: `wodup_get_weigh_ins` (R0 read),
  `wodup_prepare_weigh_in` (R0 preview + 10m `wwin_` `confirm_token`), and
  `wodup_commit_weigh_in` (R2 `CreateWeighIn` / `UpdateWeighIn`) with kind-fenced
  tokens, full-merge update preservation, and durable audit logging.

### Changed
- Combined `PrepareWodLogContext` GraphQL query cuts `wodup_prepare_wod_log` from
  3 sequential requests to 1 (~18x faster on live WodUp).
- Persistent per-account HTTP/1.1 `httpx.Client` with explicit per-request
  `Cookie:` header and cleared jar eliminates ~550ms TCP/TLS setup per call.
- Token-bucket pacing (`burst=2`, `refill=0.5s`) and skip of `_logged_movements()`
  on numeric movement IDs while keeping strict 429/403/5xx circuit breakers.

## [0.2.0] - 2026-12-02

### Added
- R2 Strength WOD logging via two-step `wodup_prepare_wod_log` -> single-use
  10-minute `confirm_token` -> `wodup_commit_wod_log` (`CreateStrengthResult` /
  `UpdateStrengthResult`).
- Off by default (`WODUP_WRITES_ENABLED=1`), daily UTC write cap
  (`WODUP_DAILY_WRITE_CAP=20`), and operator kill-switch CLI
  (`wodup-mcp freeze` / `wodup-mcp unfreeze`).
- Durable per-person write ledger (`write-ledger.json`) with fail-closed corrupt
  handling, crash-recovery fencing (`outcome_unknown` receipt on abandoned
  `in_progress` holds), replay idempotency, TOCTOU live re-checks, full-merge
  `updateResult` preservation of untouched fields, and append-only audit log
  (`write-audit.jsonl`).

## [0.1.8] - 2026-12-01

### Fixed
- Self-contained `ToolResult.content` JSON payloads, canonical movement history
  resolution, WOD write metadata fields, Connections OIDC badge tone, and
  Relay `authorize` strict boolean return.

## [0.1.1] - 2026-12-01

### Fixed
- Wrap `Connections.build_app()` with `BrowserAuth.middleware` so OIDC login
  sessions and `PAGE_HEADERS` security headers are enforced; add `GET /` →
  `/connections/` redirect.
- Enforce `Host` allowlist validation (`421 Misdirected Request`) in
  `BrowserRoutes` on `/`, `/connections/*`, and `/connect/*`.
- Fail closed in `Accounts.is_disconnected()` on corrupted/unreadable control
  records and reject empty attempt tokens in `Connections.on_signed_in()`.
- Tighten `wodup_login` host-suffix boundary and require `session_token` cookie.
- Recursively sanitize nested `details`/`tieBreak` strings, trip the pushback
  breaker on HTTP `5xx`, enforce explicit `0700` state directory modes, and
  remove the unused `allow_plaintext_session` config flag.

## [0.1.0] - 2026-12-01

### Added
- Initial read-only (`R0`) MCP server for WodUp over `https://www.wodup.com/api/graphql`.
- Seven tools: `wodup_status`, `wodup_connect`, `wodup_get_timeline`,
  `wodup_get_schedule`, `wodup_get_workout`, `wodup_get_prs`, and
  `wodup_get_movement_history`.
- Human-only browser sign-in (`wodup_login`) built on `signin-window[oidc]` and
  `account-connections` (personal-only, `max_shares=0`, durable POSIX disconnect
  barriers, AES-GCM sealed per-person sessions).
- Multi-user isolation from commit 1 (`X-Fleet-Person` / immutable OIDC
  `(issuer, subject)` mode + standalone stdio mode).
- Offline CI test suite covering safety boundaries, login safety, tool surface
  snapshot & budget, multi-user isolation, and FastMCP wire conformance.
