import { expect, test } from "@playwright/test";

// Every page renders under the Content Security Policy without violations.
test("pages load under the content security policy", async ({ page }) => {
  const violations: string[] = [];
  page.on("console", (message) => {
    if (/Content Security Policy|Refused to/i.test(message.text())) violations.push(message.text());
  });
  const response = await page.goto("/login");
  expect(response?.headers()["content-security-policy"]).toContain("'nonce-");
  await page.getByRole("link", { name: "Create an account" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Csp Tester");
  await page.getByLabel("Work email").fill("csp-" + Date.now() + "@example.com");
  await page.getByLabel("Password").fill("a-very-long-password");
  await page.getByLabel("Workspace name").fill("CSP Lab");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: "CSP Lab" })).toBeVisible();
  for (const path of ["/agents", "/analytics", "/phone", "/knowledge", "/tools", "/settings/members", "/account"]) {
    await page.goto(path);
    await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
  }
  expect(violations).toEqual([]);
});
