# REST API

Base URL: `https://<DOMAIN>/api` (Docker) or `http://127.0.0.1:8000` (development, no `/api`
prefix). Interactive reference: `/docs` in development. The machine-readable schema is
committed at `apps/web/openapi.json`.

## Authentication

| Method | Use | Header |
|---|---|---|
| API key | Servers, scripts, CI | `Authorization: Bearer pv_live_<prefix>_<secret>` |
| Session cookie | Dashboard (browser) | Set by `/v1/auth/login`; select workspace with `X-Workspace-Id` |

API keys are scoped to one workspace and carry a role (`viewer`, `member` or `admin`).
Creating keys and managing members requires a dashboard session.

## Errors

Every error is `application/problem+json` ([RFC 9457](https://www.rfc-editor.org/rfc/rfc9457)):

```json
{
  "type": "urn:problem:insufficient_role",
  "title": "Forbidden",
  "status": 403,
  "detail": "Requires the 'admin' role or higher",
  "code": "insufficient_role",
  "instance": "/v1/api-keys",
  "request_id": "6f1c..."
}
```

Branch on `code`, not on `detail`. Include `request_id` (also in the `X-Request-ID` response
header) when reporting issues. `429` responses carry `Retry-After`.

## Endpoints (v1)

| Method | Path | Auth | Role | Description |
|---|---|---|---|---|
| GET | `/healthz` | none | | Liveness |
| GET | `/readyz` | none | | Readiness (database, Redis) |
| GET | `/v1/auth/options` | none | | Sign-in methods this instance offers (password, sign-up, single sign-on, email) |
| POST | `/v1/auth/register` | none | | Create account and first workspace (or join with `invitation_token`); starts a session |
| POST | `/v1/auth/login` | none | | Start a session, or return an `mfa_token` when two-factor sign-in is on |
| POST | `/v1/auth/mfa/verify` | none | | Finish signing in `{mfa_token, code}` or `{mfa_token, recovery_code}` |
| POST | `/v1/auth/password-reset` | none | | Email a reset link `{email}` (same answer for unknown emails) |
| POST | `/v1/auth/password-reset/confirm` | none | | Set a new password `{token, password}`; signs out every session |
| GET | `/v1/auth/sso/start`, `/v1/auth/sso/callback` | none | | Single sign-on redirects (browser only; see [accounts.md](accounts.md#single-sign-on)) |
| PATCH | `/v1/account` | session | | Change your display name |
| POST | `/v1/account/password` | session | | Change or set your password; signs out other sessions |
| GET | `/v1/account/sessions` | session | | Your active sessions |
| DELETE | `/v1/account/sessions/{id}` | session | | Sign out one session |
| POST | `/v1/account/sessions/revoke-others` | session | | Sign out every other session |
| POST | `/v1/account/mfa/setup`, `/enable`, `/disable`, `/recovery-codes` | session | | Two-factor sign-in (see [accounts.md](accounts.md#two-factor-sign-in)) |
| POST | `/v1/auth/logout` | session | | End the session |
| GET | `/v1/auth/me` | any | | Current principal and accessible workspaces |
| GET | `/v1/workspaces` | any | | List accessible workspaces |
| POST | `/v1/workspaces` | session | | Create a workspace (caller becomes owner) |
| GET | `/v1/workspace` | any | viewer | Current workspace |
| PATCH | `/v1/workspace` | any | admin | Rename; `require_mfa`; `tool_allowed_hosts` (allowed tool destinations) |
| DELETE | `/v1/workspace` | session | owner | Delete with all contents |
| GET | `/v1/members` | any | viewer | List members |
| POST | `/v1/members` | session | admin | Add an existing user by email |
| GET/POST | `/v1/invitations` | session | admin | Open invitations; invite `{email, role}` (returns the link; emailed when email is set up) |
| POST | `/v1/invitations/{id}/resend` | session | admin | New link (the old one stops working) |
| DELETE | `/v1/invitations/{id}` | session | admin | Revoke |
| GET | `/v1/invitation-links/{token}` | none | | Describe an invitation (workspace, inviter, email) |
| POST | `/v1/invitation-links/{token}/accept` | session | | Join, signed in with the invited email |
| PATCH | `/v1/members/{user_id}` | session | admin | Change role |
| DELETE | `/v1/members/{user_id}` | session | admin, or self | Remove or leave |
| GET | `/v1/api-keys` | any | admin | List keys (no secrets) |
| POST | `/v1/api-keys` | session | admin | Create; secret returned once |
| DELETE | `/v1/api-keys/{key_id}` | session | admin | Revoke (idempotent) |
| GET | `/v1/audit-logs` | any | admin | Paginated (`limit`, `cursor`) newest first |
| GET | `/v1/providers` | any | | Provider catalog: fields, kinds, capabilities, default models |
| GET | `/v1/credentials` | any | member | List credentials (metadata only) |
| POST | `/v1/credentials` | any | admin | Store a credential `{provider, label, values}` |
| GET | `/v1/credentials/{id}` | any | member | Get one credential |
| PATCH | `/v1/credentials/{id}` | any | admin | Rename, change settings, rotate secrets |
| DELETE | `/v1/credentials/{id}` | any | admin | Delete |
| POST | `/v1/credentials/{id}/test` | any | member | Verify against the provider; result in body (`ok`, `latency_ms`, `error_code`) |
| GET | `/v1/credentials/{id}/models?kind=llm\|stt` | any | member | Models available to the credential |
| GET | `/v1/credentials/{id}/voices` | any | member | TTS voices |
| POST | `/v1/credentials/{id}/speech` | any | member | `{text (<=300), voice, model?}` returns `audio/mpeg` |
| GET | `/v1/agent-templates` | any | viewer | Starter templates |
| GET | `/v1/agents` | any | viewer | List agents |
| POST | `/v1/agents` | any | member | Create `{name, description?, template?}` |
| GET | `/v1/agents/{id}` | any | viewer | Agent with draft configuration |
| PATCH | `/v1/agents/{id}` | any | member | Update name, description or draft `config` |
| DELETE | `/v1/agents/{id}` | any | admin | Delete agent and its conversations |
| POST | `/v1/agents/{id}/publish` | any | member | Publish the draft as version N+1 `{note?}` |
| GET | `/v1/agents/{id}/versions` | any | viewer | Published versions |
| POST | `/v1/agents/{id}/versions/{n}/restore` | any | member | Copy a version into the draft |
| POST | `/v1/agents/{id}/workflow/validate` | any | viewer | Check a workflow `{workflow?}` (draft if omitted); returns errors and warnings |
| GET | `/v1/agents/{id}/workflow/insights` | any | viewer | How conversations moved through the workflow (`days` 1-90, `version?`) |
| POST | `/v1/agents/{id}/prompt-preview` | any | viewer | Final prompt `{version?, variables?}` |
| POST | `/v1/agents/{id}/conversations` | any | member | Start `{version?, variables?}` (prompt frozen at start) |
| GET | `/v1/agents/{id}/conversations` | any | viewer | Recent conversations |
| GET | `/v1/conversations/{id}` | any | viewer | Conversation with messages and metrics |
| POST | `/v1/conversations/{id}/messages` | any | member | Send `{content}`; reply streams as Server-Sent Events |
| POST | `/v1/agents/{id}/voice-sessions` | any | member | Start a voice call; returns a single-use `token` and `ws_path` |
| WS | `/v1/voice/ws?token=...` | token | | The call itself (see [voice.md](voice.md#protocol-for-custom-clients)) |
| GET | `/v1/conversations/{id}/recording` | any | viewer | Call recording (WAV) when recording was enabled |
| GET | `/v1/tools` | any | member | List tools (secret header values never returned; `functions` shows what the model sees) |
| POST | `/v1/tools` | any | admin | Create `{kind: http\|mcp, name, description, http\|mcp, secret_headers?}` |
| GET | `/v1/tools/{id}` | any | member | Get one tool |
| PATCH | `/v1/tools/{id}` | any | admin | Update; `secret_headers` values replace, `null` removes; MCP `enabled_tools` |
| DELETE | `/v1/tools/{id}` | any | admin | Delete (also detached from agent drafts) |
| POST | `/v1/tools/{id}/discover` | any | admin | List the tools an MCP server offers |
| POST | `/v1/tools/{id}/test` | any | admin | Run `{function?, arguments}`; returns status, result text, timing (traced) |
| GET | `/v1/tools/stdio-servers` | any | member | Local MCP servers the operator allows |
| POST | `/v1/tools/{id}/oauth/start` | session | admin | Start MCP sign-in `{client_id?, client_secret?, scopes?}`; returns `authorization_url` |
| POST | `/v1/tools/{id}/oauth/disconnect` | any | admin | Forget the MCP sign-in |
| GET | `/v1/oauth/mcp/callback` | session | | OAuth redirect target; redirects to the Tools page |
| GET | `/v1/knowledge-bases` | any | member | List bases with document and passage counts |
| POST | `/v1/knowledge-bases` | any | admin | Create `{name, description?, credential_id, embedding_model, chunk_size?, chunk_overlap?}` (embeds a test sentence) |
| GET/PATCH/DELETE | `/v1/knowledge-bases/{id}` | any | member / admin / admin | Get, rename, delete (also detached from agent drafts) |
| POST | `/v1/knowledge-bases/{id}/reindex` | any | admin | Queue every document again |
| GET | `/v1/knowledge-bases/{id}/documents` | any | member | Documents with status (`pending`, `processing`, `ready`, `failed`) |
| POST | `/v1/knowledge-bases/{id}/documents/text` | any | member | `{title, text}` |
| POST | `/v1/knowledge-bases/{id}/documents/upload` | any | member | Multipart `file` (PDF, DOCX, HTML, MD, TXT, CSV, JSON; 10 MB) |
| POST | `/v1/knowledge-bases/{id}/documents/url` | any | member | `{url, title?}` imports a web page |
| GET/DELETE | `/v1/knowledge-bases/{id}/documents/{doc}` | any | member | Document with text preview; delete |
| POST | `/v1/knowledge-bases/{id}/documents/{doc}/reindex` | any | member | Queue one document again |
| POST | `/v1/knowledge-bases/{id}/search` | any | member | `{query, top_k?}` returns passages, `embed_ms`, `search_ms` |
| GET | `/v1/tool-executions` | any | member | Traces, newest first (`tool_id`, `conversation_id`, `limit`) |
| PUT | `/v1/credentials/{id}/prices` | any | admin | `{prices: {name: number or null}}` for cost reports (names in each provider's `price_fields`) |
| GET/PUT | `/v1/usage/budget` | any | viewer / admin | Monthly limits, alert percentages, hard limit, and this month's usage against them |
| GET | `/v1/usage/export` | any | viewer | Usage as CSV (`days` 1-366, `timezone`) |
| GET | `/v1/analytics` | any | viewer | `days` (1-366), `timezone`, `agent_id`: activity, latency percentiles, calls, tools, usage and estimated cost |
| GET | `/v1/webhooks/event-types` | any | admin | Events webhooks can subscribe to |
| GET/POST | `/v1/webhooks` | any | admin | List; create `{url, description?, events?, agent_ids?}` (the signing secret is returned once) |
| GET/PATCH/DELETE | `/v1/webhooks/{id}` | any | admin | Get; change `url`, `description`, `events`, `agent_ids`, `enabled`; delete |
| POST | `/v1/webhooks/{id}/rotate-secret` | any | admin | New signing secret (returned once) |
| POST | `/v1/webhooks/{id}/test` | any | admin | Send a `webhook.test` event now; returns the delivery |
| GET | `/v1/webhooks/{id}/deliveries` | any | admin | Recent deliveries with status, response and payload |
| POST | `/v1/webhook-deliveries/{id}/redeliver` | any | admin | Send a finished delivery again |
| GET | `/v1/telephony/setup` | any | viewer | Public URL phone providers must reach, and whether it looks reachable |
| GET/POST | `/v1/phone-numbers` | any | viewer / admin | List; add `{credential_id, number, label?, provider_ref?, inbound_agent_id?}` |
| GET/PATCH/DELETE | `/v1/phone-numbers/{id}` | any | viewer / admin / admin | Get (with webhook URLs); change label or answering agent; remove |
| POST | `/v1/phone-numbers/{id}/connect` | any | admin | Point the provider's incoming-call webhook at the platform |
| GET | `/v1/credentials/{id}/phone-numbers` | any | admin | Numbers on a phone account, for import |
| GET | `/v1/calls` | any | viewer | Phone calls, newest first (`agent_id`, `campaign_id`, `before`, `limit`) |
| POST | `/v1/calls` | any | member | `{agent_id, phone_number_id, to, version?, variables?}` places an outbound call |
| GET | `/v1/calls/{id}` | any | viewer | One call |
| POST | `/v1/calls/{id}/hangup` | any | member | End a call |
| GET/POST | `/v1/campaigns` | any | viewer / admin | List with contact counts; create (agent, number, concurrency, attempts, retry delay, calling hours, time zone) |
| GET/PATCH/DELETE | `/v1/campaigns/{id}` | any | viewer / admin / admin | Get; change (draft or paused); delete (not running) |
| POST | `/v1/campaigns/{id}/start`, `/pause`, `/cancel` | any | admin | Run control |
| GET/POST | `/v1/campaigns/{id}/contacts` | any | viewer / admin | List (`status`, `limit`, `offset`); add `{contacts?: [...], csv?: "phone,name,..."}` |

## Example

```bash
export PV_API_KEY=pv_live_...
curl -s https://voice.example.com/api/v1/workspace -H "Authorization: Bearer $PV_API_KEY"
```

## Provider errors

Upstream failures return `502` with `code` set to `provider_auth`, `provider_rate_limited`,
`provider_invalid_request`, `provider_unavailable`, `provider_timeout` or `provider_protocol`,
and the provider's own message in `detail`. URLs rejected by the egress policy return `422
egress_blocked`. The connection test endpoint reports failures in its body instead (`ok: false`).

```bash
curl -s https://voice.example.com/api/v1/credentials   -H "Authorization: Bearer $PV_API_KEY" -H "content-type: application/json"   -d '{"provider":"deepgram","label":"Deepgram prod","values":{"api_key":"..."}}'
```

## Streaming replies

`POST /v1/conversations/{id}/messages` returns `text/event-stream`:

```
event: user    data: {"message": {...}}            the stored user message
event: delta   data: {"text": "Sure, "}            repeated as text arrives
event: tool_call   data: {"id", "name", "arguments"}           the model called a tool
event: tool_result data: {"id", "name", "status", "duration_ms", "execution_id"}
event: sources     data: {"sources": [{"title", "heading", "chunk_id", "similarity"}], "duration_ms"}
event: workflow    data: {"ok", "entered": [...], "node": {...}|null, "ended", "variables"}
event: done    data: {"message": {..., "metrics": {"ttft_ms": 238, "total_ms": 883,
                       "input_tokens": 512, "output_tokens": 34, "model": "...", "finish_reason": "stop",
                       "tools": [...], "tool_ms": 140}}}            tools/tool_ms only when tools ran
event: error   data: {"code": "provider_timeout", "message": "..."}   instead of done
```

Only one reply per conversation is generated at a time (`409 reply_in_progress`). Workflow
conversations that reached an End node refuse new messages (`409 conversation_ended`); starting
a conversation with an enabled workflow that has errors returns `422 workflow_invalid`.

## Limits

* Request bodies: 1 MiB (`MAX_REQUEST_BODY_BYTES`).
* Login/register: 10 requests per minute per IP.
* Authenticated requests: 600 per minute per key or user.
* Provider operations (test, models, voices, speech): 30 per minute per workspace.
* Conversation messages: 60 per minute per workspace (`CHAT_MESSAGES_PER_MINUTE`).
* Tool calls: 120 per minute per workspace (`TOOL_CALLS_PER_MINUTE`); tool test and discovery
  also count against provider operations.

## Idempotency

`POST /v1/calls` and `POST /v1/agents/{id}/conversations` accept an `Idempotency-Key` header
(1-255 characters). Repeating a request with the same key within 24 hours returns the first
result instead of running it again; a repeat while the first is still running gets
`409 idempotency_in_progress`. If the first request fails, the key can be used again. The SDKs
send a key automatically for these operations.

## Operation ids and SDKs

Every operation has a stable `operationId` (for example `place_call`), which names the SDK
methods (`place_call` in Python, `placeCall` in TypeScript). See [sdk.md](sdk.md).

## Versioning

* `/v1` is stable. Additive changes (new endpoints, new optional request fields, new response
  fields, new event types, new enum values) can appear at any time: clients must ignore
  unknown fields and handle unknown values.
* Breaking changes (removing or renaming fields, changing types or meanings) only ship under a
  new prefix (`/v2`), which then runs side by side with `/v1` for at least 6 months.
* Operation ids are part of the contract: they are not renamed within a version.
* The OpenAPI schema committed at `apps/web/openapi.json` is the source of truth; CI fails when
  it, the dashboard types or the generated SDK code are out of date.

## Not in the public schema

Provider-facing telephony endpoints (`/v1/telephony/...` webhooks and the call media
WebSocket) and the single sign-on redirects are verified separately and are not part of the
public schema; see [telephony.md](telephony.md) and [accounts.md](accounts.md).
