import { expect, test } from "@playwright/test";

// Full path through the real stack: sign up -> create API key -> use it -> revoke it.
test("sign up, create an API key, authenticate with it, revoke it", async ({ page, request }) => {
  const email = "e2e-" + Date.now() + "@example.com";

  await page.goto("/");
  await expect(page).toHaveURL(/\/login/);
  await page.getByRole("link", { name: "Create an account" }).click();

  await page.getByLabel("Name", { exact: true }).fill("E2E Tester");
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password").fill("a-very-long-password");
  await page.getByLabel("Workspace name").fill("E2E Workspace");
  await page.getByRole("button", { name: "Create account" }).click();

  await expect(page.getByRole("heading", { name: "E2E Workspace" })).toBeVisible();

  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "API keys" }).click();
  await page.getByRole("button", { name: "Create key" }).first().click();
  await page.getByLabel("Name", { exact: true }).fill("e2e-key");
  await page.getByRole("dialog").getByRole("button", { name: "Create key" }).click();

  const secret = (await page.getByTestId("api-key-secret").textContent())?.trim() ?? "";
  expect(secret).toMatch(/^pv_(test|live)_[a-z0-9]{8}_[A-Za-z0-9]{40}$/);
  await page.getByRole("button", { name: "I have stored the key" }).click();

  const me = await request.get("/api/v1/auth/me", {
    headers: { Authorization: "Bearer " + secret },
  });
  expect(me.status()).toBe(200);
  expect((await me.json()).principal_type).toBe("api_key");

  page.once("dialog", (dialog) => dialog.accept());
  await page.getByRole("button", { name: "Revoke" }).click();
  await expect(page.getByText("Revoked")).toBeVisible();

  const after = await request.get("/api/v1/auth/me", {
    headers: { Authorization: "Bearer " + secret },
  });
  expect(after.status()).toBe(401);

  await page.getByRole("navigation", { name: "Main" }).getByRole("link", { name: "Audit log" }).click();
  await expect(page.getByText("api_key.revoked")).toBeVisible();
  await expect(page.getByText("api_key.created")).toBeVisible();
});
