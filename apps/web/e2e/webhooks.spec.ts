import { createServer, type IncomingHttpHeaders } from "node:http";
import type { AddressInfo } from "node:net";

import { expect, test } from "@playwright/test";

import { constructEvent } from "../../../packages/sdk-typescript/src/index.js";

// Webhooks from the dashboard to a real receiver: add an endpoint, keep the signing
// secret, send a test event, verify its signature with the SDK, and see the delivery.
test.skip(
  (process.env.E2E_BASE_URL ?? "").startsWith("https://"),
  "Needs the dev stack: production blocks private-network webhook URLs.",
);

test("webhook endpoints deliver signed events", async ({ page }) => {
  const received: { headers: IncomingHttpHeaders; body: string }[] = [];
  const server = createServer((req, res) => {
    let body = "";
    req.on("data", (chunk: Buffer) => (body += chunk.toString()));
    req.on("end", () => {
      received.push({ headers: req.headers, body });
      res.writeHead(200).end("ok");
    });
  });
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const url = "http://127.0.0.1:" + (server.address() as AddressInfo).port + "/hook";

  try {
    await page.goto("/signup");
    await page.getByLabel("Name", { exact: true }).fill("Integrator");
    await page.getByLabel("Work email").fill("hooks-" + Date.now() + "@example.com");
    await page.getByLabel("Password").fill("a-very-long-password");
    await page.getByRole("button", { name: "Create account" }).click();
    await expect(page.getByRole("heading", { name: /workspace/i })).toBeVisible();

    await page.goto("/settings/webhooks");
    await page.getByRole("button", { name: "Add webhook" }).first().click();
    await page.getByLabel("URL").fill(url);
    await page.getByLabel("All events").uncheck();
    await page.getByLabel(/call\.ended/).check();
    await page.getByLabel(/webhook\.test/).check();
    await page.getByRole("dialog").getByRole("button", { name: "Add webhook" }).click();
    const secret = (await page.getByTestId("api-key-secret").textContent()) ?? "";
    expect(secret).toMatch(/^whsec_/);
    await page.getByRole("button", { name: "I have stored the signing secret" }).click();
    await expect(page.getByText("call.ended, webhook.test")).toBeVisible();

    await page.getByRole("button", { name: "Send test" }).click();
    await expect(page.getByText(/Test event: delivered \(HTTP 200/)).toBeVisible();
    expect(received).toHaveLength(1);
    const delivery = received[0]!;
    const headers = Object.fromEntries(Object.entries(delivery.headers).map(([k, v]) => [k, String(v)]));
    const event = await constructEvent(delivery.body, headers, secret);
    expect(event.type).toBe("webhook.test");

    await page.getByRole("button", { name: "Show deliveries for " + url }).click();
    const table = page.getByRole("table", { name: "Deliveries" });
    await expect(table.getByText("succeeded")).toBeVisible();
    await table.getByRole("button", { name: "Send again" }).click();
    await expect.poll(() => received.length, { timeout: 15_000 }).toBe(2);
    expect(received[1]!.headers["pv-webhook-id"]).toBe(event.id);
  } finally {
    server.close();
  }
});
