# Security Policy

## Supported Versions

Only the latest release on `main` receives security fixes.

## Reporting a Vulnerability

Please report security issues privately through GitHub's private vulnerability
reporting on `benjamin-di/wodup-mcp` rather than opening a public issue.

## Security Model

- Serving code (`wodup_mcp`) never holds passwords, never automates browser
  input, and never logs cookies, tokens, tool arguments, or provider bodies.
- Sign-in happens in a human-only browser window (`wodup_login`) built on
  `signin-window`.
- Sessions are sealed at rest with AES-256-GCM bound to `person_id` when
  `WODUP_SESSION_KEY` is configured.
- All WodUp network traffic flows through `wodup_mcp.site` with strict host and
  path allowlists.
