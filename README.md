# Project Voice

> Temporary product name. The final name is set in one place on each side:
> `apps/api/app/core/brand.py` and `apps/web/src/lib/brand.ts`.

Project Voice is a self-hostable platform for building, testing and running **voice AI agents**
on your own machine or server. You create an agent, tell it how to behave, give it tools and
documents, and then talk to it by text chat, in the browser with your microphone, or over a
real phone number. It works with free local models (Ollama, Whisper, Kokoro), so nothing has to
leave your computer, and also with cloud providers such as OpenAI, Anthropic, Gemini, Groq,
Mistral, Deepgram, ElevenLabs and Cartesia.

## Contents

1. [What this project does](#what-this-project-does)
2. [Project status](#project-status)
3. [How it is built](#how-it-is-built)
4. [Run it on your computer (development)](#run-it-on-your-computer-development)
5. [Run it with Docker (self-hosted)](#run-it-with-docker-self-hosted)
6. [Set up free local AI models](#set-up-free-local-ai-models)
7. [How to use the software](#how-to-use-the-software)
8. [Testing](#testing)
9. [Troubleshooting](#troubleshooting)
10. [Further documentation](#further-documentation)

## What this project does

| Area | What you can do |
|---|---|
| Accounts and teams | Sign up, sign in, workspaces, roles (owner, admin, member, viewer), email invitations, password reset, two-factor sign-in (authenticator app + recovery codes), single sign-on with any OpenID Connect provider, session list, audit log |
| Providers | Store API keys for AI services (encrypted at rest), test them, browse models and voices |
| Agents | Write instructions with guided sections, pick the model and voice, use variables, keep every saved change as a version |
| Playground | Chat with an agent by text and see how fast each reply starts |
| Browser voice | Talk to an agent with your microphone: turn detection, interrupting the agent (barge-in), live transcript, per-stage timings, optional recording |
| Tools | Let agents call your HTTP APIs or MCP servers, with an optional "ask the caller to confirm first" step and a list of allowed websites |
| Workflows | Draw a conversation flow on a canvas (collect details, decide, call a tool, end), and see how real conversations moved through it |
| Knowledge | Upload PDFs, Word files, text, images (read with OCR) or web pages, tag them, re-import pages on a schedule, and let agents answer from them with sources |
| Telephony | Connect Twilio, Telnyx or Vonage; agents answer your numbers, place calls, run outbound campaigns from a CSV; keypad digits, transfer to a person, answering-machine handling, cost per call |
| Analytics | Usage, response times, tool use and estimated costs; monthly budgets with email alerts and an optional hard limit; CSV export; OpenTelemetry export |
| Developer platform | REST API with API keys, Python and TypeScript SDKs, signed outbound webhooks with retries |
| Storage and security | Recordings on local disk or any S3-compatible store, encryption key rotation, Content Security Policy, rate limits |
| Operations | Daily verified backups with one-command restore, several API containers behind the proxy, a load test tool |

## Project status

The platform is built in phases. Each phase ships a working system.

| Phase | Scope | Status |
|---|---|---|
| 1 | Foundation: auth, workspaces, roles, API keys, audit log, dashboard, Docker, CI | Done |
| 2 | Encrypted provider credentials; LLM, speech-to-text and text-to-speech adapters | Done |
| 3 | Agents and text playground | Done |
| 4 | Real-time browser voice with per-stage latency | Done |
| 5 | Tools, external APIs and MCP | Done |
| 6 | Visual workflow builder | Done |
| 7 | Knowledge bases (RAG) | Done |
| 8 | Telephony: inbound and outbound calls, campaigns | Done |
| 9 | Observability: usage, costs, OpenTelemetry | Done |
| 10 | Public API, SDKs, webhooks | Done |
| 11 | Production hardening: accounts, backups, scale-out, load tests, security review | Done |

Phase 11 added invitations, password reset, two-factor sign-in, single sign-on, monthly
budgets, CSV export, webhook agent filters and auto-disable, tool confirmation and allowed
hosts, Groq/Mistral/Azure OpenAI, knowledge tags/scheduled refresh/OCR, phone keypad/transfer/
answering machines/cost, workflow insights, S3 recordings, key rotation, a Content Security
Policy, daily backups with restore, running several API containers, load tests and a security
review.

**Not built yet:** a direct SIP trunk / PBX connection, WebRTC with a TURN relay for browser
calls, Google Gemini for voice, AWS Bedrock and Piper providers, Kubernetes manifests, and
dashboard telemetry. Each guide lists what it does not cover.

## How it is built

```
Browser --HTTPS--> Caddy --/api/*--> API (FastAPI + pipecat) --> Postgres (pgvector), Redis
                         \--/*-----> Web dashboard (Next.js)
                                     API --> AI providers (Ollama, Whisper, Kokoro, cloud APIs)
                                     API <-> Phone providers (Twilio, Telnyx, Vonage)
```

| Folder | Contents |
|---|---|
| `apps/api` | Python 3.11 FastAPI service: SQLAlchemy 2, Alembic migrations, Redis, pipecat voice pipeline |
| `apps/web` | Next.js 16 dashboard: React 19, Tailwind 4, Radix, TanStack Query |
| `packages` | Generated Python and TypeScript SDKs |
| `infra` | Dockerfiles, Caddyfile, development compose file (Postgres, Redis, Mailpit, Dex) |
| `docs` | Detailed guides for every part (see the end of this file) |
| `scripts` | Secrets setup, SDK generator |

## Run it on your computer (development)

Use this to work on the code or try the newest features. The dashboard runs at
http://localhost:3000 and the API at http://127.0.0.1:8000.

### Step 1. Install the tools (once)

| Tool | Version | How to install |
|---|---|---|
| Node.js | 22 or newer | https://nodejs.org |
| pnpm | 12 | `npm i -g pnpm` |
| Python | 3.11 or newer | https://python.org |
| uv | 0.5 or newer | `pip install uv` |
| Docker Desktop | with Compose v2 | https://docker.com |
| Ollama (optional, for free local AI) | latest | https://ollama.com |

Check them in a terminal:

```bash
node -v
pnpm -v
python --version
uv --version
docker compose version
```

### Step 2. Open the project folder

```bash
cd "D:/AI Assistant"
```

### Step 3. Install the dependencies (once, and after pulling changes)

```bash
pnpm install
cd apps/api
uv sync
cd ../..
```

### Step 4. Start Postgres and Redis

Make sure Docker Desktop is running, then:

```bash
pnpm deps:up
```

This starts Postgres, Redis and Mailpit (a test inbox for emails, at http://127.0.0.1:8025)
and waits until they are healthy. Stop them later with `pnpm deps:down`; your data is kept.

### Step 5. Create or update the database tables

```bash
pnpm db:migrate
```

Run this again whenever the code adds new migrations.

### Step 6. Start the API and the dashboard

```bash
pnpm dev
```

Leave this terminal open. Press `Ctrl+C` to stop both servers.

To run them in two separate terminals instead:

```bash
pnpm dev:api     # terminal 1: API on http://127.0.0.1:8000 (reference at /docs)
pnpm dev:web     # terminal 2: dashboard on http://localhost:3000
```

### Step 7. Open the dashboard

Go to http://localhost:3000 and click **Sign up**. The first account becomes the owner of a new
workspace.

### Optional: development settings

The API works with built-in development defaults. To change settings, create
`apps/api/.env`. Every setting is listed in `apps/api/app/core/config.py`. Examples:

```bash
# Send emails (invitations, password reset) to the Mailpit test inbox
SMTP_HOST=127.0.0.1
SMTP_PORT=1025
SMTP_SECURITY=none

# Try single sign-on with the bundled Dex server
# (start it with: docker compose -f infra/compose.dev.yml --profile sso up -d)
OIDC_ISSUER=http://127.0.0.1:5556/dex
OIDC_CLIENT_ID=project-voice
OIDC_CLIENT_SECRET=dev-sso-secret-change-me
```

Dex test login: `sso-user@example.com` / `password`.

### Optional: open the dashboard from another device on your network

Replace `172.16.70.201` with your computer's address (`ipconfig` shows it):

```bash
# terminal 1 (from apps/api)
ALLOWED_ORIGINS="http://localhost:3000,http://172.16.70.201:3000" uv run uvicorn app.main:app --reload --port 8000

# terminal 2 (from apps/web)
DEV_ALLOWED_HOSTS="172.16.70.201" pnpm exec next dev --port 3000 --hostname 0.0.0.0
```

Then open http://172.16.70.201:3000. Browsers allow the microphone only on `localhost` or
HTTPS, so browser voice calls work only at http://localhost:3000 in this setup.

## Run it with Docker (self-hosted)

Use this to run the whole platform as one stack with automatic HTTPS.

```bash
pnpm setup:secrets                  # step 1: writes .env with generated secrets
docker compose up -d --build --wait # step 2: builds and starts everything
```

3. Open https://localhost and create the first account. Your browser warns about the
   certificate at first; that is Caddy's local certificate.
4. For a public server, set `DOMAIN=voice.example.com` in `.env` and run step 2 again.
   Certificates are issued automatically.

| Task | Command |
|---|---|
| Status | `docker compose ps` |
| Logs | `docker compose logs -f api` |
| Stop | `docker compose down` (data is kept) |
| Upgrade | `git pull`, `pnpm setup:secrets`, `docker compose up -d --build --wait` |
| Backups (daily, automatic) | `docker compose exec backup backup list` |
| Back up now | `docker compose exec backup backup now` |
| Restore | `docker compose stop api web`, `docker compose exec backup backup restore <name>`, `docker compose start api web` |
| More API capacity | `docker compose up -d --scale api=3` |

Keep `.env` safe and backed up: without `ENCRYPTION_KEYS` the stored provider keys cannot be
decrypted. All settings are explained in [docs/deployment.md](docs/deployment.md).

The development setup and the Docker stack use **separate databases**: accounts, agents and
credentials created in one do not appear in the other.

## Set up free local AI models

Everything can run on your own hardware for free. Full guide: [docs/local-ai.md](docs/local-ai.md).

**1. Language model (Ollama)**

```bash
ollama pull qwen3:4b-instruct      # fast, good for voice
ollama pull llama3.1:8b            # bigger alternative
```

Use instruct models. "Thinking" models such as plain `qwen3:4b` are too slow for conversation.

**2. Speech-to-text and text-to-speech (Docker)**

```bash
docker compose --profile local-ai up -d
uvx speaches-cli model download Systran/faster-distil-whisper-small.en
```

With an NVIDIA GPU, Whisper is about 10 times faster:

```bash
docker compose -f compose.yaml -f compose.gpu.yaml --profile local-ai up -d
```

**3. The addresses to enter in Providers**

Which address to use depends on where the API runs. Inside Docker, `127.0.0.1` means the
container itself, so the Docker stack uses service names or `host.docker.internal`.

| Provider type | Development (`pnpm dev`) | Docker stack | Model |
|---|---|---|---|
| OpenAI-compatible LLM (Ollama) | `http://127.0.0.1:11434/v1` | `http://host.docker.internal:11434/v1` | `qwen3:4b-instruct` |
| Whisper-compatible STT (speaches) | `http://127.0.0.1:8001/v1` | `http://speaches:8000/v1` | `Systran/faster-distil-whisper-small.en` |
| OpenAI-compatible TTS (Kokoro) | `http://127.0.0.1:8880/v1` | `http://kokoro:8880/v1` | `kokoro` |

Leave the API key empty for these local servers.

## How to use the software

All of this is done in the dashboard. Pages appear in the left sidebar; press `Ctrl+K` to open
the command palette and jump anywhere.

### 1. Create your account and workspace

Sign up at the dashboard. You are the owner of your first workspace. Create more workspaces
from the workspace switcher at the top of the sidebar.

### 2. Secure your account

Open **Account** (bottom of the sidebar) to turn on two-factor sign-in with an authenticator
app, save your recovery codes, change your password and sign out other sessions.

### 3. Add AI providers

Open **Providers**, click **Add provider**, pick a type, fill in the base URL and/or API key,
and save. Click **Test** to check the connection and **Explore** to see its models or voices.
For voice you need three: a language model (LLM), speech-to-text (STT) and text-to-speech
(TTS). The dollar icon sets prices so Analytics can estimate costs.

### 4. Create an agent

Open **Agents**, click **New agent**, and choose a template or start empty. The agent editor has
these tabs:

| Tab | What you set |
|---|---|
| Instructions | Who the agent is, its goal, its style, and what it must never do |
| Model and voice | The LLM, speech-to-text and voice, plus phone call settings (transfer, keypad) |
| Tools | Which tools the agent may use |
| Knowledge | Which knowledge bases (and tags) it answers from |
| Workflow | An optional step-by-step conversation flow drawn on a canvas, with insights |
| Variables | Values filled in per conversation, such as `{{customer_name}}` |
| Versions | Every saved version; restore an older one |

Click **Save draft** to keep your changes, and **Publish** to turn them into a new, unchangeable
version. Every conversation records which version it used.

### 5. Talk to the agent

On the agent page, use the **Playground** to chat by text, or click **Start voice call** to talk
with your microphone (allow microphone access in the browser). Each reply shows how long
speech recognition, the model and the voice took.

### 6. Give the agent tools

Open **Tools** and add an HTTP tool (URL, method, parameters) or connect an MCP server. Test it
from the dialog. Turn on **Ask the caller to confirm first** for actions such as bookings or payments.
In **Settings**, limit which websites tools may reach. Then enable the tool on the agent's
**Tools** tab.

### 7. Add knowledge

Open **Knowledge**, create a knowledge base, and upload files (PDF, Word, text, images) or add
web page addresses. Add tags to filter documents, and choose how often web pages are imported
again. Try a search on the knowledge base page to check the results, then attach the knowledge base on the agent's
**Knowledge** tab. Replies show which documents they came from.

### 8. Connect phone numbers

Phone providers need a public HTTPS address for your API: use a server with `DOMAIN` set, or a
tunnel with `TELEPHONY_PUBLIC_URL` (see [docs/telephony.md](docs/telephony.md)). Then:

1. Add the Twilio, Telnyx or Vonage account on **Providers** (as a phone account).
2. On **Phone**, click **Add a phone number** and choose the agent that answers calls.
3. Use **Call a number** on the **Phone** page to have the agent call one person.
4. For outbound campaigns open **Campaigns**, upload a CSV of contacts, set calling hours,
   concurrency, retries and what to do on an answering machine, and start it.

The calls table shows each call's status, duration, cost, answering-machine result and
transfers. Recordings can be played back if recording is on.

### 9. Watch usage and costs

**Analytics** shows conversations, response times, calls, tool use and estimated cost. Set a
monthly budget there to get email alerts at chosen percentages, and optionally stop new
conversations at the limit. **Export CSV** downloads the usage data.

### 10. Work as a team

In **Settings**:

| Section | What it does |
|---|---|
| Workspace | Rename, require two-factor sign-in for all members, allowed tool hosts, delete |
| Members | Invite people by email, change roles, remove members |
| API keys | Create keys for scripts and SDKs (shown once), revoke them |
| Webhooks | Send signed events to your systems, optionally only for some agents; endpoints that keep failing are disabled automatically |
| Audit log | Every sign-in, key, member and settings change |

### 11. Use the API and SDKs

Create an API key in **Settings > API keys**, then:

```bash
curl https://localhost/api/v1/auth/me -H "Authorization: Bearer $PV_API_KEY"
```

The Python and TypeScript SDKs in `packages/` wrap every endpoint. See
[docs/sdk.md](docs/sdk.md) and [docs/api.md](docs/api.md).

## Testing

```bash
pnpm lint          # ruff + eslint
pnpm typecheck     # mypy (strict) + tsc
pnpm test          # pytest (unit + integration) + vitest
pnpm e2e           # Playwright browser tests against a running stack
```

The API tests need the development Postgres and Redis running (`pnpm deps:up`).

## Troubleshooting

| Problem | Fix |
|---|---|
| Dashboard at :3000 does not load | Check both servers are running (`pnpm dev`) and Docker Desktop is up (`pnpm deps:up`) |
| Provider test says "did not respond in time" | Wrong base URL for where the API runs. Development uses `127.0.0.1`, Docker uses `host.docker.internal` or the service name (see the table above) |
| Pages load but sign-in fails from another device | Add that address to `ALLOWED_ORIGINS` (see "open the dashboard from another device") |
| Microphone does not work | Use http://localhost:3000 or HTTPS; browsers block the microphone elsewhere |
| First reply is slow | Ollama unloads idle models after 5 minutes; the first reply loads it again |
| Code changes do not show up | Stop `pnpm dev` with `Ctrl+C` and start it again |

More: [docs/troubleshooting.md](docs/troubleshooting.md).

## Further documentation

| Guide | Topic |
|---|---|
| [architecture.md](docs/architecture.md) | How the parts fit together |
| [development.md](docs/development.md) | Working on the code |
| [deployment.md](docs/deployment.md) | Docker deployment, every setting, backups, scaling, email, storage |
| [accounts.md](docs/accounts.md) | Invitations, roles, two-factor sign-in, single sign-on |
| [load-testing.md](docs/load-testing.md) | Load test tool and measured capacity |
| [local-ai.md](docs/local-ai.md) | Free local models and measured speeds |
| [providers.md](docs/providers.md) | Supported AI providers |
| [agents.md](docs/agents.md) | Agent builder and playground |
| [voice.md](docs/voice.md) | Browser voice calls |
| [tools.md](docs/tools.md) | HTTP tools and MCP |
| [workflows.md](docs/workflows.md) | Workflow builder |
| [knowledge.md](docs/knowledge.md) | Knowledge bases |
| [telephony.md](docs/telephony.md) | Phone numbers and campaigns |
| [observability.md](docs/observability.md) | Analytics, costs, OpenTelemetry |
| [api.md](docs/api.md), [sdk.md](docs/sdk.md), [webhooks.md](docs/webhooks.md) | Developer platform |
| [security.md](docs/security.md) | Security design and the latest security review |
| [contributing.md](docs/contributing.md) | Contributing |

## License

To be decided by the project owner before the first public release.
