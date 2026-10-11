# Security

## Reporting a vulnerability

Do not open a public issue. Email the maintainers (address to be published with the first
release) with steps to reproduce. We aim to acknowledge within 3 business days.

## Implemented controls

| Area | Control |
|---|---|
| Passwords | argon2id (library-recommended parameters, automatic rehash on login); 12-128 characters |
| Login | Generic error for unknown email or wrong password; constant work for unknown users; failures audited |
| Two-factor sign-in | TOTP (RFC 6238, 30 s steps, ±1 step); secrets envelope-encrypted; a code cannot be reused (last accepted step stored); 10 single-use recovery codes stored as keyed digests; 5 wrong codes end the sign-in attempt (a short-lived challenge in Redis, not a session); workspaces can require it. See [accounts.md](accounts.md) |
| Password reset | Single-use 1-hour token (only a keyed digest is stored in Redis); same answer whether or not the email exists; a reset signs out every other session |
| Invitations | 256-bit single-use links, stored as keyed digests, limited to the invited email and to `INVITATION_TTL_DAYS`; resending replaces the link |
| Single sign-on | OpenID Connect authorization code with PKCE; one-time `state` bound to a browser cookie; `nonce`; ID token signature checked against the provider's keys (refetched on unknown key ids), issuer, audience and expiry verified; https issuers required in production; accounts linked by provider user id, or once by a verified email; optional email-domain allowlist |
| Account changes | Password and two-factor changes need the current password or a code, limited to 10 attempts a minute per user, so a stolen session cannot be used to guess them |
| Redirects | `?next=` targets after sign-in must be same-site paths: other hosts, `//`, backslashes and control characters are refused (in the dashboard and in the API) |
| Sessions | 256-bit random opaque tokens; only an HMAC-SHA256 digest is stored; `HttpOnly`, `Secure`, `SameSite=Lax`; revocable server-side; 7-day expiry |
| API keys | `pv_<env>_<prefix>_<secret>` with 238 bits of entropy; stored as keyed HMAC digest; prefix shown for identification; optional expiry; revocation takes effect immediately |
| Key derivation | Purpose-specific sub-keys derived from `SECRET_KEY`, so a session digest can never validate as an API key |
| Tenancy | One dependency resolves workspace + role for every request; non-members receive 404; API keys cannot address other workspaces |
| Privilege | Role hierarchy enforced server-side; API keys cannot hold `owner`, cannot create keys or manage members; last owner cannot be removed or demoted |
| CSRF | `SameSite=Lax` plus Origin allowlist on every cookie-authenticated state change and on login/register |
| Rate limiting | Redis sliding window: 10/min per IP on auth endpoints, 600/min per principal |
| Input | Pydantic validation, unknown fields rejected, 1 MiB body limit, trusted Host allowlist |
| Headers | `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, HSTS at the edge, `Cache-Control: no-store` on API responses |
| Content Security Policy | Every dashboard page: scripts only with a fresh per-request nonce (`strict-dynamic`, no `unsafe-inline` scripts; `unsafe-eval` in development only), connections only to the same site and its voice WebSocket, no plugins, no framing (`frame-ancestors 'none'`), forms and `<base>` limited to the site, `upgrade-insecure-requests` over HTTPS. Inline styles are allowed (component styling). Checked by an end-to-end test against the production build |
| Logging | Structured JSON; secrets redacted by key name and by pattern (API keys, bearer tokens) before output |
| Audit | Registration, login (success and failure), logout, password and two-factor changes, invitations, single sign-on links, workspace, membership, API-key and settings changes, written atomically with the change |
| Production guards | API refuses to start with a default/short secret, wildcard hosts, or insecure cookies; `/docs` and `/openapi.json` disabled |
| Containers | Non-root users, no secrets in images (`.dockerignore`), databases not exposed on host ports |
| Provider credentials | Envelope encryption: a fresh AES-256-GCM data key per credential, wrapped by a master key from `ENCRYPTION_KEYS`; the record's workspace, id and provider are authenticated data, so ciphertext moved to another row or workspace fails to decrypt. Only the last 4 characters (keys of 16+ characters) are stored in clear. Secrets are never returned by the API or written to logs or the audit trail |
| Key rotation | Master keys carry ids; prepend a new key to `ENCRYPTION_KEYS` and old records stay readable; `python -m app.rotate_keys` re-encrypts provider credentials, tool secrets, webhook signing secrets and two-factor secrets with the new key, after which the old key can be removed. See [deployment.md](deployment.md#rotating-the-encryption-key) |
| Outbound requests (SSRF) | Every provider request passes the egress policy: http/https only, no URL credentials; cloud metadata, link-local, multicast and reserved addresses always blocked; private networks only with `PROVIDER_ALLOW_PRIVATE_NETWORKS=true`; plain http only to private destinations; redirects never followed |
| Provider quota | Test, listing and preview calls are rate limited per workspace (`PROVIDER_OPS_PER_MINUTE`) |
| Voice calls | Single-use 60 s tokens (digest stored), Origin check on the WebSocket, per-workspace concurrency limit, maximum call length, provider URLs vetted before the call, `?token=` values redacted from logs |
| Agent tools | Optional caller confirmation enforced by the platform (a later caller turn and the same arguments are required, so the model cannot agree on its own); optional per-workspace destination allowlist; arguments validated against the tool JSON Schema before execution; per-call deadline and 256 KB response cap; redirects never followed; URL placeholders only in the path and URL-encoded; platform-managed headers (Host, Cookie, Content-Length, ...) cannot be set; secret headers envelope-encrypted and never returned; private networks only with `TOOL_ALLOW_PRIVATE_NETWORKS`; per-workspace call limit; every call traced. See [tools.md](tools.md) |
| DNS rebinding | Provider, tool, MCP and OAuth requests connect to the exact address the egress policy approved (pinned transport, TLS verified against the real host name) |
| MCP sign-in | OAuth 2.1 authorization code with PKCE (S256) and `resource` binding; single-use 10-minute state bound to the admin who started it; tokens and client secrets encrypted, refreshed under a row lock, never returned |
| Local MCP servers | Only commands the operator lists in `MCP_STDIO_CONFIG`; minimal process environment; workspaces choose a name, never a command |
| Telephony | Every provider webhook verified before use: Twilio HMAC-SHA1 signature, Telnyx Ed25519 signature with a 5-minute window, Vonage HS256 JWT with body hash. Account and call ids in the URL scope what a webhook may touch; events for another call are refused. Call media WebSockets need single-use 3-minute tokens (digest stored) and reject browser origins. Phone calls share the voice line limit and maximum call length. See [telephony.md](telephony.md) |
| Outbound webhooks | HMAC-SHA256 signatures with a timestamp (replay window) on every delivery; secrets generated by the platform, shown once and envelope-encrypted; deliveries through the egress guard with DNS pinning, no redirects, 10 s timeout; private networks only with `WEBHOOK_ALLOW_PRIVATE_NETWORKS`; https required in production. See [webhooks.md](webhooks.md) |
| Idempotency | `Idempotency-Key` on call and conversation creation: one execution per key and workspace for 24 h (only a digest of the key is stored) |
| Telemetry | Off unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set. Media WebSocket URLs (which hold tokens) and health probes are not traced; bodies, headers and SQL parameters are never recorded; log lines get trace ids only |
| Recordings | Off by default per agent; served only to workspace viewers and only from inside the recordings directory or the private bucket (streamed through the API, never public links); deleted with their workspace |
| Usage export | CSV cells starting with `=`, `+`, `-`, `@`, tab or carriage return are prefixed with `'` (spreadsheet formula injection) |
| Backups | Daily database dumps verified after writing; secrets inside stay encrypted, so a leaked dump is useless without `ENCRYPTION_KEYS` |

## Known limitations

* Redis outage: the rate limiter fails open (logged) to keep the API available; `/readyz` reports the outage.
* Self-service sign-up does not verify email addresses. Use invitations and `ALLOW_SIGNUP=false`
  (or single sign-on) for team instances.
* `SECRET_KEY` rotation invalidates all sessions and API keys; there is no dual-key rotation for it.
* Real-time voice services (pipecat) open their own connections to provider URLs. Those URLs
  are checked before the call starts, but the connections themselves are not pinned.
* Tool results are passed to the model as data. A tool that returns third-party text can still
  try to steer the model (prompt injection); keep agent rules explicit, enable only the tools an
  agent needs, and require confirmation for tools that change things.
* Phone provider REST calls go through the pinned provider HTTP client, but the platform trusts the
  provider's audio stream content (as any phone line): callers can say anything to the agent.
* The Content Security Policy allows inline styles (`style-src 'unsafe-inline'`), which the
  component library and the workflow canvas need. Scripts are strictly nonce-based.

## Security review (October 2026)

Done before declaring the platform production-ready (Phase 11):

| Check | Result |
|---|---|
| Python dependencies (`pip-audit`, 117 production packages) | No known vulnerabilities |
| Node dependencies (`pnpm audit --prod`, 225 production packages) | No known vulnerabilities. Development only: `braces` 3.0.3 (used by the ESLint config) has a denial-of-service advisory with no fixed version; it only reads the project's own lint patterns |
| Static analysis (ruff security rules, mypy strict) | Clean; the three suppressed findings are constant labels, not secrets |
| Containers | API and dashboard run as an unprivileged user (uid 10001); Postgres and Redis are not published on host ports |
| Manual review of sign-in, invitations, password reset, two-factor and single sign-on | Two issues found and fixed: (1) **open redirect** after sign-in: the dashboard accepted `?next=/%09/evil.example`, which browsers turn into `//evil.example`; control characters and backslashes are now refused (dashboard and API). (2) The Account page's password and two-factor checks had only the general API limit (600/min); they now have a per-user limit of 10/min |
| Load test ([load-testing.md](load-testing.md)) | Found and fixed: streamed replies, recording downloads and voice previews held a database connection for their whole length, and three API containers could exceed Postgres' connection limit. Under 150 simultaneous users this caused errors; after the fixes there were none |

Run the dependency checks again before each release:

```bash
cd apps/api && uv export --frozen --no-dev --no-hashes > /tmp/req.txt && uvx pip-audit -r /tmp/req.txt
pnpm audit --prod
```
