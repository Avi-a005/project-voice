import { expect, test } from "@playwright/test";

// Workflow builder end to end: load the example graph, check it, save, then chat
// through it until the End node closes the conversation.
test.skip(
  (process.env.E2E_BASE_URL ?? "").startsWith("https://"),
  "Needs the dev stack: production blocks private-network base URLs.",
);

test("build a workflow and chat through it", async ({ page }) => {
  await page.goto("/signup");
  await page.getByLabel("Name", { exact: true }).fill("Flow Builder");
  await page.getByLabel("Work email").fill("flows-" + Date.now() + "@example.com");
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

  await page.goto("/agents");
  await page.getByRole("button", { name: "New agent" }).first().click();
  await page.getByLabel("Agent name").fill("Front desk");
  await page.locator("label", { hasText: "Customer support" }).click();
  await page.getByRole("button", { name: "Create agent" }).click();
  await page.getByRole("tab", { name: "Model and voice" }).click();
  await page.getByLabel("Provider").first().selectOption({ label: "Local models" });
  await page.getByLabel("Model", { exact: true }).fill("e2e-model-small");

  await page.getByRole("tab", { name: "Workflow" }).click();
  await page.getByRole("button", { name: "Load an example" }).click();
  const canvas = page.getByLabel("Workflow canvas");
  await expect(canvas.getByText("Get name and reason")).toBeVisible();
  await expect(canvas.getByText("Urgent?")).toBeVisible();
  await expect(page.getByText("No problems found.")).toBeVisible();
  await expect(page.getByRole("checkbox", { name: "Use this workflow in conversations" })).toBeChecked();

  // Edit a node in the inspector.
  await canvas.getByText("Wrap up").click();
  await page.getByLabel("Closing line (optional)").fill("Thanks {{caller_name}}, all noted. Goodbye!");

  await expect(page.getByText("No problems found.")).toBeVisible();
  await page.getByRole("button", { name: "Save draft" }).click();
  await expect(page.getByRole("button", { name: "Saved" })).toBeVisible();

  // Problems are reported live while editing; reloading drops the unsaved change.
  await canvas.getByText("Get name and reason").click();
  await page.getByRole("button", { name: "Delete", exact: true }).click();
  await expect(page.getByText(/Error: Start must connect to exactly one node/)).toBeVisible();
  await page.reload();
  await page.getByRole("tab", { name: "Workflow" }).click();
  await expect(page.getByLabel("Workflow canvas").getByText("Get name and reason")).toBeVisible();

  await page.getByRole("button", { name: "Start conversation" }).click();
  await expect(page.getByLabel("Workflow position")).toContainText("Get name and reason");
  await page.getByLabel("Message").fill("Hi, my name is Ava and I am calling about billing");
  await page.getByLabel("Message").press("Enter");
  await expect(page.getByText("Thank you. Thanks Ava, all noted. Goodbye!")).toBeVisible();
  await expect(page.getByLabel("Workflow position")).toContainText("Conversation ended");
  await expect(page.getByLabel("Message")).toBeDisabled();
  await expect(page.getByRole("list", { name: "Tool calls" }).getByText("Wrap up")).toBeVisible();
});
