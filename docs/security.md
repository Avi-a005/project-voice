# Security

## Reporting a vulnerability

Do not open a public issue. Email the maintainers (address to be published with the first
release) with steps to reproduce. We aim to acknowledge within 3 business days.

## Implemented controls

| Area | Control |
|---|---|
| Passwords | argon2id (library-recommended parameters, automatic rehash on login); 12-128 characters |
| Login | Generic error for unknown email or wrong password; constant work for unknown users; failures audited |
| Sessions | 256-bit random opaque tokens; only an HMAC-SHA256 digest is stored; `HttpOnly`, `Secure`, `SameSite=Lax`; revocable server-side; 7-day expiry |
| API keys | `pv_<env>_<prefix>_<secret>` with 238 bits of entropy; stored as keyed HMAC digest; prefix shown for identification; optional expiry; revocation takes effect immediately |
| Key derivation | Purpose-specific sub-keys derived from `SECRET_KEY`, so a session digest can never validate as an API key |
| Tenancy | One dependency resolves workspace + role for every request; non-members receive 404; API keys cannot address other workspaces |
| Privilege | Role hierarchy enforced server-side; API keys cannot hold `owner`, cannot create keys or manage members; last owner cannot be removed or demoted |
| CSRF | `SameSite=Lax` plus Origin allowlist on every cookie-authenticated state change and on login/register |
| Rate limiting | Redis sliding window: 10/min per IP on auth endpoints, 600/min per principal |
| Input | Pydantic validation, unknown fields rejected, 1 MiB body limit, trusted Host allowlist |
| Headers | `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, HSTS at the edge, `Cache-Control: no-store` on API responses |
| Logging | Structured JSON; secrets redacted by key name and by pattern (API keys, bearer tokens) before output |
| Audit | Registration, login (success and failure), logout, workspace, membership and API-key changes, written atomically with the change |
| Production guards | API refuses to start with a default/short secret, wildcard hosts, or insecure cookies; `/docs` and `/openapi.json` disabled |
| Containers | Non-root users, no secrets in images (`.dockerignore`), databases not exposed on host ports |
| Provider credentials | Envelope encryption: a fresh AES-256-GCM data key per credential, wrapped by a master key from `ENCRYPTION_KEYS`; the record's workspace, id and provider are authenticated data, so ciphertext moved to another row or workspace fails to decrypt. Only the last 4 characters (keys of 16+ characters) are stored in clear. Secrets are never returned by the API or written to logs or the audit trail |
| Key rotation | Master keys carry ids; prepend a new key to `ENCRYPTION_KEYS` and old records stay readable. Credential secrets are rotated from the dashboard |
| Outbound requests (SSRF) | Every provider request passes the egress policy: http/https only, no URL credentials; cloud metadata, link-local, multicast and reserved addresses always blocked; private networks only with `PROVIDER_ALLOW_PRIVATE_NETWORKS=true`; plain http only to private destinations; redirects never followed |
| Provider quota | Test, listing and preview calls are rate limited per workspace (`PROVIDER_OPS_PER_MINUTE`) |
| Voice calls | Single-use 60 s tokens (digest stored), Origin check on the WebSocket, per-workspace concurrency limit, maximum call length, provider URLs vetted before the call, `?token=` values redacted from logs |
| Agent tools | Arguments validated against the tool JSON Schema before execution; per-call deadline and 256 KB response cap; redirects never followed; URL placeholders only in the path and URL-encoded; platform-managed headers (Host, Cookie, Content-Length, ...) cannot be set; secret headers envelope-encrypted and never returned; private networks only with `TOOL_ALLOW_PRIVATE_NETWORKS`; per-workspace call limit; every call traced. See [tools.md](tools.md) |
| DNS rebinding | Provider, tool, MCP and OAuth requests connect to the exact address the egress policy approved (pinned transport, TLS verified against the real host name) |
| MCP sign-in | OAuth 2.1 authorization code with PKCE (S256) and `resource` binding; single-use 10-minute state bound to the admin who started it; tokens and client secrets encrypted, refreshed under a row lock, never returned |
| Local MCP servers | Only commands the operator lists in `MCP_STDIO_CONFIG`; minimal process environment; workspaces choose a name, never a command |
| Telephony | Every provider webhook verified before use: Twilio HMAC-SHA1 signature, Telnyx Ed25519 signature with a 5-minute window, Vonage HS256 JWT with body hash. Account and call ids in the URL scope what a webhook may touch; events for another call are refused. Call media WebSockets need single-use 3-minute tokens (digest stored) and reject browser origins. Phone calls share the voice line limit and maximum call length. See [telephony.md](telephony.md) |
| Outbound webhooks | HMAC-SHA256 signatures with a timestamp (replay window) on every delivery; secrets generated by the platform, shown once and envelope-encrypted; deliveries through the egress guard with DNS pinning, no redirects, 10 s timeout; private networks only with `WEBHOOK_ALLOW_PRIVATE_NETWORKS`; https required in production. See [webhooks.md](webhooks.md) |
| Idempotency | `Idempotency-Key` on call and conversation creation: one execution per key and workspace for 24 h (only a digest of the key is stored) |
| Telemetry | Off unless `OTEL_EXPORTER_OTLP_ENDPOINT` is set. Media WebSocket URLs (which hold tokens) and health probes are not traced; bodies, headers and SQL parameters are never recorded; log lines get trace ids only |
| Recordings | Off by default per agent; served only to workspace viewers and only from inside the recordings directory |

## Known limitations

* Redis outage: the rate limiter fails open (logged) to keep the API available; `/readyz` reports the outage.
* No email verification, password reset, MFA or SSO yet (Phase 11). Operators can disable sign-up.
* `SECRET_KEY` rotation invalidates all sessions and keys; there is no dual-key rotation yet.
* There is no command yet to re-encrypt existing credentials under a new master key; keep old
  keys in `ENCRYPTION_KEYS` until a re-wrap tool ships.
* Real-time voice services (pipecat) open their own connections to provider URLs. Those URLs
  are checked before the call starts, but the connections themselves are not pinned.
* Tool results are passed to the model as data. A tool that returns third-party text can still
  try to steer the model (prompt injection); keep agent rules explicit and enable only the
  tools an agent needs.
* Phone provider REST calls go through the pinned provider HTTP client, but the platform trusts the
  provider's audio stream content (as any phone line): callers can say anything to the agent.
* Content Security Policy is not yet set on the dashboard (planned with Phase 4, when media permissions are finalized).

## Planned controls

| Phase | Control |
|---|---|
| 5+ | Per-tool destination allowlists, confirmation before side-effecting tool calls |
| 11 | MFA, SSO (OIDC/SAML), session management UI, secret rotation |
