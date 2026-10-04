import { expect, test } from "@playwright/test";

// Tools end to end: create an HTTP tool with a secret header, test it, attach it
// to an agent and watch the agent call it from the playground.
test.skip(
  (process.env.E2E_BASE_URL ?? "").startsWith("https://"),
  "Needs the dev stack: production blocks private-network tool URLs.",
);

test("create, test and use an HTTP tool", async ({ page }) => {
  await page.goto("/signup");
  await page.getByLabel("Name", { exact: true }).fill("Tool Builder");
  await page.getByLabel("Work email").fill("tools-" + Date.now() + "@example.com");
  await page.getByLabel("Password").fill("a-very-long-password");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: /workspace/i })).toBeVisible();

  // A model to drive the agent.
  await page.goto("/providers");
  await page.getByRole("button", { name: "Add provider" }).first().click();
  await page.getByRole("button", { name: /OpenAI-compatible LLM/ }).click();
  await page.getByLabel("Label").fill("Local models");
  await page.getByLabel("Base URL").fill("http://127.0.0.1:18080/v1");
  await page.getByRole("button", { name: "Save and test" }).click();
  await expect(page.getByText("Verified")).toBeVisible();

  // Create the tool.
  const main = page.getByRole("navigation", { name: "Main" });
  await main.getByRole("link", { name: "Tools" }).click();
  await page.getByRole("button", { name: "New HTTP tool" }).first().click();
  await page.getByLabel("Name", { exact: true }).fill("lookup_order");
  await page.getByLabel("Description").fill("Look up the status of an order by its number.");
  await page.getByLabel("Endpoint").fill("http://127.0.0.1:18080/orders/{order_id}");
  await page.getByRole("button", { name: "Add secret header" }).click();
  await page.getByLabel("Secret header 1 name").fill("X-Tool-Key");
  await page.getByLabel("Secret header 1 value").fill("tool-secret");
  await page.getByRole("button", { name: "Create tool" }).click();
  await expect(page.getByText("GET http://127.0.0.1:18080/orders/{order_id}")).toBeVisible();

  // Test it: the secret header is sent and the result is shown.
  await page.getByRole("button", { name: "Test" }).click();
  await page.getByLabel("Arguments (JSON)").fill('{"order_id": "B7"}');
  await page.getByRole("button", { name: "Run" }).click();
  const result = page.getByRole("region", { name: "Result" });
  await expect(result.getByText("Succeeded")).toBeVisible();
  await expect(result.getByText('{"order":"B7","status":"shipped"}')).toBeVisible();
  await page.keyboard.press("Escape");

  // Attach it to an agent and chat.
  await main.getByRole("link", { name: "Agents" }).click();
  await page.getByRole("button", { name: "New agent" }).first().click();
  await page.getByLabel("Agent name").fill("Orders");
  await page.locator("label", { hasText: "Customer support" }).click();
  await page.getByRole("button", { name: "Create agent" }).click();
  await page.getByRole("tab", { name: "Model and voice" }).click();
  await page.getByLabel("Provider").first().selectOption({ label: "Local models" });
  await page.getByLabel("Model", { exact: true }).fill("e2e-model-small");
  await page.getByRole("tab", { name: "Tools" }).click();
  await page.getByRole("checkbox", { name: /lookup_order/ }).check();
  await page.getByRole("button", { name: "Save draft" }).click();
  await expect(page.getByRole("button", { name: "Saved" })).toBeVisible();

  await page.getByRole("button", { name: "Start conversation" }).click();
  await page.getByLabel("Message").fill("Where is my order?");
  await page.getByLabel("Message").press("Enter");
  await expect(page.getByText(/One moment\. Order status: \{"order":"A1","status":"shipped"\}/)).toBeVisible();
  await expect(page.getByRole("list", { name: "Tool calls" }).getByText("lookup_order")).toBeVisible();

  // The call is traced on the Tools page.
  await main.getByRole("link", { name: "Tools" }).click();
  await expect(page.getByText("chat", { exact: true })).toBeVisible();
});
