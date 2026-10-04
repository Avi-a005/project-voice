import { defineConfig, devices } from "@playwright/test";

// Runs against an already-running stack (`pnpm dev` or the Docker deployment).
const baseURL = process.env.E2E_BASE_URL ?? "http://localhost:3000";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  // Specs share one server (and the dev server compiles pages on demand): run them one at a time.
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  // Sign-up and first page loads can be slow on busy machines (e.g. while Docker builds).
  expect: { timeout: 10_000 },
  reporter: process.env.CI ? "github" : "list",
  use: { baseURL, trace: "retain-on-failure", ignoreHTTPSErrors: true },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  // Local OpenAI-compatible mock used by e2e/providers.spec.ts.
  webServer: {
    command: "node e2e/mock-openai-server.mjs",
    url: "http://127.0.0.1:18080/v1/models",
    reuseExistingServer: true,
  },
});
