# Tools and MCP

Tools let an agent look things up and take actions during a conversation: check an order,
book a slot, create a ticket. A tool is a workspace resource; agents opt in to the tools they
may call (agent editor, **Tools** tab). The same tools work in the text playground and in
real-time voice calls.

## Kinds

| Kind | What it is | What the model sees |
|---|---|---|
| HTTP tool | One endpoint you describe: method, URL template, JSON Schema parameters, headers | One function named after the tool, e.g. `lookup_order` |
| MCP server | A remote [Model Context Protocol](https://modelcontextprotocol.io) server over Streamable HTTP | Each tool you enable, namespaced: `crm__search_contacts` |

### HTTP tools

* `{name}` placeholders are allowed **only in the URL path**; they must be required parameters.
  Values are URL-encoded, so `../admin` becomes `..%2Fadmin` and can never add path segments.
  The model can never change the scheme, host, port or query template.
* Remaining arguments go to the query string (GET, DELETE) or the JSON body (POST, PUT, PATCH).
* Plain headers are stored as configuration. **Secret headers** (for example `Authorization`)
  are envelope-encrypted like provider credentials and never returned by the API; they can be
  replaced or removed, not read.
* The description matters: the model decides when to call the tool from it.

### MCP servers

1. **Tools -> Connect MCP server**, choose **Remote server** (Streamable HTTP) or **Local
   server**, and enter the endpoint or pick the server. The platform connects and lists the
   tools the server offers ("discovery").
2. Tick the tools the model may call and save. Nothing is enabled by default.
3. Use **Refresh** after the server changes; tools that disappeared are disabled automatically.

**Sessions are reused.** One MCP session per server stays open for a whole chat reply or voice
call, so only the first call pays for the connection and handshake. A session that times out
is closed and reopened on the next call; a session the server dropped is retried once.

### Sign-in (OAuth)

Remote servers that require an account use the [MCP authorization
flow](https://modelcontextprotocol.io/specification/2025-06-18/basic/authorization):

1. Save the server, then press **Sign in** in its dialog.
2. The platform discovers the authorization server (protected resource metadata, then
   authorization server metadata), registers itself as a client when the server supports
   dynamic registration, and sends you to the server sign-in page (authorization code with
   PKCE S256, `resource` set to the MCP URL).
3. The server redirects back to `PUBLIC_URL/api/v1/oauth/mcp/callback`; the code is exchanged
   and you return to the Tools page.

Access and refresh tokens (and any client secret) are encrypted with the tool secrets and never
returned by the API. Tokens are refreshed shortly before they expire (one refresh at a time per
server). The sign-in link is single-use, expires after 10 minutes and only works for the admin
who started it. If the server has no dynamic registration, register an app with the redirect URI
shown in the error and enter its client ID under **Use my own OAuth app**. **Sign out** forgets
the tokens. Servers that use a static token can instead take an `Authorization` secret header.

### Local (stdio) MCP servers

Workspaces can never choose a command to run. The **operator** lists the local servers that may
be started in a JSON file and points `MCP_STDIO_CONFIG` at it; workspace admins pick one by name:

```json
{
  "servers": {
    "time": {
      "command": "uvx",
      "args": ["mcp-server-time"],
      "env": {"TZ": "UTC"},
      "description": "Current time and time zone conversion"
    }
  }
}
```

The process runs as the API user with a minimal environment (only variables the MCP SDK
considers safe, plus `env`), so platform secrets are not inherited. The command must exist
where the API runs (for Docker, install it in the API image and mount the file). An invalid file
stops the API at startup with a clear message.

## How a call runs

```
model asks for tool -> rate limit -> argument validation (JSON Schema)
  -> egress policy + pinned connection -> request (deadline, size cap, no redirects)
  -> result text (max 4,000 characters) back to the model -> trace row
```

| Rule | Value |
|---|---|
| Arguments | Validated against the tool schema; invalid calls are returned to the model with the reason, so it can correct itself, and never reach the endpoint |
| Deadline | Per tool, 1-30 s (default 10 s HTTP, 15 s MCP) |
| Response | Read up to 256 KB; the model receives at most 4,000 characters |
| Redirects | Never followed (reported as an error) |
| Destinations | http/https only; cloud metadata, link-local and reserved addresses always blocked; private networks only with `TOOL_ALLOW_PRIVATE_NETWORKS=true` (default on in development only); plain http only to private addresses |
| DNS rebinding | The connection goes to the exact address that passed the policy check; TLS still verifies the real host name |
| Rate limit | `TOOL_CALLS_PER_MINUTE` per workspace (default 120) |
| Rounds | Text chat: up to 5 model -> tool -> model rounds per reply; the last round offers no tools so the model must answer |

Tool results are data for the model, not instructions. Treat any tool that returns
third-party content as untrusted input and keep the agent rules explicit about what it may do.

## Confirmation before actions

Tools that change something (book, cancel, pay, send) can require the caller's agreement:
turn on **Ask the caller to confirm first** on an HTTP tool, or tick the MCP tools that need
it. Then:

1. The model calls the tool. The platform does not run it (the trace shows **Waiting for the
   caller**); it tells the model to repeat the details to the caller and ask whether to go ahead.
2. The caller answers. Only in a **later** turn may the model call the tool again with
   `confirmed: true` and the **same** arguments; then it runs.

The platform enforces this, not just the instructions: a confirmation in the same turn as the
request, or with different arguments, starts over, so the model cannot agree on the caller's
behalf. A request waits up to 15 minutes. Voice calls count a new turn each time the caller
speaks. **Send test** on the Tools page runs the tool without asking.

## Allowed destinations

Admins can list the hosts tools may call in **Settings → Tool destinations**: exact names
(`api.example.com`) or all subdomains (`*.example.com`, which does not include `example.com`
itself). Every HTTP tool request and MCP connection is checked against the list; anything
else is blocked and shows as **Blocked** in the trace. An empty list allows every public host.
The list adds to the egress policy above, it does not replace it: private networks stay
blocked unless `TOOL_ALLOW_PRIVATE_NETWORKS` is on.

## Traces

Every call (test, chat or voice) is stored in `tool_executions`: function, arguments, status,
HTTP status, duration and the text the model received. Secret header values are never stored.
See the **Recent calls** list on the Tools page or `GET /v1/tool-executions`.

| Status | Meaning |
|---|---|
| `ok` | The tool answered |
| `error` | The tool answered with a failure (HTTP 4xx/5xx, MCP `isError`, redirect) |
| `invalid_arguments` | The model sent arguments that do not match the schema |
| `timeout` | No answer before the deadline |
| `blocked` | Refused by the egress policy |
| `unavailable` | Could not connect, or protocol failure |
| `rate_limited` | Workspace tool-call limit reached |
| `not_found` | The model named a tool it was not offered |

## Latency

Tool time is part of the reply. Text messages record `tool_ms` and a `tools` list in their
metrics; voice turns add `tool_ms` and `tools`. When an agent has tools, its prompt asks it to
say a short phrase ("One moment, let me check") before calling one, so callers hear something
while the tool runs.

How a voice reply with a tool plays out (measured locally: qwen3:4b-instruct on Ollama,
Kokoro on CPU, a local HTTP tool):

| Step | Time |
|---|---|
| Model decides to call the tool (warm model) | 0.6-0.8 s |
| Filler phrase is spoken only after the model finishes its output (the tool call) | +0.4 s |
| Kokoro (CPU) first audio for the filler | about 1.5 s |
| Tool call (local HTTP) | 40-100 ms |
| The answer is generated after the filler has finished playing (pipecat waits, so replies never overlap) | |

The reply that answers from the tool is marked `after_tool`; its timings still start when the
caller stopped talking, so they include the filler and the tool. Faster TTS (a GPU or a cloud
voice) shortens the gap most.

## Roles

| Action | Role |
|---|---|
| List tools, view traces, attach tools to agents | member |
| Create, edit, delete, discover, test | admin |
