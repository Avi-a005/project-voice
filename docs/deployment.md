# Deployment

Project Voice ships as a Docker Compose stack: Caddy (TLS and load balancing), the dashboard,
the API, a one-shot migration job, Postgres (with pgvector), Redis and a backup service.
Optional profiles add free local speech services, object storage and monitoring.

## Requirements

* A Linux host with Docker Engine 24+ and Compose v2. 4 vCPU and 8 GB RAM run the platform with
  room for a few dozen simultaneous conversations (see [load-testing.md](load-testing.md));
  local speech or language models need more (see [local-ai.md](local-ai.md)).
* For a public domain: DNS `A`/`AAAA` record pointing at the host, ports 80 and 443 open.

## Install

```bash
git clone <your fork> project-voice && cd project-voice
pnpm setup:secrets          # or: cp .env.example .env and fill in secrets yourself
$EDITOR .env                # set DOMAIN=voice.example.com
docker compose up -d --build --wait
```

Without Node on the host, generate secrets with `openssl rand -base64 48` and copy
`.env.example` to `.env` manually.

Open `https://$DOMAIN` and create the first account; it becomes the owner of its workspace.
Invite your team from **Settings → Members** (set up email first, below), then set
`ALLOW_SIGNUP=false` and run `docker compose up -d` again. Invited people can still join.

## Environment variables (`.env`)

Every variable is listed with an explanation in `.env.example`.

### Required

| Variable | Description |
|---|---|
| `DOMAIN` | Public hostname. `localhost` uses Caddy's internal CA (browser shows a warning until trusted) |
| `SECRET_KEY` | Root secret, 32+ characters. Rotating it signs everyone out and invalidates all API keys |
| `POSTGRES_PASSWORD` | Database password |
| `ENCRYPTION_KEYS` | Master key(s) for stored secrets, `kid:base64(32 bytes)`; first is active. **Back it up**: without it, stored credentials cannot be decrypted |

### Sign-in and email

| Variable | Default | Description |
|---|---|---|
| `ALLOW_SIGNUP` | true | Self-service sign-up. The very first account can always be created; invited people can always join |
| `PASSWORD_LOGIN` | true | Email + password sign-in. `false` allows single sign-on only (needs `OIDC_ISSUER`) |
| `INVITATION_TTL_DAYS` | 7 | How long an invitation link works |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM` | off | Outgoing email; see [Email](#email) |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` | off | Single sign-on; see [accounts.md](accounts.md#single-sign-on) |
| `OIDC_DISPLAY_NAME`, `OIDC_ALLOWED_DOMAINS`, `OIDC_ALLOW_SIGNUP`, `OIDC_REQUIRE_VERIFIED_EMAIL` | | Single sign-on options |

### Limits and network access

| Variable | Default | Description |
|---|---|---|
| `CHAT_MESSAGES_PER_MINUTE` | 60 | Conversation messages per minute per workspace |
| `VOICE_SESSIONS_PER_WORKSPACE` | 3 | Simultaneous voice and phone calls per workspace |
| `TOOL_CALLS_PER_MINUTE` | 120 | Tool calls per workspace per minute |
| `KNOWLEDGE_MAX_UPLOAD_BYTES` | 10 MB | Largest knowledge base file upload |
| `OCR_LANGUAGES` | `eng` | Languages for reading scans ([knowledge.md](knowledge.md#ocr-scanned-pdfs-and-images)) |
| `PROVIDER_ALLOW_PRIVATE_NETWORKS` | false | Allow provider base URLs on private networks, e.g. `http://host.docker.internal:11434/v1` |
| `TOOL_ALLOW_PRIVATE_NETWORKS` | false | Allow agent tools and MCP servers on private networks (internal APIs) |
| `WEBHOOK_ALLOW_PRIVATE_NETWORKS` | false | Allow webhook URLs on private networks |
| `WEBHOOK_AUTO_DISABLE_DAYS` | 3 | Turn off webhooks that failed for this many days (0 = never) |
| `MCP_STDIO_CONFIG` | | JSON file of local MCP servers ([tools.md](tools.md#local-stdio-mcp-servers)) |

### URLs, storage and operations

| Variable | Default | Description |
|---|---|---|
| `PUBLIC_URL` | `https://DOMAIN` | Public dashboard URL (links in emails, sign-in redirects) |
| `TELEPHONY_PUBLIC_URL` | `PUBLIC_URL/api` | Public https URL phone providers call ([telephony.md](telephony.md#1-a-public-https-address)) |
| `RECORDINGS_STORAGE` | `local` | `local` (the `recordings` volume) or `s3`; see [below](#call-recordings-in-object-storage) |
| `S3_ENDPOINT`, `S3_REGION`, `S3_BUCKET`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `S3_PREFIX`, `S3_PATH_STYLE` | | Object storage for recordings |
| `BACKUP_TIME`, `BACKUP_KEEP_DAYS`, `BACKUP_RECORDINGS` | 03:00, 14, true | [Backups](#backups) |
| `WEB_CONCURRENCY` | 2 | API processes per container ([Scaling out](#scaling-out)) |
| `POSTGRES_MAX_CONNECTIONS`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW` | 200, 10, 10 | Database connections ([Scaling out](#scaling-out)) |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | off | Traces and metrics over OTLP/HTTP ([observability.md](observability.md)) |
| `LOG_LEVEL` | INFO | API log level. Logs are JSON on stdout |

The API refuses to start in production with a default or short `SECRET_KEY`, wildcard trusted
hosts, insecure cookies, an `http://` single sign-on issuer, or incomplete S3 settings.

## Operations

| Task | Command |
|---|---|
| Status | `docker compose ps` (the backup service shows *unhealthy* when its last backup failed) |
| Logs | `docker compose logs -f api` |
| Upgrade | `git pull && pnpm setup:secrets && docker compose up -d --build --wait` (adds newly required secrets without changing existing ones; migrations run automatically) |
| Stop | `docker compose down` (data is kept in named volumes) |
| Back up now | `docker compose exec backup backup now` |

Health endpoints: `GET /api/healthz` (process up) and `GET /api/readyz` (database and Redis
reachable, returns 503 otherwise).

## Backups

The `backup` service backs up the database every day at `BACKUP_TIME` (UTC, default 03:00) and,
with `BACKUP_RECORDINGS=true`, archives the local call recordings. It also takes one backup
when it first starts. Backups are kept for `BACKUP_KEEP_DAYS` days (default 14) in the
`backups` volume; old ones are removed only after a new backup succeeded. Every new database
dump is read back before it is kept.

```bash
docker compose exec backup backup list                  # backups and the last result
docker compose exec backup backup now                   # take one now
docker compose exec backup backup verify 20261011-030000
docker compose cp backup:/backups ./offsite-backups     # copy them off the server
```

**Keep copies somewhere else** (another machine or cloud storage), and keep `.env` (above all
`ENCRYPTION_KEYS` and `SECRET_KEY`) separately and safely: the dumps contain provider keys and
other secrets only in encrypted form, and cannot be used without the matching keys.

### Restore

```bash
docker compose stop api web                             # nobody may be using the database
docker compose exec backup backup restore 20261011-030000
docker compose start api web
```

Restore replaces the whole database (and the recordings, if the backup has them) with the
backup's content, in one transaction: if it fails, nothing changes. It refuses to run while
other connections are open; `--force` overrides that. Use the same `.env` as when the backup
was taken. To restore on a new server, copy the backup files into the `backups` volume first
(`docker compose cp ./offsite-backups/. backup:/backups`).

Recordings in object storage (`RECORDINGS_STORAGE=s3`) are not part of these backups; use the
storage provider's versioning or replication.

## Scaling out

The API is stateless (state lives in Postgres and Redis), and every background worker
(indexing, campaign dialer, webhooks, budget alerts) claims its work with
`FOR UPDATE SKIP LOCKED`, so any number of API processes can run side by side.

* **More processes per container**: `WEB_CONCURRENCY` (default 2).
* **More containers**: `docker compose up -d --scale api=3`. Caddy finds every API container
  through Docker's DNS every 5 seconds, sends new requests and voice calls to the least busy
  one, skips a container that fails for 30 seconds, and retries a request on another container
  for up to 5 seconds when one cannot be reached. `docker compose up -d` without `--scale`
  goes back to one container.
* **Database connections**: each API process keeps up to `DB_POOL_SIZE + DB_MAX_OVERFLOW`
  (20) connections. Keep *containers × `WEB_CONCURRENCY` × 20* below `POSTGRES_MAX_CONNECTIONS`
  (default 200, which fits 4 containers with 2 processes). Changing `POSTGRES_MAX_CONNECTIONS`
  restarts Postgres.
* **Voice calls** stay on the container that accepted them for their whole length. A worker
  that stops answering is restarted after 30 seconds, which ends the calls on it.

Measured on one laptop: one API container served 50 simultaneous users with replies starting
in 183 ms (95th percentile); with 150 users, three containers handled 48% more requests than
one and kept the typical reply start at 169 ms instead of 1.5 s. Details and how to measure
your own server: [load-testing.md](load-testing.md).

On several hosts, run the API containers behind any load balancer that supports WebSockets,
with Postgres, Redis and (for recordings) S3 shared by all of them.

## Email

Invitations, password resets, budget alerts and webhook warnings are sent by email when
`SMTP_HOST` is set:

```bash
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_SECURITY=starttls        # starttls (587), ssl (465) or none (local relays only)
SMTP_USERNAME=apikey
SMTP_PASSWORD=...
SMTP_FROM=Project Voice <no-reply@example.com>
```

Any SMTP service works (your mail server, Amazon SES, Postmark, Mailgun, Brevo, ...). Without
email, invitation links can still be copied from **Settings → Members** and shared by hand,
and password resets are not available (an admin can invite the person again).

## Call recordings in object storage

By default recordings are files in the `recordings` volume. To keep them in S3-compatible
object storage instead (AWS S3, Cloudflare R2, Backblaze B2, Wasabi, MinIO, Ceph):

```bash
RECORDINGS_STORAGE=s3
S3_ENDPOINT=https://s3.eu-west-1.amazonaws.com
S3_REGION=eu-west-1
S3_BUCKET=voice-recordings
S3_ACCESS_KEY_ID=...
S3_SECRET_ACCESS_KEY=...
S3_PATH_STYLE=false           # true for MinIO/RustFS and most self-hosted stores
```

The bucket is created on start if it does not exist. Recordings are written and read with
AWS Signature Version 4, streamed to the browser through the API (the bucket stays private),
and deleted with their workspace.

**Self-hosted store**: `docker compose --profile storage up -d` starts RustFS (S3-compatible)
in the stack. Set `RECORDINGS_STORAGE=s3`, `S3_ENDPOINT=http://rustfs:9000`,
`S3_BUCKET=recordings`, `S3_PATH_STYLE=true` and choose `S3_ACCESS_KEY_ID` /
`S3_SECRET_ACCESS_KEY` (RustFS uses the same values). Its console is at
`http://127.0.0.1:9001`. Add `--profile storage` to later `up` commands.

Existing recordings stay in the volume when you switch; they are not moved.

## Rotating the encryption key

Stored secrets (provider keys, tool secrets, webhook signing secrets, two-factor secrets) are
encrypted with the first key in `ENCRYPTION_KEYS`.

1. Generate a key: `node -e "console.log('k2:'+require('crypto').randomBytes(32).toString('base64'))"`.
2. Put it first: `ENCRYPTION_KEYS=k2:NEW,k1:OLD`, then `docker compose up -d`.
3. Re-encrypt everything with the new key:

   ```bash
   docker compose exec api python -m app.rotate_keys --check   # what still uses older keys
   docker compose exec api python -m app.rotate_keys           # re-encrypt
   ```

   It works in batches, can be stopped and run again, and reports secrets it could not decrypt
   (they are left unchanged).
4. When `--check` reports 0 everywhere, remove the old key: `ENCRYPTION_KEYS=k2:NEW`, then
   `docker compose up -d`.

## Voice calls

The WebSocket goes through Caddy like the rest of the API; no extra ports are needed. For GPU
speech-to-text add `-f compose.gpu.yaml` to every compose command. See [voice.md](voice.md).

## Phone calls

Phone providers reach the API through Caddy too (`https://DOMAIN/api/v1/telephony/...`, plain
HTTPS and WebSockets), so no extra ports are needed. They need a public address: set `DOMAIN`
on a server, or run a tunnel and set `TELEPHONY_PUBLIC_URL`. See [telephony.md](telephony.md).

## Self-hosted models on the same host

See [local-ai.md](local-ai.md) for the full free, local setup (Ollama, Kokoro, speaches).

Add your model server to `compose.yaml` (or an override file) on the same network, set
`PROVIDER_ALLOW_PRIVATE_NETWORKS=true`, and add an "OpenAI-compatible LLM" provider with base
URL `http://<service>:<port>/v1`. Cloud metadata addresses stay blocked regardless.

## Behind an existing reverse proxy

Remove the `caddy` service, publish `web:3000` and `api:8000` to your proxy, route `/api/*`
to the API with the prefix stripped, allow WebSockets, and forward
`X-Forwarded-For`/`X-Forwarded-Proto`. Keep `ALLOWED_ORIGINS=https://your-domain` and
`TRUSTED_HOSTS=your-domain,...` in sync with the public URL.

## Not built yet

Kubernetes manifests and a separate service for voice calls (voice calls run in the API
containers and scale with them).
