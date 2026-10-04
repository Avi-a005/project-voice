import { expect, test } from "@playwright/test";

// A real voice call where the agent calls an HTTP tool, against the local free stack
// (Ollama, speaches/Whisper, Kokoro) and the e2e mock order API. Local only:
//   PV_LOCAL_AI=1 PV_FAKE_MIC_ORDER=/path/to/order-question.wav pnpm e2e e2e/voice-tools-local.spec.ts
// The WAV should ask about an order, e.g. "Can you check where my order A1234 is?"
const fakeMic = process.env.PV_FAKE_MIC_ORDER ?? "";
test.skip(process.env.PV_LOCAL_AI !== "1" || !fakeMic, "Needs local AI services and PV_FAKE_MIC_ORDER.");
test.use({
  permissions: ["microphone"],
  launchOptions: {
    args: [
      "--use-fake-ui-for-media-stream",
      "--use-fake-device-for-media-stream",
      "--use-file-for-fake-audio-capture=" + fakeMic,
      "--autoplay-policy=no-user-gesture-required",
    ],
  },
});

test("the agent calls a tool during a voice call", async ({ page }) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/signup");
  await page.getByLabel("Name", { exact: true }).fill("Voice Tools");
  await page.getByLabel("Work email").fill("voice-tools-" + Date.now() + "@example.com");
  await page.getByLabel("Password").fill("a-very-long-password");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: /workspace/i })).toBeVisible();

  const providers: [RegExp, string, Record<string, string>][] = [
    [/OpenAI-compatible LLM/, "Ollama", { "Base URL": "http://127.0.0.1:11434/v1" }],
    [/Whisper-compatible STT/, "Whisper", { "Base URL": "http://127.0.0.1:8001/v1", Model: "Systran/faster-whisper-base.en" }],
    [/OpenAI-compatible TTS/, "Kokoro", { "Base URL": "http://127.0.0.1:8880/v1", Model: "kokoro" }],
  ];
  for (const [name, label, fields] of providers) {
    await page.goto("/providers");
    await page.getByRole("button", { name: "Add provider" }).first().click();
    await page.getByRole("button", { name }).click();
    await page.getByLabel("Label").fill(label);
    for (const [field, value] of Object.entries(fields)) await page.getByLabel(field, { exact: true }).fill(value);
    await page.getByRole("button", { name: "Save and test" }).click();
    await expect(page.getByText(label, { exact: true })).toBeVisible();
  }

  await page.goto("/tools");
  await page.getByRole("button", { name: "New HTTP tool" }).first().click();
  await page.getByLabel("Name", { exact: true }).fill("lookup_order");
  await page.getByLabel("Description").fill("Look up the delivery status of an order by its order number.");
  await page.getByLabel("Endpoint").fill("http://127.0.0.1:18080/orders/{order_id}");
  await page.getByRole("button", { name: "Add secret header" }).click();
  await page.getByLabel("Secret header 1 name").fill("X-Tool-Key");
  await page.getByLabel("Secret header 1 value").fill("tool-secret");
  await page.getByRole("button", { name: "Create tool" }).click();
  await expect(page.getByText("GET http://127.0.0.1:18080/orders/{order_id}")).toBeVisible();

  await page.goto("/agents");
  await page.getByRole("button", { name: "New agent" }).first().click();
  await page.getByLabel("Agent name").fill("Orders");
  await page.locator("label", { hasText: "Customer support" }).click();
  await page.getByRole("button", { name: "Create agent" }).click();
  await page.getByRole("tab", { name: "Model and voice" }).click();
  await page.getByLabel("Provider").nth(0).selectOption({ label: "Ollama" });
  await page.getByLabel("Model", { exact: true }).fill("qwen3:4b-instruct");
  await page.getByLabel("Provider").nth(1).selectOption({ label: "Kokoro" });
  await page.getByLabel("Voice", { exact: true }).selectOption("af_heart");
  await page.getByLabel("Provider").nth(2).selectOption({ label: "Whisper" });
  await page.getByRole("tab", { name: "Tools" }).click();
  await page.getByRole("checkbox", { name: /lookup_order/ }).check();
  await page.getByRole("button", { name: "Save draft" }).click();
  await expect(page.getByRole("button", { name: "Saved" })).toBeVisible();

  await page.getByRole("tab", { name: "voice", exact: true }).click();
  await page.getByRole("button", { name: "Start voice call" }).click();
  await expect(page.getByText(/order/i).first()).toBeVisible({ timeout: 60_000 });
  const chip = page.getByRole("list", { name: "Tool calls" }).getByText("lookup_order");
  await expect(chip).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(/shipped/i).first()).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Tool calls", { exact: true })).toBeVisible({ timeout: 30_000 });
  if (process.env.PV_SHOT) await page.screenshot({ path: process.env.PV_SHOT });
  await page.getByRole("button", { name: "End" }).click();
});
