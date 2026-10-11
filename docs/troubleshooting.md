# Troubleshooting

## Development

**API requests take about 2 seconds each / readiness reports timeouts (Windows).**
`localhost` resolves to IPv6 `::1` first, while the dev containers listen on IPv4 only, so
each connection waits for a fallback. Defaults use `127.0.0.1`. If you set `DATABASE_URL` or
`REDIS_URL` yourself, use `127.0.0.1` as well.

**`corepack enable` fails with EPERM.** Node is installed in a directory your user cannot
write to. Install pnpm with `npm i -g pnpm` instead.

**`pnpm install` fails with ERR_PNPM_IGNORED_BUILDS.** pnpm blocks dependency build scripts
by default. Approved packages are listed under `allowBuilds` in `pnpm-workspace.yaml`; approve
new ones with `pnpm approve-builds <package>` after reviewing them.

**Tests exit with "Postgres unreachable".** Run `pnpm deps:up`. The suite uses the `pv_test`
database created by `infra/postgres/init-dev.sql`. If your dev volume predates that file,
create it once: `docker compose -f infra/compose.dev.yml exec postgres createdb -U pv pv_test`.

**403 `origin_not_allowed` on login or sign-up.** The browser origin must be listed in
`ALLOWED_ORIGINS`. In development that is `http://localhost:3000`; opening the dashboard at
`http://127.0.0.1:3000` is a different origin. Use `localhost` or add the origin.

**401 right after signing in, in development over plain HTTP in Safari.** Safari does not
store `Secure` cookies on `http://localhost`. Development already disables `Secure`; check
that `ENV` is not set to `production` in `apps/api/.env`.

**Smoke test waits forever.** It prompts for the API key when run interactively. Set
`PV_SMOKE_API_KEY` instead (or leave it empty for keyless servers when not in a terminal).

### End-to-end tests fail at sign-up with "Too many attempts"

The full Playwright suite creates more than 10 accounts a minute, which the sign-up/login rate
limit (10 per minute per IP) blocks. Start the development API for test runs with a higher
limit: `AUTH_RATE_LIMIT_PER_MINUTE=200 uv run uvicorn app.main:app --port 8000`.

## Providers

**Test fails with "Private network destinations are disabled".** The base URL resolves to a
private address. Set `PROVIDER_ALLOW_PRIVATE_NETWORKS=true` if that is intended.

**Test fails with "Plain http is only allowed for private network destinations".** Use
`https://` for servers reachable over the internet.

**500 `credential_unreadable`.** The credential was encrypted with a master key that is not in
`ENCRYPTION_KEYS` (e.g. the key was changed instead of prepended). Restore the old key id
and value in `ENCRYPTION_KEYS`, or delete the credential and add it again.

**Model list is empty for an OpenAI key in STT.** Only models with "whisper" or "transcribe"
in their id are shown for transcription.

## Agents

**The first reply takes several seconds.** The local model was unloaded (Ollama does this after
5 idle minutes). The platform warms the model when a conversation starts; if you type immediately,
the first reply still waits for loading. Subsequent replies are fast.

**Empty replies or a "reasoned silently" warning.** The model is a thinking model. Use an instruct
variant such as `qwen3:4b-instruct`. See [local-ai.md](local-ai.md).

**409 `reply_in_progress`.** A reply is still being generated for this conversation. Wait for it
or start a new conversation. A stuck lock expires after 2 minutes.

**The Docker deployment cannot reach Ollama.** Use base URL `http://host.docker.internal:11434/v1`
and set `PROVIDER_ALLOW_PRIVATE_NETWORKS=true`.

## Voice calls

**The agent answers something unrelated, or the first turn is slow.** Speech-to-text took longer
than pipecat waits for a transcript (5 s), usually because a model was loading or the GPU was busy.
The platform warms self-hosted models at call start; give the first call a few seconds. Programs
that use the GPU heavily (games, video encoding) slow transcription dramatically.

**The agent keeps interrupting itself.** Its own voice reaches the microphone. Use headphones, or
turn off "Let callers interrupt" for the agent.

**"Microphone access was blocked".** Allow the microphone for the site in the browser settings.
Browsers only allow microphones on `https://` pages or `localhost`.

**Voice works in development but not in Docker.** Provider base URLs must use container names
(`http://speaches:8000/v1`, `http://kokoro:8880/v1`) or `http://host.docker.internal:11434/v1`
for Ollama on the host, and `PROVIDER_ALLOW_PRIVATE_NETWORKS=true`.

## Docker deployment

**`required variable SECRET_KEY is missing a value`.** Create `.env` (`pnpm setup:secrets`).

**API container restarts with "SECRET_KEY must be changed" or "ENCRYPTION_KEYS is required".**
Run `pnpm setup:secrets`; it fills in missing or placeholder secrets without changing others.

**Browser warns about the certificate on https://localhost.** Caddy issues local certificates
from its own CA. Trust it with `docker compose exec caddy caddy trust`, or accept the warning
for local testing. Real domains receive publicly trusted certificates automatically.

**Ports 80/443 already in use.** Stop the other web server, or remove the `caddy` service and
use your own reverse proxy (see deployment.md).

**Readiness is 503.** `docker compose logs api` shows which dependency is failing. Check
`docker compose ps` for unhealthy `postgres` or `redis`.

**The `backup` service is unhealthy.** Its last backup failed: `docker compose logs backup`
shows why, and `docker compose exec backup backup list` the last result. Run
`docker compose exec backup backup now` after fixing it.

**Restore says "other connection(s) to the database".** Stop the app first:
`docker compose stop api web`, restore, then `docker compose start api web`.

**"sorry, too many clients already" in the API logs after adding containers.** The containers
together may open more database connections than Postgres allows. Raise
`POSTGRES_MAX_CONNECTIONS` or lower `WEB_CONCURRENCY` / `DB_POOL_SIZE`
(see [deployment.md](deployment.md#scaling-out)).

**Recordings fail with "storage_unavailable".** The S3 store cannot be reached or refused the
request: check `S3_ENDPOINT`, the keys, `S3_PATH_STYLE` (true for MinIO/RustFS) and the clock
(signatures are time-bound).

## Tools

**A tool test says "Blocked" / `egress_blocked`.** The tool URL resolves to a private,
loopback or metadata address. Internal APIs need `TOOL_ALLOW_PRIVATE_NETWORKS=true` (it is on by
default only in development). Cloud metadata and link-local addresses are always blocked.
Inside Docker, a service on your computer is `host.docker.internal`, not `localhost`.

**MCP discovery fails with "HTTP 421".** The MCP server rejects the `Host` header (its DNS
rebinding protection). Add the host name you use in the URL to the server's allowed hosts.

**MCP discovery fails with "HTTP 401/403".** Add the server's token as a secret header,
usually `Authorization: Bearer ...`.

**The model never calls the tool.** Make the tool description say when to use it, attach the
tool on the agent's Tools tab and save. Small local models call tools less reliably:
`qwen3:4b-instruct` and `llama3.1:8b` support tool calling in Ollama; check the reply metrics
for `tools`. Tool status `invalid_arguments` means the model sent arguments that do not match
the schema; clearer parameter descriptions help.

**End-to-end tests time out on the dev server.** Specs run one at a time (`workers: 1`); the
dev server compiles each page on first visit, so the first run is slower than later runs.

**MCP sign-in fails with "does not support automatic registration".** Register an app with the
MCP server's identity provider using the redirect URI from the message, then enter the client ID
(and secret, if issued) under **Use my own OAuth app**.

**MCP sign-in returns "This sign-in link expired or was already used".** Links are single-use
and last 10 minutes; press **Sign in** again. The admin who started the sign-in must finish it
in the same browser.

**The sign-in redirect lands on the wrong address.** Set `PUBLIC_URL` to the address you open
the dashboard with (for example `https://voice.example.com`).

**"The local MCP server ... is not configured".** The tool references a name that is no longer
in `MCP_STDIO_CONFIG`. Restore the entry or pick another server.

## Sign-in and accounts

| Symptom | Fix |
|---|---|
| Invitations and password resets send no email; **Forgot password?** is missing | Set up `SMTP_HOST` ([deployment.md](deployment.md#email)). Invitation links can still be copied from the invite dialog |
| "This invitation is for <email>. Sign in with that account." | Sign in with the invited address, or ask for a new invitation |
| "This workspace requires two-factor sign-in" | Turn it on under **Account → Two-factor sign-in**, then sign out and in again |
| Lost the authenticator app | Sign in with a recovery code instead of a code, then turn two-factor off and on again |
| The single sign-on button is missing | `OIDC_ISSUER`, `OIDC_CLIENT_ID` and `OIDC_CLIENT_SECRET` must all be set; restart the API |
| Single sign-on: "provider has not verified your email" | The provider does not send `email_verified` (Entra ID): set `OIDC_REQUIRE_VERIFIED_EMAIL=false` and limit `OIDC_ALLOWED_DOMAINS` |
| Single sign-on: redirect URI mismatch at the provider | Register exactly `https://YOUR-DOMAIN/api/v1/auth/sso/callback` (`PUBLIC_URL` decides the domain) |
| "Too many requests" on the Account page | Password and code checks are limited to 10 a minute per user; wait a minute |
| The dashboard works on this PC but not from another device | See [development.md](development.md#other-devices-on-your-network) |

## Knowledge bases

**Searches take seconds and replies are slow with Ollama.** The embedding model and the chat
model do not fit on the GPU together, so Ollama swaps them every turn. Run the embedding model
on the CPU (`qwen3-embedding-cpu`, see [knowledge.md](knowledge.md#free-local-setup-ollama)).

**A scan or image fails with "OCR is not available on this server".** Install Tesseract where
the API runs (the Docker image has it; for development see
[development.md](development.md#ocr)). Text in other languages needs `OCR_LANGUAGES` and the
language's data package.

**A scheduled web page shows "Re-import failed".** The site could not be fetched at the last
check; the previous passages stay in use and the next check follows the schedule.

**A document stays in Indexing.** The worker runs inside the API; check the API logs. Documents
stuck after a crash are picked up again after 10 minutes.

**"The embedding size changed".** The model behind the base now returns vectors of another
size. Use **Re-index all** after switching models.

**The agent answers without the facts.** Check **Try a question** on the knowledge base: if the
right passage is not near the top, use headings in the document or smaller passages. With
**Let the model decide**, small models may not search; use **Look up before every reply**.

## Phone calls

| Symptom | Fix |
|---|---|
| Phone page warns that providers cannot reach the address | Set `TELEPHONY_PUBLIC_URL` (or `DOMAIN`) to a public https address; on a PC use a tunnel ([telephony.md](telephony.md#1-a-public-https-address)) |
| Provider webhooks get 403 | The signature does not match: `TELEPHONY_PUBLIC_URL` must equal the address configured at the provider, including `/api`; for Telnyx check the public key and the clock |
| Callers hear "this number is not taking calls" | Choose an answering agent for the number and make sure it has speech-to-text, model and voice providers; the failed call shows the reason |
| Calls end as failed with "No status from the phone provider" | The provider cannot reach the events URL (tunnel down or wrong URL) |
| A campaign paused by itself | The reason is shown on the campaign page; fix it and press Resume |

More in [telephony.md](telephony.md#troubleshooting).

## Analytics and telemetry

| Symptom | Fix |
|---|---|
| "This workspace reached its monthly limit" | The workspace has a hard monthly limit; an admin can raise it in **Analytics → Monthly limits** |
| Analytics shows "No price" or "Some usage has no price yet" | Set prices on the Providers page (dollar button); use 0 for free or self-hosted services |
| Speech-to-text or embedding amounts are marked *Estimated* | The provider did not report usage; the platform measured caller speech or estimated tokens from text length |
| Nothing arrives in Grafana | Set `OTEL_EXPORTER_OTLP_ENDPOINT` (inside Docker `http://otel-lgtm:4318`), start the `observability` profile and restart the API; metrics are exported every 15 s |
| Voice replies got slower after starting Grafana | The Grafana bundle uses CPU; on a small machine with CPU voice models run it only when needed |

## Webhooks and SDKs

| Symptom | Fix |
|---|---|
| Deliveries fail with "Blocked: ..." | The URL points at a private or internal address; use a public URL, or set `WEBHOOK_ALLOW_PRIVATE_NETWORKS=true` for internal receivers |
| Your server rejects every signature | Verify against the raw request body (not re-serialized JSON) and the secret shown when the webhook was created or last rotated; check your server clock (5-minute window) |
| The same event arrives twice | Deliveries are retried until your endpoint answers 2xx within 10 s; store processed event ids |
| An endpoint shows "Turned off automatically" | Every delivery failed for `WEBHOOK_AUTO_DISABLE_DAYS` days; fix the receiver and turn the endpoint on again |
| Events of some agents never arrive | The endpoint is limited to chosen agents; check **Agents** in the endpoint dialog |
| SDK raises `AuthenticationError` / 401 `invalid_api_key` | The key was revoked or expired, or belongs to another deployment; `base_url` must include `/api` behind the proxy |
| CI says generated SDK code is stale | Run `pnpm gen:api` and `pnpm --filter @project-voice/sdk gen` and commit the result |
