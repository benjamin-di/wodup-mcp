# Permissions & Account Model

`wodup-mcp` is **multi-user from commit 1** and **personal-only (never shared)**.

## Account Model

- **Personal-only:** A WodUp account contains personal fitness records, notes,
  and gym memberships. `account-connections` is configured with `max_shares=0`:
  each person connects only their own WodUp account. No sharing, no account
  picker, and no tool argument ever names a person or account.
- **State isolation:** Every person's sealed session (`session.bin`), budget and
  breaker state (`state.json`), and connection authority live under isolated
  per-person directories under `WODUP_STATE_DIR`. Sessions are encrypted with
  AES-256-GCM using `person_id` as AAD so files cannot be swapped across people.
- **Provider identity pinning:** On sign-in, `wodup_login` verifies the session
  against `currentUser { id email name }` and records the immutable WodUp user
  ID (`provider_user_id`).

## Authentication Boundaries

| Surface | Who authenticates | What `wodup-mcp` enforces |
|---|---|---|
| `/mcp` (HTTP) | Gateway / caller with `MCP_BEARER_TOKEN` (32+ chars) | Rejects missing/invalid bearer; derives person from `WODUP_TRUSTED_PERSON_HEADER` or `(WODUP_TRUSTED_ISSUER_HEADER, WODUP_TRUSTED_SUBJECT_HEADER)`. Ignores identity headers without valid bearer. Fails closed on missing/unknown person. |
| `/connections/*`, `/connect/*` | OIDC (`signin-window.oidc.BrowserAuth`, PKCE, required group e.g. `mcp-wodup`) | Only the authenticated owner may start a sign-in window or disconnect their own connection. CSRF-checked POST forms carrying revision. |
| `/health` | Anonymous | Liveness only (`200 OK`); makes no provider calls and reveals no account state. |

## Durable Disconnect Barrier

Disconnecting writes a durable `account-connections` barrier **before** clearing
`session.bin`. All reads check the barrier so a stale session file or late
callback cannot re-enable access after disconnect.
