# @project-voice/sdk (TypeScript)

TypeScript client for the Project Voice API. Every API operation is a typed
method generated from the API's OpenAPI schema. No runtime dependencies: it
uses `fetch` and Web Crypto, so it runs on Node 20+, Deno, Bun, browsers and
edge runtimes.

```ts
import { ProjectVoice } from "@project-voice/sdk";

const pv = new ProjectVoice({ apiKey: "pv_live_...", baseUrl: "https://voice.example.com/api" });

const agents = await pv.listAgents();
const conversation = await pv.startConversation(agents[0]!.id, { variables: { business_name: "Glow" } });
for await (const event of pv.sendMessage(conversation.id, { content: "Are you open on Saturday?" })) {
  if (event.event === "delta") process.stdout.write((event.data as { text: string }).text);
}

const call = await pv.placeCall({ agent_id: agents[0]!.id, phone_number_id: "...", to: "+14155550123" });
```

* Errors: `APIError` (`status`, `code`, `detail`, `requestId`, `retryAfter`) and
  `APIConnectionError`.
* Retries: network errors, 408, 429 and 5xx on safe requests (GET, PUT, PATCH,
  DELETE, and `placeCall` / `startConversation`, which always send an
  `Idempotency-Key`). Options: `maxRetries`, `timeoutMs`, `signal`.
* Webhooks: `await constructEvent(rawBody, request.headers, "whsec_...")`.

Development: `pnpm gen` (types and methods from `apps/web/openapi.json`),
`pnpm test`, `pnpm build`. See `docs/sdk.md` in the repository.
