import { expect, test } from "@playwright/test";

// Usage metering to analytics: a text conversation (mock OpenAI-compatible server
// reports 120 input and 9 output tokens per reply), prices on the provider, and the
// Analytics page with activity, usage and the estimated cost.
test.skip(
  (process.env.E2E_BASE_URL ?? "").startsWith("https://"),
  "Needs the dev stack: production blocks private-network base URLs.",
);

test("usage, prices and the analytics page", async ({ page }) => {
  await page.goto("/signup");
  await page.getByLabel("Name", { exact: true }).fill("Analyst");
  await page.getByLabel("Work email").fill("analytics-" + Date.now() + "@example.com");
  await page.getByLabel("Password").fill("a-very-long-password");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: /workspace/i })).toBeVisible();

  await page.goto("/providers");
  await page.getByRole("button", { name: "Add provider" }).first().click();
  await page.getByRole("button", { name: /OpenAI-compatible LLM/ }).click();
  await page.getByLabel("Label").fill("Local models");
  await page.getByLabel("Base URL").fill("http://127.0.0.1:18080/v1");
  await page.getByRole("button", { name: "Save and test" }).click();
  await expect(page.getByText("Verified")).toBeVisible();

  const main = page.getByRole("navigation", { name: "Main" });
  await main.getByRole("link", { name: "Agents" }).click();
  await page.getByRole("button", { name: "New agent" }).first().click();
  await page.getByLabel("Agent name").fill("Front desk");
  await page.locator("label", { hasText: "Customer support" }).click();
  await page.getByRole("button", { name: "Create agent" }).click();
  await page.getByRole("tab", { name: "Model and voice" }).click();
  await page.getByLabel("Provider").first().selectOption({ label: "Local models" });
  await page.getByLabel("Model", { exact: true }).fill("e2e-model-small");
  await page.getByRole("button", { name: "Save draft" }).click();
  await expect(page.getByRole("button", { name: "Saved" })).toBeVisible();
  await page.getByRole("button", { name: "Start conversation" }).click();
  await page.getByLabel("Message").fill("hello there");
  await page.getByLabel("Message").press("Enter");
  await expect(page.getByText("You said: hello there")).toBeVisible();

  // Before prices: usage is shown, the cost is marked as incomplete.
  await main.getByRole("link", { name: "Analytics" }).click();
  await expect(page.getByRole("heading", { name: "Analytics" })).toBeVisible();
  await expect(page.getByText("120 in / 9 out tokens")).toBeVisible();
  await expect(page.getByText(/Not included in the cost: openai_compatible llm/)).toBeVisible();
  await expect(page.getByRole("link", { name: "Front desk" })).toBeVisible();

  // Set prices: $1 per 1M input tokens, $2 per 1M output tokens.
  await main.getByRole("link", { name: "Providers" }).click();
  await page.getByRole("button", { name: "Prices for Local models" }).click();
  await page.getByLabel("Input tokens (per 1M tokens)").fill("1");
  await page.getByLabel("Output tokens (per 1M tokens)").fill("2");
  await page.getByRole("button", { name: "Save prices" }).click();
  await expect(page.getByRole("dialog")).toBeHidden();

  await main.getByRole("link", { name: "Analytics" }).click();
  // 120 x $1/1M + 9 x $2/1M = $0.000138
  await expect(page.getByText("All usage priced")).toBeVisible();
  await expect(page.getByText("$0.00014").first()).toBeVisible();
  await page.getByRole("radio", { name: "Last 7 days" }).click();
  await page.getByRole("button", { name: "Show table" }).first().click();
  await expect(page.getByRole("table", { name: /Conversations per day/ })).toBeVisible();
  if (process.env.PV_SHOT_DIR) await page.screenshot({ path: process.env.PV_SHOT_DIR + "/analytics.png", fullPage: true });
});
