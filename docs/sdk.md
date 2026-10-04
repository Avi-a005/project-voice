# SDKs

Two SDKs cover the whole REST API. Their method list and types are generated
from the API's OpenAPI schema (`apps/web/openapi.json`), so every endpoint is
available with the same name; the transport (authentication, errors, retries,
streaming, webhook verification) is written by hand.

| | Python | TypeScript |
|---|---|---|
| Package | `packages/sdk-python` (`project-voice-sdk`, module `projectvoice`) | `packages/sdk-typescript` (`@project-voice/sdk`) |
| Runtime | Python 3.11+, httpx | Node 20+, Deno, Bun, browsers and edge runtimes (fetch, Web Crypto); no dependencies |
| Clients | `ProjectVoice` (sync), `AsyncProjectVoice` | `ProjectVoice` (promises) |
| Method names | `snake_case` operation ids: `place_call` | camelCase: `placeCall` |
| Types | TypedDicts for every request and response | generated `paths` / `components` types |

The packages are not published to PyPI or npm yet. Install them from this
repository:

```bash
pip install ./packages/sdk-python
pnpm --filter @project-voice/sdk build && npm install ./packages/sdk-typescript
```

## Authentication and base URL

Create an API key in **Settings > API keys**. Keys belong to one workspace
and carry a role (viewer, member, admin). The base URL is the API root:
`https://<your domain>/api` behind the bundled proxy, or `http://localhost:8000`
for a development API. Both SDKs also read `PROJECT_VOICE_API_KEY` and
`PROJECT_VOICE_BASE_URL`.

## Examples

```python
from projectvoice import ProjectVoice

pv = ProjectVoice(api_key="pv_live_...", base_url="https://voice.example.com/api")
agent = pv.list_agents()[0]
conversation = pv.start_conversation(agent["id"], {"variables": {"business_name": "Glow"}})
for event in pv.send_message(conversation["id"], {"content": "Are you open on Saturday?"}):
    if event.event == "delta":
        print(event.data["text"], end="")

call = pv.place_call({"agent_id": agent["id"], "phone_number_id": "...", "to": "+14155550123"})
report = pv.get_analytics(days=30)
```

```ts
import { ProjectVoice } from "@project-voice/sdk";

const pv = new ProjectVoice({ apiKey: process.env.PV_KEY, baseUrl: "https://voice.example.com/api" });
const [agent] = await pv.listAgents();
const conversation = await pv.startConversation(agent!.id, {});
for await (const event of pv.sendMessage(conversation.id, { content: "Hello" })) {
  if (event.event === "delta") process.stdout.write((event.data as { text: string }).text);
}
const calls = await pv.listCalls({ limit: 20 });
```

## Errors

Both SDKs raise/throw an `APIError` (Python: subclasses per status such as
`NotFoundError`, `ValidationError`, `RateLimitError`) with `status`, `code`,
`detail` and `request_id` from the server's problem details, and an
`APIConnectionError` when the API cannot be reached.

## Retries and idempotency

Requests are retried (default 2 times, exponential backoff with jitter,
honouring `Retry-After`) after network errors, 408, 429 and 5xx, but only when
repeating them is safe: GET, PUT, PATCH, DELETE, and the POSTs that accept an
`Idempotency-Key` (`place_call`, `start_conversation`). For those the SDK
always sends a key (or yours), and the API runs the request once per key for
24 hours, so a retried call never dials twice.

## Streaming

`send_message` / `sendMessage` returns the reply as server-sent events
(`user`, `delta`, `tool_call`, `tool_result`, `sources`, `workflow`, `done`,
`error`), yielded as they arrive. See [api.md](api.md#streaming-replies).

## Webhooks

`construct_event` / `constructEvent` verify a delivery's signature and age and
return the event. See [webhooks.md](webhooks.md).

## Keeping the SDKs in sync

After changing the API:

```bash
pnpm gen:api                                    # apps/web/openapi.json and the dashboard types
pnpm --filter @project-voice/sdk gen            # TypeScript types + generated methods (both SDKs)
python scripts/generate_sdks.py --check         # CI fails when generated code is stale
```

## Tests

* Python: `packages/sdk-python/tests` (transport, errors, retries, streaming,
  webhooks) and `apps/api/tests/integration/test_sdk.py` (the SDK against the
  real app with an API key).
* TypeScript: `packages/sdk-typescript/test` (unit), `apps/web/e2e/sdk.spec.ts`
  (against the running API) and `apps/web/e2e/webhooks.spec.ts` (verifies a
  real delivery with the SDK).
* Both SDKs are checked against the same signature computed by the API.
