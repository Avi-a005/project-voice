import { expect, test } from "@playwright/test";

// Exercises the full provider path against a local OpenAI-compatible mock
// (browser -> API -> encryption -> egress policy -> adapter -> HTTP).
// Requires the dev stack (private network URLs are blocked in production).
const MOCK_URL = "http://127.0.0.1:18080/v1";

test.skip(
  (process.env.E2E_BASE_URL ?? "").startsWith("https://"),
  "Provider e2e needs the dev stack: production blocks private-network base URLs.",
);

test("connect, verify, explore and rotate a provider credential", async ({ page }) => {
  await page.goto("/signup");
  await page.getByLabel("Name", { exact: true }).fill("Provider Tester");
  await page.getByLabel("Work email").fill("providers-" + Date.now() + "@example.com");
  await page.getByLabel("Password").fill("a-very-long-password");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: /workspace/i })).toBeVisible();

  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Providers" }).click();
  await expect(page.getByText("No providers connected")).toBeVisible();

  await page.getByRole("button", { name: "Add provider" }).first().click();
  await page.getByRole("button", { name: /OpenAI-compatible LLM/ }).click();
  await page.getByLabel("Label").fill("Local mock");
  await page.getByLabel("Base URL").fill(MOCK_URL);
  await page.getByLabel("API key (optional)").fill("wrong-key-e2e");
  await page.getByRole("button", { name: "Save and test" }).click();

  // Wrong key: the real adapter call fails and the message from the server is shown.
  await expect(page.getByText("Failed")).toBeVisible();
  await expect(page.getByText(/Invalid API key \(mock\)/)).toBeVisible();

  // Rotate to the right key; the credential is re-tested automatically.
  await page.getByRole("button", { name: "Edit Local mock" }).click();
  await page.getByLabel("API key (optional)").fill("e2e-key");
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByText("Verified")).toBeVisible();

  await page.getByRole("button", { name: "Explore" }).click();
  await expect(page.getByText("e2e-model-large")).toBeVisible();
  await page.getByLabel("Filter models").fill("small");
  await expect(page.getByText("e2e-model-small")).toBeVisible();
  await expect(page.getByText("e2e-model-large")).toBeHidden();
  await page.keyboard.press("Escape");

  // The key itself is never rendered.
  await expect(page.getByText("e2e-key", { exact: true })).toHaveCount(0);

  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Audit log" }).click();
  await expect(page.getByText("provider_credential.created")).toBeVisible();
  await expect(page.getByText("provider_credential.updated")).toBeVisible();
});
