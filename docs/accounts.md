# Accounts, teams and sign-in

How people get into a workspace and how sign-in is protected: invitations, roles, password
reset, two-factor sign-in, sessions and single sign-on.

## Workspaces and roles

A workspace holds agents, providers, tools, knowledge, phone numbers and data. Members of one
workspace cannot see another. One person can belong to several workspaces and switch between
them at the top of the sidebar.

| Role | Can |
|---|---|
| Owner | Everything, including deleting the workspace. A workspace always keeps at least one owner |
| Admin | Members and invitations, API keys, webhooks, providers, phone numbers, campaigns, budgets and settings |
| Member | Create and edit agents, tools and knowledge, run conversations, place calls |
| Viewer | See agents, conversations, calls and analytics; change nothing |

## Inviting people

**Settings → Members → Invite**: enter the email address and choose a role.

* The person gets an email with a link (when email is set up; see
  [deployment.md](deployment.md#email)). The dialog also shows the link, so you can copy it and
  send it yourself.
* The link works once, only for that email address, for `INVITATION_TTL_DAYS` days (default 7).
* New people create their account from the link, even when self-service sign-up is off. People
  who already have an account sign in with the invited email and join.
* **Open invitations** lists invitations not accepted yet: resend (a new link; the old one stops
  working) or revoke them. A workspace can have up to 100 open invitations.

## Password reset

**Forgot password?** on the sign-in page (shown when email is set up) sends a link that works
once, for one hour. Setting a new password signs out every other session of the account. The
page answers the same whether or not the email has an account, so it cannot be used to find
out who has one.

## Two-factor sign-in

**Account → Two-factor sign-in** adds a code from an authenticator app (Google Authenticator,
Microsoft Authenticator, 1Password, Bitwarden, Aegis, ...) to every password sign-in:

1. Click **Turn on**, scan the QR code (or type the secret), and enter the 6-digit code.
2. Save the **10 recovery codes** somewhere safe. Each works once instead of a code, for example
   when the phone is lost. **New recovery codes** replaces them (needs a current code).
3. Turning it off needs your password and a code (or a recovery code).

Codes follow the TOTP standard (30-second steps); a code cannot be used twice. After 5 wrong
codes the sign-in attempt must start again with the password. Code and password checks on the
Account page are limited to 10 a minute per user.

### Requiring it for a workspace

Owners and admins can turn on **Settings → Sign-in security → Require two-factor sign-in**.
Members whose current session did not use two-factor sign-in (or single sign-on) are then asked
to turn it on and sign in again before they can open the workspace. API keys are not affected.

## Sessions

**Account → Sessions** lists every browser signed in to the account: device, address, when it
signed in and how (password, two-factor or single sign-on), and its last activity. Sign out one session, or **Sign out other sessions**. Changing the password also signs
out every other session. Sessions expire after `SESSION_TTL_HOURS` (default 7 days).

## Single sign-on

People can sign in with your organisation's identity provider through OpenID Connect: Keycloak,
Authentik, Microsoft Entra ID, Google Workspace, Okta, Auth0, Zitadel, Dex and others.

### 1. Register the application at the provider

* Application type: web application (confidential client), authorization code flow.
* Redirect URI: `https://YOUR-DOMAIN/api/v1/auth/sso/callback`
* Scopes: `openid email profile`.

### 2. Configure Project Voice (`.env`)

```bash
OIDC_ISSUER=https://login.example.com/realms/company     # the provider's issuer URL
OIDC_CLIENT_ID=project-voice
OIDC_CLIENT_SECRET=...
OIDC_DISPLAY_NAME=Company login                         # text on the sign-in button
OIDC_ALLOWED_DOMAINS=example.com                        # optional: only these email domains
```

Restart with `docker compose up -d`. The sign-in page shows the button.

| Provider | Issuer URL |
|---|---|
| Keycloak | `https://HOST/realms/REALM` |
| Authentik | `https://HOST/application/o/SLUG/` |
| Microsoft Entra ID | `https://login.microsoftonline.com/TENANT-ID/v2.0` (also set `OIDC_REQUIRE_VERIFIED_EMAIL=false`: Entra ID does not send `email_verified`; restrict with `OIDC_ALLOWED_DOMAINS`) |
| Google Workspace | `https://accounts.google.com` (restrict with `OIDC_ALLOWED_DOMAINS`) |
| Okta | `https://YOUR-ORG.okta.com` |

### How accounts are matched

1. A person who signed in with single sign-on before is recognised by the provider's user id.
2. Otherwise an existing account with the same **verified** email is linked to the identity
   (once; it cannot be linked to a second identity).
3. Otherwise a new account is created with its own workspace (`OIDC_ALLOW_SIGNUP=true`, the
   default), or refused with "Ask an admin for an invitation" (`false`). Invitations work with
   single sign-on too: the invited email signs in and joins.

Single sign-on sessions count as strong sign-ins for workspaces that require two-factor
sign-in; the provider is responsible for its own second factor. Set `PASSWORD_LOGIN=false` to
allow single sign-on only.

The flow uses the authorization code with PKCE, a one-time `state` bound to a browser cookie,
and a `nonce`; the ID token's signature is checked against the provider's published keys, and
its issuer, audience and expiry are verified.

### Try it locally

The development setup includes a test provider (Dex):

```bash
docker compose -f infra/compose.dev.yml --profile sso up -d
```

```bash
# apps/api/.env
OIDC_ISSUER=http://127.0.0.1:5556/dex
OIDC_CLIENT_ID=project-voice
OIDC_CLIENT_SECRET=dev-sso-secret-change-me
```

Test user: `sso-user@example.com` / `password`. `http://` issuers are refused in production.

## Audit log

Sign-ins (successful and failed), sign-outs, password changes and resets, two-factor changes,
invitations, single sign-on links and role changes are recorded in **Settings → Audit log**.
