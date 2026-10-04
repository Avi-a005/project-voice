import { createHmac } from "node:crypto";

import { expect, test } from "@playwright/test";

// Phone numbers, a signed incoming-call webhook (as Twilio sends it), the call list,
// and a campaign with a CSV contact list. No real phone provider is contacted:
// the webhook is signed here with the account's auth token.
const SID = "AC" + "0".repeat(32);
const TOKEN = "e2e-twilio-auth-token-0123456789";

function twilioSignature(url: string, params: Record<string, string>): string {
  const data = url + Object.keys(params).sort().map((k) => k + params[k]).join("");
  return createHmac("sha1", TOKEN).update(data).digest("base64");
}

test("phone numbers, an incoming call and a campaign", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/signup");
  await page.getByLabel("Name", { exact: true }).fill("Phone Admin");
  await page.getByLabel("Work email").fill("phone-" + Date.now() + "@example.com");
  await page.getByLabel("Password").fill("a-very-long-password");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: /workspace/i })).toBeVisible();

  // A phone account (Twilio) in the provider vault. Its connection test reaches the real
  // Twilio API, which rejects these made-up credentials (or is unreachable offline).
  await page.goto("/providers");
  await page.getByRole("button", { name: "Add provider" }).first().click();
  await page.getByRole("button", { name: /Twilio/ }).click();
  await page.getByLabel("Label").fill("Main line");
  await page.getByLabel("Account SID").fill(SID);
  await page.getByLabel("Auth token").fill(TOKEN);
  await page.getByRole("button", { name: "Save and test" }).click();
  await expect(page.getByText("Main line", { exact: true })).toBeVisible({ timeout: 30_000 });

  // An agent without speech providers: it cannot take calls yet.
  const main = page.getByRole("navigation", { name: "Main" });
  await main.getByRole("link", { name: "Agents" }).click();
  await page.getByRole("button", { name: "New agent" }).first().click();
  await page.getByLabel("Agent name").fill("Ava");
  await page.locator("label", { hasText: "Receptionist" }).click();
  await page.getByRole("button", { name: "Create agent" }).click();
  await expect(page.getByRole("heading", { name: "Playground" })).toBeVisible();

  await main.getByRole("link", { name: "Phone" }).click();
  await expect(page.getByText(/Phone providers cannot reach|No phone numbers yet/).first()).toBeVisible();
  await page.getByRole("button", { name: "Add number" }).first().click();
  await page.getByLabel("Phone account").selectOption({ label: "Main line" });
  await page.getByLabel("Number", { exact: true }).fill("+1 415 555 0100");
  await page.getByLabel("Label (optional)").fill("Front desk");
  await page.getByLabel("Agent that answers calls").selectOption({ label: "Ava" });
  await page.getByRole("dialog").getByRole("button", { name: "Add number" }).click();
  await expect(page.getByText("+14155550100")).toBeVisible();

  await page.getByRole("button", { name: "Webhook URLs" }).click();
  const inboundUrl = (await page.locator("code").first().textContent()) ?? "";
  expect(inboundUrl).toMatch(/\/v1\/telephony\/accounts\/[0-9a-f-]+\/inbound$/);

  // Twilio rings the number: the platform checks the agent first and declines politely.
  const params = {
    AccountSid: SID,
    CallSid: "CA" + Date.now(),
    From: "+14155550199",
    To: "+14155550100",
    CallStatus: "ringing",
    Direction: "inbound",
  };
  const path = "/api/v1/telephony" + inboundUrl.split("/v1/telephony")[1];
  const forged = await page.request.post(path, { form: params, headers: { "x-twilio-signature": "forged" } });
  expect(forged.status()).toBe(403);
  const reply = await page.request.post(path, {
    form: params,
    headers: { "x-twilio-signature": twilioSignature(inboundUrl, params) },
  });
  expect(reply.status()).toBe(200);
  expect(await reply.text()).toContain("<Say>");
  await page.reload();
  const calls = page.locator("table").first();
  await expect(calls.getByText("+14155550199")).toBeVisible();
  await expect(calls.getByText("Failed")).toBeVisible();
  if (process.env.PV_SHOT_DIR) await page.screenshot({ path: process.env.PV_SHOT_DIR + "/phone.png", fullPage: true });

  // A campaign with a CSV contact list. Starting it is refused until the agent can talk.
  await main.getByRole("link", { name: "Campaigns" }).click();
  await page.getByRole("button", { name: "New campaign" }).first().click();
  await page.getByLabel("Name", { exact: true }).fill("Renewals");
  await page.getByLabel("Agent").selectOption({ label: "Ava" });
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page.getByRole("heading", { name: "Renewals" })).toBeVisible();
  await page.getByLabel("Add contacts").fill("phone,name\n+14155550001,Ann\n+14155550002,Bo\nnope,Cy\n");
  await page.getByRole("button", { name: "Add 3 contacts" }).click();
  await expect(page.getByText("2 added.")).toBeVisible();
  await expect(page.getByText(/Row 3: 'nope'/)).toBeVisible();
  await expect(page.getByRole("cell", { name: "+14155550002" })).toBeVisible();
  await page.getByRole("button", { name: "Start calling" }).click();
  await expect(page.getByRole("alert").getByText(/provider/i)).toBeVisible();
  await expect(page.getByText("Draft")).toBeVisible();
  if (process.env.PV_SHOT_DIR) await page.screenshot({ path: process.env.PV_SHOT_DIR + "/campaign.png", fullPage: true });
});
