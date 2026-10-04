import { expect, test } from "@playwright/test";

// Knowledge end to end: create a base, add text, watch it index, search it, and let an
// agent answer with the passages (mock OpenAI-compatible server for chat and embeddings).
test.skip(
  (process.env.E2E_BASE_URL ?? "").startsWith("https://"),
  "Needs the dev stack: production blocks private-network base URLs.",
);

const HANDBOOK = [
  "# Opening hours",
  "",
  "We are open Monday to Friday from 9 am to 6 pm, and on Saturday from 10 am to 2 pm.",
  "",
  "# Prices",
  "",
  "A standard haircut costs 25 dollars. Colouring starts at 60 dollars.",
].join("\n");

test("build a knowledge base and answer from it", async ({ page }) => {
  await page.goto("/signup");
  await page.getByLabel("Name", { exact: true }).fill("Knowledge Builder");
  await page.getByLabel("Work email").fill("kb-" + Date.now() + "@example.com");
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
  await main.getByRole("link", { name: "Knowledge" }).click();
  await page.getByRole("button", { name: "New knowledge base" }).first().click();
  await page.getByLabel("Name", { exact: true }).fill("Salon handbook");
  await page.getByLabel("Embedding provider").selectOption({ label: "Local models" });
  await page.getByLabel("Embedding model").fill("e2e-embed");
  await page.getByRole("button", { name: "Create" }).click();
  await expect(page.getByRole("heading", { name: "Salon handbook" })).toBeVisible();

  await page.getByRole("tab", { name: "Paste text" }).click();
  await page.getByLabel("Title").fill("Handbook");
  await page.getByLabel("Text", { exact: true }).fill(HANDBOOK);
  await page.getByRole("button", { name: "Add text" }).click();
  const documents = page.getByRole("list", { name: "Documents" });
  await expect(documents.getByText("Ready")).toBeVisible({ timeout: 30_000 });

  await page.getByLabel("Question").fill("are you open on saturday");
  await page.getByRole("button", { name: "Search" }).click();
  await expect(page.getByLabel("Search results").getByText("1. Handbook > Opening hours")).toBeVisible();

  await main.getByRole("link", { name: "Agents" }).click();
  await page.getByRole("button", { name: "New agent" }).first().click();
  await page.getByLabel("Agent name").fill("Front desk");
  await page.locator("label", { hasText: "Customer support" }).click();
  await page.getByRole("button", { name: "Create agent" }).click();
  await page.getByRole("tab", { name: "Model and voice" }).click();
  await page.getByLabel("Provider").first().selectOption({ label: "Local models" });
  await page.getByLabel("Model", { exact: true }).fill("e2e-model-small");
  await page.getByRole("tab", { name: "Knowledge" }).click();
  await page.getByRole("checkbox", { name: /Salon handbook/ }).check();
  await page.getByRole("button", { name: "Save draft" }).click();
  await expect(page.getByRole("button", { name: "Saved" })).toBeVisible();

  await page.getByRole("button", { name: "Start conversation" }).click();
  await page.getByLabel("Message").fill("are you open on saturday");
  await page.getByLabel("Message").press("Enter");
  await expect(page.getByText("Happy to help. You said: are you open on saturday")).toBeVisible();
  await expect(page.getByRole("list", { name: "Sources" }).getByText("Handbook > Opening hours")).toBeVisible();
  await expect(page.getByText(/knowledge \d+ ms/)).toBeVisible();
});
