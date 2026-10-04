import { expect, test } from "@playwright/test";

// Real voice call in Chromium with a WAV file as the microphone, against the
// local free stack (Ollama, speaches/Whisper, Kokoro). Local only:
//   PV_LOCAL_AI=1 PV_FAKE_MIC=/path/to/speech.wav pnpm e2e e2e/voice-local.spec.ts
const fakeMic = process.env.PV_FAKE_MIC ?? "";
test.skip(process.env.PV_LOCAL_AI !== "1" || !fakeMic, "Needs local AI services and PV_FAKE_MIC.");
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

test("talk to an agent in the browser", async ({ page }) => {
  test.setTimeout(180_000);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/signup");
  await page.getByLabel("Name", { exact: true }).fill("Voice Tester");
  await page.getByLabel("Work email").fill("voice-ui-" + Date.now() + "@example.com");
  await page.getByLabel("Password").fill("a-very-long-password");
  await page.getByLabel("Workspace name").fill("Glow Hair Salon");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: "Glow Hair Salon" })).toBeVisible();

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
  await page.getByLabel("Agent name").fill("Ava");
  await page.locator("label", { hasText: "Appointment booking" }).click();
  await page.getByRole("button", { name: "Create agent" }).click();
  await page.getByRole("tab", { name: "Model and voice" }).click();
  await page.getByLabel("Provider").nth(0).selectOption({ label: "Ollama" });
  await page.getByLabel("Model", { exact: true }).fill("qwen3:4b-instruct");
  await page.getByLabel("Provider").nth(1).selectOption({ label: "Kokoro" });
  await page.getByLabel("Voice", { exact: true }).selectOption("af_heart");
  await page.getByLabel("Provider").nth(2).selectOption({ label: "Whisper" });
  await page.getByRole("tab", { name: "Variables" }).click();
  await page.getByLabel("Default value").fill("Glow Hair Salon");
  await page.getByRole("button", { name: "Save draft" }).click();
  await expect(page.getByRole("button", { name: "Saved" })).toBeVisible();

  await page.getByRole("tab", { name: "voice", exact: true }).click();
  await page.getByRole("button", { name: "Start voice call" }).click();
  await expect(page.getByText(/book a haircut for Monday/i)).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("You stop talking to agent speaks")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText(/Ravi/).first()).toBeVisible({ timeout: 60_000 });
  if (process.env.PV_SHOT) await page.screenshot({ path: process.env.PV_SHOT });
  await page.getByRole("button", { name: "End" }).click();
  await expect(page.getByRole("button", { name: "Call again" })).toBeVisible();
});
