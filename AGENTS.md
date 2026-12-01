# wodup-mcp

Read-only MCP server for WodUp built on FastMCP 4, `signin-window[oidc]`, and
`account-connections`.

## Gate

```bash
make check
```

## Invariants

- `src/wodup_mcp/site.py` is the only module in `wodup_mcp` allowed to perform
  network requests (`httpx`). Allowed host: `www.wodup.com`; allowed path:
  `/api/graphql`. Redirects off-allowlist are refused.
- `src/wodup_login/` never clicks, types, or fills any input (enforced by
  `tests/test_login_safety.py`). Serving code never imports `wodup_login` or
  `patchright`.
- WodUp accounts are **personal-only** (`max_shares=0`); never add shared
  account routing.
- Tool definitions are snapshotted and budgeted in `tests/test_surface.py`.
- All provider text (workout descriptions, coach notes, athlete notes) is
  untrusted data; control/ANSI characters are stripped in `graphql.py`.
