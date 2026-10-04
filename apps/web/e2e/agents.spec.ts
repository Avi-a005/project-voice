import { expect, test } from "@playwright/test";

// Agent builder end to end against the local OpenAI-compatible mock
// (browser -> API -> prompt compiler -> adapter -> HTTP -> streamed reply).
test.skip(
  (process.env.E2E_BASE_URL ?? "").startsWith("https://"),
  "Needs the dev stack: production blocks private-network base URLs.",
);

test("build an agent from a template, chat with it, publish it", async ({ page }) => {
  await page.goto("/signup");
  await page.getByLabel("Name", { exact: true }).fill("Agent Builder");
  await page.getByLabel("Work email").fill("agents-" + Date.now() + "@example.com");
  await page.getByLabel("Password").fill("a-very-long-password");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: /workspace/i })).toBeVisible();

  // Connect the local model server.
  await page.goto("/providers");
  await page.getByRole("button", { name: "Add provider" }).first().click();
  await page.getByRole("button", { name: /OpenAI-compatible LLM/ }).click();
  await page.getByLabel("Label").fill("Local models");
  await page.getByLabel("Base URL").fill("http://127.0.0.1:18080/v1");
  await page.getByRole("button", { name: "Save and test" }).click();
  await expect(page.getByText("Verified")).toBeVisible();

  // Create an agent from the booking template.
  const main = page.getByRole("navigation", { name: "Main" });
  await main.getByRole("link", { name: "Agents" }).click();
  await page.getByRole("button", { name: "New agent" }).first().click();
  await page.getByLabel("Agent name").fill("Ava");
  await page.locator("label", { hasText: "Appointment booking" }).click();
  await page.getByRole("button", { name: "Create agent" }).click();
  await expect(page.getByLabel("Role")).toHaveValue(/You book appointments/);

  // Choose the model and save.
  await page.getByRole("tab", { name: "Model and voice" }).click();
  await page.getByLabel("Provider").first().selectOption({ label: "Local models" });
  await page.getByLabel("Model", { exact: true }).fill("e2e-model-small");
  await page.getByRole("button", { name: "Save draft" }).click();
  await expect(page.getByRole("button", { name: "Saved" })).toBeVisible();

  // The final prompt includes the built-in voice rules and filled variables.
  await page.getByRole("button", { name: "View final prompt" }).click();
  await expect(page.getByText(/You are a voice assistant/)).toBeVisible();
  await expect(page.getByText(/Hello, this is \[Your clinic or salon\]/).first()).toBeVisible();
  await page.keyboard.press("Escape");

  // Chat in the playground with a per-conversation variable.
  await page.getByPlaceholder("[Your clinic or salon]").fill("Glow Salon");
  await page.getByRole("button", { name: "Start conversation" }).click();
  await expect(page.getByText("Hello, this is Glow Salon. Would you like to book an appointment?")).toBeVisible();
  await page.getByLabel("Message").fill("I need a haircut");
  await page.getByLabel("Message").press("Enter");
  await expect(page.getByText("Happy to help. You said: I need a haircut")).toBeVisible();
  await expect(page.getByText(/first word \d+ ms/)).toBeVisible();

  // Publish version 1.
  await page.getByRole("button", { name: "Publish" }).click();
  await page.getByLabel("What changed? (optional)").fill("First version");
  await page.getByRole("button", { name: "Publish v1" }).click();
  await expect(page.getByText("Published v1")).toBeVisible();
  await page.getByRole("tab", { name: "Versions" }).click();
  await expect(page.getByText("First version")).toBeVisible();
});
