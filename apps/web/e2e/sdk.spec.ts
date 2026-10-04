import { expect, test } from "@playwright/test";

import { APIError, ProjectVoice } from "../../../packages/sdk-typescript/src/index.js";

// The TypeScript SDK against the running API, authenticated with an API key that
// the dashboard user creates (the SDK source is imported directly).
test.skip(
  (process.env.E2E_BASE_URL ?? "").startsWith("https://"),
  "Needs the dev stack (mock model server on a private address).",
);

test("the TypeScript SDK drives the API", async ({ page, baseURL }) => {
  const email = "sdk-" + Date.now() + "@example.com";
  const origin = { origin: baseURL ?? "http://localhost:3000" };
  const registered = await page.request.post("/api/v1/auth/register", {
    data: { email, password: "a-very-long-password", display_name: "SDK" },
    headers: origin,
  });
  expect(registered.status()).toBe(201);
  const workspaceId = (await registered.json()).workspaces[0].id;
  const created = await page.request.post("/api/v1/api-keys", {
    data: { name: "sdk test", role: "admin" },
    headers: { ...origin, "x-workspace-id": workspaceId },
  });
  expect(created.status()).toBe(201);
  const apiKey: string = (await created.json()).key;

  const pv = new ProjectVoice({ apiKey, baseUrl: (baseURL ?? "http://localhost:3000") + "/api" });
  const credential = await pv.createCredential({
    provider: "openai_compatible",
    label: "Mock models",
    values: { base_url: "http://127.0.0.1:18080/v1" },
  });
  const agent = await pv.createAgent({ name: "SDK agent", template: "support" });
  await pv.updateAgent(agent.id, { config: { ...agent.config, llm: { credential_id: credential.id, model: "e2e-model-small" } } });
  const conversation = await pv.startConversation(agent.id, {});

  let reply = "";
  for await (const event of pv.sendMessage(conversation.id, { content: "hello from the sdk" })) {
    if (event.event === "delta") reply += (event.data as { text: string }).text;
  }
  expect(reply).toContain("You said: hello from the sdk");

  const report = await pv.getAnalytics({ days: 7 });
  expect(report.conversations.total).toBe(1);
  expect(report.usage[0]?.input_tokens).toBe(120);

  const missing = await pv.getCall("00000000-0000-0000-0000-000000000000").catch((e: unknown) => e);
  expect(missing).toBeInstanceOf(APIError);
  expect((missing as InstanceType<typeof APIError>).status).toBe(404);
});
