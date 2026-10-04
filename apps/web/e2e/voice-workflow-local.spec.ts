import { expect, test } from "@playwright/test";

// A real voice call that follows a workflow to its End node, against the local free
// stack (Ollama, speaches/Whisper, Kokoro). Local only:
//   PV_LOCAL_AI=1 PV_FAKE_MIC_NAME=/path/to/name-and-reason.wav pnpm e2e e2e/voice-workflow-local.spec.ts
// The WAV should say a name and a reason, e.g. "My name is Ava, and I am calling about my billing."
const fakeMic = process.env.PV_FAKE_MIC_NAME ?? "";
test.skip(process.env.PV_LOCAL_AI !== "1" || !fakeMic, "Needs local AI services and PV_FAKE_MIC_NAME.");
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

test("a voice call follows the workflow to its end", async ({ page }) => {
  test.setTimeout(240_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/signup");
  await page.getByLabel("Name", { exact: true }).fill("Voice Flow");
  await page.getByLabel("Work email").fill("voice-flow-" + Date.now() + "@example.com");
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

  await page.goto("/agents");
  await page.getByRole("button", { name: "New agent" }).first().click();
  await page.getByLabel("Agent name").fill("Front desk");
  await page.locator("label", { hasText: "Customer support" }).click();
  await page.getByRole("button", { name: "Create agent" }).click();
  await page.getByRole("tab", { name: "Model and voice" }).click();
  await page.getByLabel("Provider").nth(0).selectOption({ label: "Ollama" });
  await page.getByLabel("Model", { exact: true }).fill("qwen3:4b-instruct");
  await page.getByLabel("Provider").nth(1).selectOption({ label: "Kokoro" });
  await page.getByLabel("Voice", { exact: true }).selectOption("af_heart");
  await page.getByLabel("Provider").nth(2).selectOption({ label: "Whisper" });
  await page.getByRole("tab", { name: "Workflow" }).click();
  await page.getByRole("button", { name: "Load an example" }).click();
  await expect(page.getByText("No problems found.")).toBeVisible();
  await page.getByRole("button", { name: "Save draft" }).click();
  await expect(page.getByRole("button", { name: "Saved" })).toBeVisible();

  await page.getByRole("tab", { name: "voice", exact: true }).click();
  await page.getByRole("button", { name: "Start voice call" }).click();
  await expect(page.getByText(/billing/i).first()).toBeVisible({ timeout: 90_000 });
  await expect(page.getByText("Wrap up")).toBeVisible({ timeout: 90_000 });
  await expect(page.getByText(/Thanks Ava/i).first()).toBeVisible({ timeout: 60_000 });
  await expect(page.getByRole("button", { name: "Call again" })).toBeVisible({ timeout: 60_000 });
  if (process.env.PV_SHOT) await page.screenshot({ path: process.env.PV_SHOT });
});
