# Changelog

All notable changes to `wodup-mcp` are documented here.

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
