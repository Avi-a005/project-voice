import { describe, expect, expectTypeOf, it } from "vitest";

import {
  APIConnectionError,
  APIError,
  ProjectVoice,
  WebhookVerificationError,
  constructEvent,
  webhookSignature,
  type components,
} from "../src/index.js";

const BASE = "https://voice.example.com/api";

type Handler = (url: string, init: RequestInit) => Response | Promise<Response>;

function client(handler: Handler, maxRetries = 2) {
  const calls: { url: string; init: RequestInit }[] = [];
  const fetchFn = (async (input: string | URL | Request, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, init: init ?? {} });
    return handler(url, init ?? {});
  }) as typeof fetch;
  return { pv: new ProjectVoice({ apiKey: "pv_test", baseUrl: BASE, fetch: fetchFn, maxRetries }), calls };
}

const json = (status: number, body: unknown, headers: Record<string, string> = {}) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json", ...headers } });

describe("ProjectVoice client", () => {
  it("sends authenticated requests with typed results", async () => {
    const { pv, calls } = client(() => json(200, [{ id: "c1", status: "completed" }]));
    const result = await pv.listCalls({ limit: 5, agent_id: undefined });
    expectTypeOf(result).toEqualTypeOf<components["schemas"]["CallOut"][]>();
    expect(result[0]?.status).toBe("completed");
    expect(calls[0]?.url).toBe(BASE + "/v1/calls?limit=5");
    const headers = calls[0]?.init.headers as Record<string, string>;
    expect(headers.authorization).toBe("Bearer pv_test");
    await pv.getCall("a/b");
    expect(calls[1]?.url).toBe(BASE + "/v1/calls/a%2Fb");
  });

  it("maps problem responses to APIError", async () => {
    const { pv } = client(() => json(404, { code: "not_found", detail: "Call not found", request_id: "r1" }));
    const error = await pv.getCall("x").catch((e: unknown) => e);
    expect(error).toBeInstanceOf(APIError);
    expect(error).toMatchObject({ status: 404, code: "not_found", detail: "Call not found", requestId: "r1" });
  });

  it("retries safe requests and honours Retry-After", async () => {
    let n = 0;
    const { pv } = client(() => (++n < 2 ? json(429, { code: "rate_limited" }, { "retry-after": "0" }) : json(200, [])));
    expect(await pv.listAgents()).toEqual([]);
    expect(n).toBe(2);
  });

  it("does not retry unsafe POSTs", async () => {
    let n = 0;
    const { pv } = client(() => {
      n++;
      return json(503, { code: "service_unavailable" });
    });
    await expect(pv.createCampaign({} as never)).rejects.toBeInstanceOf(APIError);
    expect(n).toBe(1);
  });

  it("retries calls with one idempotency key", async () => {
    const keys: string[] = [];
    const { pv } = client((_url, init) => {
      keys.push((init.headers as Record<string, string>)["idempotency-key"] ?? "");
      if (keys.length === 1) throw new TypeError("fetch failed");
      return json(201, { id: "call_1" });
    });
    const call = await pv.placeCall({ agent_id: "a", phone_number_id: "n", to: "+14155550100" });
    expect(call.id).toBe("call_1");
    expect(keys).toHaveLength(2);
    expect(keys[0]).toBe(keys[1]);
    await pv.placeCall({ agent_id: "a", phone_number_id: "n", to: "+1" }, { idempotencyKey: "mine" });
    expect(keys.at(-1)).toBe("mine");
  });

  it("raises connection errors after the retries", async () => {
    const { pv } = client(() => {
      throw new TypeError("fetch failed");
    }, 0);
    await expect(pv.listAgents()).rejects.toBeInstanceOf(APIConnectionError);
  });

  it("streams replies event by event", async () => {
    const chunks = [
      'event: user\ndata: {"id":"m1"}\n\nevent: delta\ndata: {"text":"Hel"}\n',
      '\nevent: delta\ndata: {"text":"lo"}\n\nevent: done\ndata: {}\n\n',
    ];
    const { pv } = client(
      () =>
        new Response(
          new ReadableStream({
            start(controller) {
              for (const c of chunks) controller.enqueue(new TextEncoder().encode(c));
              controller.close();
            },
          }),
          { headers: { "content-type": "text/event-stream" } },
        ),
    );
    const events = [];
    for await (const e of pv.sendMessage("c1", { content: "hi" })) events.push(e);
    expect(events.map((e) => e.event)).toEqual(["user", "delta", "delta", "done"]);
    expect(events.filter((e) => e.event === "delta").map((e) => (e.data as { text: string }).text).join("")).toBe("Hello");
  });

  it("requires an API key", () => {
    expect(() => new ProjectVoice({ baseUrl: BASE, apiKey: "" })).toThrow(/API key/);
  });
});

describe("webhooks", () => {
  it("verifies signatures and rejects tampering and replays", async () => {
    const secret = "whsec_test";
    const body = JSON.stringify({ id: "evt_1", type: "call.ended", data: { status: "completed" } });
    const now = 1_700_000_000;
    const headers = {
      "PV-Webhook-Id": "evt_1",
      "PV-Webhook-Timestamp": String(now),
      "PV-Webhook-Signature": await webhookSignature(secret, "evt_1", now, body),
    };
    const event = await constructEvent<{ status: string }>(body, headers, secret, { now });
    expect(event.data.status).toBe("completed");
    await expect(constructEvent(body + " ", headers, secret, { now })).rejects.toBeInstanceOf(WebhookVerificationError);
    await expect(constructEvent(body, headers, "whsec_other", { now })).rejects.toBeInstanceOf(WebhookVerificationError);
    await expect(constructEvent(body, headers, secret, { now: now + 3600 })).rejects.toBeInstanceOf(WebhookVerificationError);
    await expect(constructEvent(body, new Headers(headers), secret, { now })).resolves.toMatchObject({ type: "call.ended" });
  });

  it("matches the platform's signatures", async () => {
    // Computed by the API (app.webhooks.signing.signature("whsec_x", "e", 1000, b'{"a":1}')).
    expect(await webhookSignature("whsec_x", "e", 1000, '{"a":1}')).toBe(
      "v1=2a4e9255281885eafb0b12d8f3d1501a0309c5d8803e349e985fc376cf04b6c6",
    );
  });
});
