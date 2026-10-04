import { createHmac } from "node:crypto";

import { expect, test, type Page } from "@playwright/test";

// Invitations and two-factor sign-in through the dashboard (works without SMTP:
// the dialog shows the invitation link to share).

const PASSWORD = "a-very-long-password";

function base32Decode(secret: string): Buffer {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const char of secret.replace(/=+$/, "")) bits += alphabet.indexOf(char).toString(2).padStart(5, "0");
  const bytes = bits.match(/.{8}/g) ?? [];
  return Buffer.from(bytes.map((b) => parseInt(b, 2)));
}

/** RFC 6238 code for `offset` steps from now (the API refuses a step twice). */
function totp(secret: string, offset = 0): string {
  const step = Math.floor(Date.now() / 30_000) + offset;
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(step));
  const digest = createHmac("sha1", base32Decode(secret)).update(counter).digest();
  const start = digest[digest.length - 1]! & 0x0f;
  const value = (digest.readUInt32BE(start) & 0x7fffffff) % 1_000_000;
  return value.toString().padStart(6, "0");
}

async function signUp(page: Page, email: string, name: string, workspace: string) {
  await page.goto("/signup");
  await page.getByLabel("Name", { exact: true }).fill(name);
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByLabel("Workspace name").fill(workspace);
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByRole("heading", { name: workspace })).toBeVisible();
}

test("invite a teammate who signs up from the link", async ({ page, browser }) => {
  const stamp = Date.now();
  const invitee = "invitee-" + stamp + "@example.com";
  await signUp(page, "owner-" + stamp + "@example.com", "Owner", "Invite Lab");

  await page.goto("/settings/members");
  await page.getByRole("button", { name: "Invite" }).click();
  await page.getByLabel("Email").fill(invitee);
  await page.getByLabel("Role").selectOption("admin");
  await page.getByRole("button", { name: "Send invitation" }).click();
  const link = await page.getByLabel("Invitation link", { exact: true }).inputValue();
  expect(link).toMatch(/\/invite\/[\w-]+$/);
  await page.getByRole("button", { name: "Done" }).click();
  await expect(page.getByRole("table", { name: "Open invitations" }).getByText(invitee)).toBeVisible();

  const guest = await browser.newContext({ ignoreHTTPSErrors: true });
  const guestPage = await guest.newPage();
  await guestPage.goto(new URL(link).pathname);
  await expect(guestPage.getByRole("heading", { name: "Join Invite Lab" })).toBeVisible();
  await expect(guestPage.getByLabel("Work email")).toHaveValue(invitee);
  await guestPage.getByLabel("Name", { exact: true }).fill("Invitee");
  await guestPage.getByLabel("Password").fill(PASSWORD);
  await guestPage.getByRole("button", { name: "Create account and join" }).click();
  await expect(guestPage.getByRole("heading", { name: "Invite Lab" })).toBeVisible();
  await guest.close();

  await page.reload();
  await expect(page.getByText(invitee)).toBeVisible();
  await expect(page.getByRole("table", { name: "Open invitations" })).toHaveCount(0);
});

test("turn on two-factor sign-in and sign in with a code", async ({ page }) => {
  const email = "mfa-" + Date.now() + "@example.com";
  await signUp(page, email, "Two Factor", "MFA Lab");

  await page.getByRole("link", { name: "Your account" }).click();
  await page.getByRole("button", { name: "Set up two-factor sign-in" }).click();
  await expect(page.getByAltText("QR code for your authenticator app")).toBeVisible();
  const secret = ((await page.getByTestId("mfa-secret").textContent()) ?? "").trim();
  await page.getByLabel("Code").fill(totp(secret));
  await page.getByRole("button", { name: "Turn on" }).click();
  const codes = ((await page.getByTestId("api-key-secret").textContent()) ?? "").trim();
  expect(codes.split("\n")).toHaveLength(10);
  await page.getByRole("button", { name: "I have stored the recovery codes" }).click();
  await expect(page.getByText("On", { exact: true })).toBeVisible();

  await page.getByRole("button", { name: "Sign out" }).click();
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Two-factor sign-in" })).toBeVisible();
  // The enabling code's step was used; the next step's code is accepted (30 s drift window).
  await page.getByLabel("Code").fill(totp(secret, 1));
  await page.getByRole("button", { name: "Verify" }).click();
  await expect(page.getByRole("heading", { name: "MFA Lab" })).toBeVisible();

  await page.getByRole("link", { name: "Your account" }).click();
  const sessions = page.getByRole("table", { name: "Sessions" });
  await expect(sessions.getByText("Two-factor")).toBeVisible();
});

// Needs the dev OpenID provider (docker compose -f infra/compose.dev.yml --profile sso up -d)
// and the API started with its OIDC_* settings (see docs/security.md#single-sign-on).
test("sign in with single sign-on", async ({ page }) => {
  test.skip(!process.env.E2E_SSO, "Set E2E_SSO=1 with the dev OpenID provider running.");
  await page.goto("/login");
  await page.getByRole("link", { name: /Continue with/ }).click();
  await page.getByRole("textbox", { name: /email/i }).fill("sso-user@example.com");
  await page.getByRole("textbox", { name: /password/i }).fill("password");
  await page.getByRole("button", { name: /Login/i }).click();
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
  await page.getByRole("link", { name: "Your account" }).click();
  await expect(page.getByText("Linked to single sign-on")).toBeVisible();
  await expect(page.getByRole("table", { name: "Sessions" }).getByText("Single sign-on").first()).toBeVisible();
});
