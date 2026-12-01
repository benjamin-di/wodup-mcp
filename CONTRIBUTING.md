# Contributing

## Development

```bash
make bootstrap
make check
```

All CI checks run offline against synthetic fixtures. Live tests (`-m live`) are
operator-run against your own WodUp account and never run in CI.

## Guidelines

- Keep `wodup_mcp.site` as the sole network module.
- Never add automated login, password entry, or captcha solving to `wodup_login`.
- Update the golden tool snapshot in `tests/test_surface.py` deliberately on any
  tool schema change.
- Never commit real athlete data, cookies, tokens, or gym names in tests or fixtures.
