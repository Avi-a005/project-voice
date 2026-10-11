# Architecture

Project Voice is a self-hostable platform for building and running voice AI agents.
This document describes the system as it exists today (Phases 1-11 complete).

## Overview

```
                    +---------------------------------- Docker network ----------------------------------+
 Browser / SDK ---> | Caddy (TLS, HTTP/3, load balancing over every api / web container)                  |
 Phone providers -> |   (signed webhooks and call media WebSockets under /api/v1/telephony)              |
   https://DOMAIN   |   /api/*  --strip prefix-->  api x N (FastAPI, uvicorn) --> Postgres 16 (pgvector)  |
                    |   /*      ---------------->  web x N (Next.js)          |-> Redis 7                 |
                    |                              migrate (one-shot)         |-> S3 store (optional)     |
                    |                              backup (daily pg_dump)     |-> SMTP, OIDC provider     |
                    +-------------------------------------------------------------------------------------+
```

| Component | Path | Responsibility |
|---|---|---|
| API | `apps/api` | REST API and workers: auth (passwords, two-factor, single sign-on, invitations), workspaces, members, API keys, audit log, and the features below |
| Web | `apps/web` | Dashboard. Talks only to the API through same-origin `/api` |
| Edge | `infra/Caddyfile` | TLS termination, routing, HSTS, compression, load balancing with passive health checks over the containers Docker DNS reports |
| Backups | `infra/backup/backup.sh` | Daily verified `pg_dump` plus recordings archive, retention, restore (see [deployment.md](deployment.md#backups)) |
| Postgres | `compose.yaml` | System of record, including knowledge vectors (pgvector) and the work queues of every worker (`FOR UPDATE SKIP LOCKED`) |
| Redis | `compose.yaml` | Rate limits, voice line counts, single-use tokens (voice, password reset, two-factor challenges, single sign-on state), reply locks, tool confirmations, budget cache |
| Accounts | `apps/api/app/services/{auth,mfa,sso,invitations}.py`, `apps/api/app/mail` | Sessions, TOTP, OpenID Connect, invitations, outgoing email (see [accounts.md](accounts.md)) |
| Recordings storage | `apps/api/app/storage` | Local folder or S3-compatible object storage (AWS Signature V4 client) |
| Agents | `apps/api/app/agents` | Agent configuration schema, prompt compiler, templates (see [agents.md](agents.md)) |
| Voice engine | `apps/api/app/voice` | pipecat 1.12 pipelines behind our own WebSocket protocol, provider mapping, turn metrics (see [voice.md](voice.md)) |
| Knowledge | `apps/api/app/knowledge` | Text extraction, chunking, embedding worker, hybrid pgvector + full-text search, runtime for chat and voice (see [knowledge.md](knowledge.md)) |
| Workflows | `apps/api/app/workflows` | Graph schema, validation, interpreter and step check shared by text and voice (see [workflows.md](workflows.md)) |
| Tools | `apps/api/app/tools` | Tool definitions, sandboxed HTTP and MCP executor, per-conversation runtime and traces (see [tools.md](tools.md)) |
| Webhooks | `apps/api/app/webhooks` | Event catalog, transactional outbox, signed delivery worker with retries (see [webhooks.md](webhooks.md)) |
| SDKs | `packages/sdk-python`, `packages/sdk-typescript`, `scripts/generate_sdks.py` | Clients generated from the OpenAPI schema plus hand-written transport (see [sdk.md](sdk.md)) |
| Usage and analytics | `apps/api/app/usage`, `apps/api/app/core/telemetry.py` | Usage metering, prices and cost, analytics reports, OpenTelemetry setup (see [observability.md](observability.md)) |
| Telephony | `apps/api/app/telephony` | Twilio, Telnyx and Vonage adapters behind one `TelephonyProvider` interface, verified webhooks, media streams into the voice engine, campaign dialer (see [telephony.md](telephony.md)) |
| Provider layer | `apps/api/app/providers` | Vendor-neutral LLM/STT/TTS interfaces, capability catalog, HTTP adapters (see [providers.md](providers.md)) |

### Same-origin by design

The browser never calls the API on a different origin. In development Next.js rewrites
`/api/*` to the API; in Docker, Caddy does the same. Consequences:

* Session cookies are first-party (`SameSite=Lax`, `HttpOnly`, `Secure`).
* No CORS is required for the dashboard (the CORS allowlist exists for other trusted origins).
* Provider credentials stay server-side; the browser never sees a provider key.

### API layering

```
app/api/routes/*      HTTP only: parse input, call a service, shape output
app/api/deps.py       Request context: settings, DB session, principal, workspace + role
app/services/*        Business rules and transactions (commit happens here)
app/repositories/*    Queries only
app/models/*          SQLAlchemy ORM models (single source for Alembic autogenerate)
app/core/*            Config, logging, errors, security primitives, middleware, rate limiting,
                      envelope encryption (crypto.py), outbound request policy (egress.py)
app/providers/*       Provider interfaces, catalog and vendor adapters (no business logic)
```

Rules: routes never touch the ORM session directly for writes; repositories never commit;
every state-changing service call writes its audit record in the same transaction.

### Identity and tenancy model

* **User**: a person with email + password (argon2id).
* **Workspace**: the tenancy boundary. Every future resource (agents, workflows,
  credentials, calls, knowledge bases) belongs to exactly one workspace.
* **Membership**: `(workspace, user, role)` with roles `viewer < member < admin < owner`.
* **API key**: bound to one workspace and acts with a fixed role (never `owner`).

Each request resolves to a `WorkspaceContext(principal, workspace, role)`:

| Principal | How the workspace is chosen |
|---|---|
| Session cookie | `X-Workspace-Id` header, verified against membership (non-members get 404) |
| API key | The key's own workspace. A different `X-Workspace-Id` is rejected (403) |

Authorization is declared per route with `ViewerCtx`, `MemberCtx`, `AdminCtx`, `OwnerCtx`.
Credential and membership management additionally require a user session (`UserDep`), so a
leaked API key cannot mint new keys or escalate access.

### Data model

`users`, `workspaces`, `workspace_members`, `auth_sessions`, `api_keys`, `audit_logs`,
`provider_credentials` (encrypted secrets + non-secret config + last test result),
`agents` (draft config), `agent_versions` (immutable snapshots), `conversations` (frozen config and
prompt; voice calls also record `ended_at` and `recording_path`; workflow conversations keep
`workflow_state`), `conversation_messages` (content + latency/token/tool metrics),
`tools` (HTTP tools and MCP servers; encrypted secret headers), `tool_executions` (one trace per call),
`knowledge_bases`, `knowledge_documents` (extracted text and indexing status) and `knowledge_chunks` (passages with pgvector embeddings),
`phone_numbers` (number, phone account, answering agent), `phone_calls` (direction, provider status, timing, conversation),
`campaigns` and `campaign_contacts` (dial list with attempts and outcomes), `usage_events` (metered tokens, audio,
characters and phone seconds; costs come from `provider_credentials.prices` when reports are read).
Migrations live in `apps/api/migrations`; a test fails if models and migrations drift.

## Design decisions compared to the reference project

The reference project (used only for concepts) informed the scope. Decisions we made differently:

| Topic | Reference approach | Our approach and reason |
|---|---|---|
| Voice pipeline | Vendored fork of pipecat as a git submodule | Upstream pipecat as a pinned dependency behind our own adapter interfaces. Avoids carrying a fork; keeps provider logic replaceable |
| TLS | nginx with manually managed certificates | Caddy with automatic certificates and HTTP/3 |
| Tenancy | Organization-centric | Workspace-scoped everything, including API keys, enforced in one dependency |
| Provider integration | Per-vendor SDKs inside the voice pipeline | Thin HTTP adapters behind interfaces plus a capability catalog; one error model, egress-checked, testable |
| Security | Added incrementally | Hashed opaque tokens, origin checks, rate limits and audit trail from day one |
| Branding | n/a | Product name lives in one constant per app (`brand.py`, `brand.ts`) |

## Scaling

Every API process is identical and keeps no state of its own between requests, so the API scales
by adding processes (`WEB_CONCURRENCY`) and containers (`--scale api=N`); see
[deployment.md](deployment.md#scaling-out) and the measurements in
[load-testing.md](load-testing.md). Background workers run in every process and claim work
with row locks, so adding processes adds worker capacity too. A voice call is one WebSocket and
stays on the process that accepted it.
