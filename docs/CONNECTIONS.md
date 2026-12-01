# Hosted Connections (`signin-window`)

`wodup-mcp` uses `signin-window[oidc]>=0.17.1,<0.18` for human-only browser
sign-in:

```text
person's browser ──HTTPS──> wodup-mcp (/connections/, /connect/*)
                                │  private network + WODUP_LOGIN_TOKEN (32+ chars)
                                v
                         wodup-mcp-login (Xvfb + x11vnc + locked Google Chrome)
```

## Trust Model

The login host and its operator can observe what is typed inside the remote
browser window during sign-in. Serving code (`wodup_mcp`) never receives
passwords, never imports `wodup_login` or `patchright`, and only receives the
verified WodUp session cookies (`session_token`, etc.) and User-Agent after the
human finishes signing in.

## Hardening

- `Dockerfile.login` installs the managed Chrome policy via
  `python -m signin_window.browser install-policy`. `wodup_login.app` refuses to
  open windows if `policy_installed()` is false.
- Top-level navigation is locked to `https://www.wodup.com` (and subdomains).
  Optional SSO IdP hosts (`appleid.apple.com`, `facebook.com`) are disabled by
  default and opt-in via `WODUP_LOGIN_ALLOW_SSO=apple,facebook`.
- `wodup_login/window.py` never clicks, types, or fills any element (statically
  enforced by `tests/test_login_safety.py`).
- `PageText(service="WodUp", reconnect=True)` allows reloading the viewer page
  on mobile without losing an active sign-in attempt, with explicit Cancel.
