# Deployment

Project Voice ships as a Docker Compose stack: Caddy (TLS), web, API, a one-shot migration
job, Postgres and Redis.

## Requirements

* A Linux host with Docker Engine 24+ and Compose v2 (2 vCPU / 4 GB RAM is plenty for Phase 1).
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
After onboarding your team, set `ALLOW_SIGNUP=false` and run `docker compose up -d` again.

## Environment variables (`.env`)

| Variable | Required | Description |
|---|---|---|
| `DOMAIN` | yes | Public hostname. `localhost` uses Caddy's internal CA (browser shows a warning until trusted) |
| `SECRET_KEY` | yes | Root secret, 32+ characters. Rotating it signs everyone out and invalidates all API keys |
| `POSTGRES_PASSWORD` | yes | Database password |
| `ENCRYPTION_KEYS` | yes | Master key(s) for stored provider credentials, `kid:base64(32 bytes)`; first is active. **Back it up**: without it, stored credentials cannot be decrypted |
| `CHAT_MESSAGES_PER_MINUTE` | no (60) | Conversation messages per minute per workspace |
| `VOICE_SESSIONS_PER_WORKSPACE` | no (3) | Concurrent voice calls per workspace |
| `PROVIDER_ALLOW_PRIVATE_NETWORKS` | no (false) | Allow provider base URLs on private networks, e.g. `http://ollama:11434/v1` on the same Docker network |
| `TOOL_ALLOW_PRIVATE_NETWORKS` | no (false) | Allow agent tools and MCP servers on private networks (internal APIs). Keep off unless the tools must reach internal services |
| `TOOL_CALLS_PER_MINUTE` | no (120) | Tool calls per workspace per minute |
| `MCP_STDIO_CONFIG` | no | Path (inside the API container) to a JSON file of local MCP servers workspaces may use; see [tools.md](tools.md#local-stdio-mcp-servers). Mount the file and install the commands in the API image |
| `KNOWLEDGE_MAX_UPLOAD_BYTES` | no (10 MB) | Largest knowledge base file upload |
| `KNOWLEDGE_WORKER` | no (true) | Run the document indexing worker in each API process |
| `TELEPHONY_PUBLIC_URL` | no (`PUBLIC_URL/api`) | Public https URL of the API that phone providers call (webhooks, call audio). On a PC use a tunnel; see [telephony.md](telephony.md#1-a-public-https-address) |
| `CAMPAIGN_WORKER` | no (true) | Run the outbound campaign dialer in each API process |
| `WEBHOOK_ALLOW_PRIVATE_NETWORKS` | no (false) | Allow webhook URLs on private networks (internal services) |
| `WEBHOOK_WORKER` | no (true) | Run the webhook delivery worker in each API process |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | no (off) | Send traces and metrics over OTLP/HTTP; `http://otel-lgtm:4318` with the `observability` profile. See [observability.md](observability.md) |
| `PUBLIC_URL` | no (`https://DOMAIN`) | Public dashboard URL; MCP sign-in redirects to `PUBLIC_URL/api/v1/oauth/mcp/callback` |
| `ALLOW_SIGNUP` | no (true) | Self-service sign-up. The very first account can always be created |
| `LOG_LEVEL` | no (INFO) | API log level. Logs are JSON on stdout |

The API refuses to start in production with a default or short `SECRET_KEY`, wildcard
trusted hosts, or insecure cookies.

## Operations

| Task | Command |
|---|---|
| Status | `docker compose ps` |
| Logs | `docker compose logs -f api` |
| Upgrade | `git pull && pnpm setup:secrets && docker compose up -d --build --wait` (adds any newly required secrets without changing existing ones; migrations run automatically) |
| Stop | `docker compose down` (data is kept in named volumes) |
| Backup database | `docker compose exec -T postgres pg_dump -U pv pv > backup.sql` (store `.env` separately and securely; the dump alone cannot decrypt credentials) |
| Restore | `docker compose exec -T postgres psql -U pv pv < backup.sql` |

Health endpoints: `GET /api/healthz` (process up) and `GET /api/readyz` (database and Redis
reachable, returns 503 otherwise).

## Voice calls

The WebSocket goes through Caddy like the rest of the API; no extra ports are needed. Call
recordings are stored in the `recordings` volume (include it in backups). For GPU speech-to-text
add `-f compose.gpu.yaml` to every compose command. See [voice.md](voice.md).

## Phone calls

Phone providers reach the API through Caddy too (`https://DOMAIN/api/v1/telephony/...`, plain
HTTPS and WebSockets), so no extra ports are needed. They need a public address: set `DOMAIN`
on a server, or run a tunnel and set `TELEPHONY_PUBLIC_URL`. See [telephony.md](telephony.md).

## Rotating the credential master key

1. Generate a key: `node -e "console.log('k2:'+require('crypto').randomBytes(32).toString('base64'))"`.
2. Prepend it: `ENCRYPTION_KEYS=k2:NEW,k1:OLD`, then `docker compose up -d`.
3. New and updated credentials use `k2`; existing ones remain readable through `k1`.
   Keep `k1` until a re-encryption command is available (planned).

## Self-hosted models on the same host

See [local-ai.md](local-ai.md) for the full free, local setup (Ollama, Kokoro, speaches).


Add your model server to `compose.yaml` (or an override file) on the same network, set
`PROVIDER_ALLOW_PRIVATE_NETWORKS=true`, and add an "OpenAI-compatible LLM" provider with base
URL `http://<service>:<port>/v1`. Cloud metadata addresses stay blocked regardless.

## Behind an existing reverse proxy

Remove the `caddy` service, publish `web:3000` and `api:8000` to your proxy, route `/api/*`
to the API with the prefix stripped, and forward `X-Forwarded-For`/`X-Forwarded-Proto`.
Keep `ALLOWED_ORIGINS=https://your-domain` and `TRUSTED_HOSTS=your-domain,...` in sync with
the public URL.

## Planned

Credential re-encryption command, separate voice worker scaling (Phase 4), object storage for recordings (Phase 4),
Kubernetes manifests and automated backups (Phase 11).
