"""Invitations, password reset, two-factor sign-in, sessions and the workspace MFA policy."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator

import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from httpx import AsyncClient

from app.core import totp
from app.mail import Mail, MailError
from app.main import create_app
from tests.integration.conftest import ClientFactory, RegisterFn, make_settings

PASSWORD = "a-very-long-password"


class CapturingMailer:
    def __init__(self) -> None:
        self.configured = True
        self.sent: list[Mail] = []
        self.fail = False

    async def send(self, mail: Mail) -> None:
        if self.fail:
            raise MailError("The mail server refused the message: 550 no")
        self.sent.append(mail)

    def link(self, path: str) -> str:
        match = re.search(rf"https?://\S+{path}\S+", self.sent[-1].text)
        assert match, self.sent[-1].text
        return match.group(0)


@pytest.fixture
async def mailer(app: FastAPI) -> AsyncIterator[CapturingMailer]:
    original = app.state.mailer
    app.state.mailer = CapturingMailer()
    yield app.state.mailer
    app.state.mailer = original


def _token(url: str) -> str:
    return url.rstrip("/").rsplit("/", 1)[-1].split("token=")[-1]


# --- Invitations -----------------------------------------------------------------


async def test_invite_new_person_who_signs_up(
    make_client: ClientFactory, register: RegisterFn, mailer: CapturingMailer
) -> None:
    admin = make_client()
    await register(admin)
    created = await admin.post(
        "/v1/invitations", json={"email": "Grace@Example.com", "role": "admin"}
    )
    assert created.status_code == 201, created.text
    invitation = created.json()
    assert invitation["email"] == "grace@example.com"
    assert invitation["email_sent_at"] is not None
    assert mailer.sent[-1].to == "grace@example.com"
    assert "invited you" in mailer.sent[-1].subject
    url = mailer.link("/invite/")
    assert url == invitation["url"]
    token = _token(url)

    guest = make_client()
    preview = await guest.get(f"/v1/invitation-links/{token}")
    assert preview.status_code == 200
    assert preview.json()["role"] == "admin"
    assert preview.json()["inviter_name"] == "Ada"
    assert preview.json()["account_exists"] is False

    wrong = await guest.post(
        "/v1/auth/register",
        json={
            "email": "mallory@example.com",
            "password": PASSWORD,
            "display_name": "M",
            "invitation_token": token,
        },
    )
    assert wrong.status_code == 403
    joined = await guest.post(
        "/v1/auth/register",
        json={
            "email": "grace@example.com",
            "password": PASSWORD,
            "display_name": "Grace",
            "invitation_token": token,
        },
    )
    assert joined.status_code == 201, joined.text
    workspaces = joined.json()["workspaces"]
    assert [(w["name"], w["role"]) for w in workspaces] == [("Ada's workspace", "admin")]

    # The link works once.
    assert (await guest.get(f"/v1/invitation-links/{token}")).status_code == 404
    assert (await admin.get("/v1/invitations")).json() == []
    members = {m["email"]: m["role"] for m in (await admin.get("/v1/members")).json()}
    assert members["grace@example.com"] == "admin"


async def test_existing_user_accepts_and_email_must_match(
    make_client: ClientFactory, register: RegisterFn, mailer: CapturingMailer
) -> None:
    admin = make_client()
    await register(admin)
    grace = make_client()
    await register(grace, email="grace@example.com", name="Grace")
    other = make_client()
    await register(other, email="other@example.com", name="Other")

    created = (await admin.post("/v1/invitations", json={"email": "grace@example.com"})).json()
    token = _token(created["url"])
    assert (await grace.get(f"/v1/invitation-links/{token}")).json()["account_exists"] is True

    denied = await other.post(f"/v1/invitation-links/{token}/accept")
    assert denied.status_code == 403
    assert denied.json()["code"] == "invitation_email_mismatch"
    accepted = await grace.post(f"/v1/invitation-links/{token}/accept")
    assert accepted.status_code == 200
    assert accepted.json()["role"] == "member"
    me = (await grace.get("/v1/auth/me")).json()
    assert len(me["workspaces"]) == 2


async def test_invitation_rules(
    make_client: ClientFactory, register: RegisterFn, mailer: CapturingMailer
) -> None:
    admin = make_client()
    await register(admin)
    first = await admin.post("/v1/invitations", json={"email": "x@example.com"})
    assert first.status_code == 201
    again = await admin.post("/v1/invitations", json={"email": "x@example.com"})
    assert again.status_code == 409
    assert again.json()["code"] == "invitation_exists"
    member = await admin.post("/v1/invitations", json={"email": "ada@example.com"})
    assert member.json()["code"] == "already_member"

    old_token = _token(first.json()["url"])
    resent = await admin.post(f"/v1/invitations/{first.json()['id']}/resend")
    assert resent.status_code == 200
    assert len(mailer.sent) == 2
    assert (await admin.get(f"/v1/invitation-links/{old_token}")).status_code == 404
    new_token = _token(resent.json()["url"])
    assert (await admin.get(f"/v1/invitation-links/{new_token}")).status_code == 200

    revoked = await admin.delete(f"/v1/invitations/{first.json()['id']}")
    assert revoked.status_code == 204
    assert (await admin.get(f"/v1/invitation-links/{new_token}")).status_code == 404

    mailer.fail = True
    failed = await admin.post("/v1/invitations", json={"email": "y@example.com"})
    assert failed.status_code == 201
    assert failed.json()["email_sent_at"] is None
    assert "550" in failed.json()["email_error"]

    actions = [e["action"] for e in (await admin.get("/v1/audit-logs")).json()["items"]]
    assert {"invitation.created", "invitation.resent", "invitation.revoked"} <= set(actions)


async def test_members_cannot_invite_and_admins_cannot_invite_owners(
    make_client: ClientFactory, register: RegisterFn, mailer: CapturingMailer
) -> None:
    owner = make_client()
    body = await register(owner)
    bob = make_client()
    await register(bob, email="bob@example.com", name="Bob")
    await owner.post("/v1/members", json={"email": "bob@example.com", "role": "admin"})
    bob.headers["x-workspace-id"] = body["workspace_id"]
    owner_invite = await bob.post(
        "/v1/invitations", json={"email": "z@example.com", "role": "owner"}
    )
    assert owner_invite.status_code == 403
    await owner.patch(
        f"/v1/members/{(await bob.get('/v1/auth/me')).json()['user']['id']}",
        json={"role": "member"},
    )
    assert (await bob.post("/v1/invitations", json={"email": "z@example.com"})).status_code == 403


async def test_invitation_bypasses_closed_signup(make_client: ClientFactory) -> None:
    app = create_app(make_settings(allow_signup=False))
    app_mailer = CapturingMailer()
    async with LifespanManager(app):
        app.state.mailer = app_mailer
        owner = make_client(app)
        first = await owner.post(
            "/v1/auth/register",
            json={"email": "first@example.com", "password": PASSWORD, "display_name": "F"},
        )
        owner.headers["x-workspace-id"] = first.json()["workspaces"][0]["id"]
        token = _token(
            (await owner.post("/v1/invitations", json={"email": "n@example.com"})).json()["url"]
        )
        guest = make_client(app)
        joined = await guest.post(
            "/v1/auth/register",
            json={
                "email": "n@example.com",
                "password": PASSWORD,
                "display_name": "N",
                "invitation_token": token,
            },
        )
        assert joined.status_code == 201


# --- Password reset ------------------------------------------------------------------


async def test_password_reset(
    make_client: ClientFactory, register: RegisterFn, mailer: CapturingMailer
) -> None:
    old = make_client()
    await register(old)
    client = make_client()
    unknown = await client.post("/v1/auth/password-reset", json={"email": "nobody@example.com"})
    assert unknown.status_code == 202
    assert mailer.sent == []

    requested = await client.post("/v1/auth/password-reset", json={"email": "ADA@example.com"})
    assert requested.status_code == 202
    token = _token(mailer.link("/reset-password"))
    new_password = "another-long-password"
    done = await client.post(
        "/v1/auth/password-reset/confirm", json={"token": token, "password": new_password}
    )
    assert done.status_code == 204
    reused = await client.post(
        "/v1/auth/password-reset/confirm", json={"token": token, "password": new_password}
    )
    assert reused.status_code == 400
    # Existing sessions were signed out; the new password works.
    assert (await old.get("/v1/auth/me")).status_code == 401
    login = await client.post(
        "/v1/auth/login", json={"email": "ada@example.com", "password": new_password}
    )
    assert login.status_code == 200


# --- Account: password and sessions ------------------------------------------------


async def test_change_password_and_sessions(
    make_client: ClientFactory, register: RegisterFn
) -> None:
    first = make_client(**{"user-agent": "Laptop"})
    await register(first)
    second = make_client(**{"user-agent": "Phone"})
    await second.post("/v1/auth/login", json={"email": "ada@example.com", "password": PASSWORD})
    sessions = (await first.get("/v1/account/sessions")).json()
    assert len(sessions) == 2
    assert [s["user_agent"] for s in sessions if s["current"]] == ["Laptop"]
    other = next(s for s in sessions if not s["current"])

    assert (await first.delete(f"/v1/account/sessions/{other['id']}")).status_code == 204
    assert (await second.get("/v1/auth/me")).status_code == 401

    wrong = await first.post(
        "/v1/account/password", json={"current_password": "nope", "new_password": "x" * 12}
    )
    assert wrong.json()["code"] == "invalid_password"
    third = make_client()
    await third.post("/v1/auth/login", json={"email": "ada@example.com", "password": PASSWORD})
    changed = await first.post(
        "/v1/account/password",
        json={"current_password": PASSWORD, "new_password": "brand-new-password"},
    )
    assert changed.json() == {"other_sessions_signed_out": 1}
    assert (await third.get("/v1/auth/me")).status_code == 401
    assert (await first.get("/v1/auth/me")).status_code == 200

    renamed = await first.patch("/v1/account", json={"display_name": "Ada L."})
    assert renamed.json()["display_name"] == "Ada L."


async def test_password_guesses_with_a_session_are_limited(
    client: AsyncClient, register: RegisterFn
) -> None:
    # A stolen session must not allow guessing the current password at the API rate.
    await register(client)
    statuses = [
        (
            await client.post(
                "/v1/account/password",
                json={"current_password": f"guess-{i}", "new_password": "x" * 12},
            )
        ).status_code
        for i in range(11)
    ]
    assert statuses[:10] == [400] * 10  # wrong current password
    assert statuses[10] == 429
    # The limit is per user and also covers the two-factor endpoints.
    assert (await client.post("/v1/account/mfa/enable", json={"code": "000000"})).status_code == 429


# --- Two-factor sign-in ----------------------------------------------------------------


async def _enable_mfa(client: AsyncClient) -> tuple[str, list[str], int]:
    setup = (await client.post("/v1/account/mfa/setup")).json()
    assert setup["otpauth_uri"].startswith("otpauth://totp/Project%20Voice%3Aada%40example.com?")
    secret = setup["secret"]
    bad = await client.post("/v1/account/mfa/enable", json={"code": "000000"})
    assert bad.status_code == 400
    step = totp.current_step()
    enabled = await client.post("/v1/account/mfa/enable", json={"code": totp.code_at(secret, step)})
    assert enabled.status_code == 200, enabled.text
    return secret, enabled.json()["recovery_codes"], step


async def test_mfa_login_flow(make_client: ClientFactory, register: RegisterFn) -> None:
    owner = make_client()
    await register(owner)
    secret, recovery, used_step = await _enable_mfa(owner)
    assert len(recovery) == 10
    assert (await owner.get("/v1/auth/me")).json()["user"]["mfa_enabled"] is True

    client = make_client()
    step = await client.post(
        "/v1/auth/login", json={"email": "ada@example.com", "password": PASSWORD}
    )
    assert step.status_code == 200
    assert step.json()["mfa_required"] is True
    assert "pv_session" not in client.cookies
    challenge = step.json()["mfa_token"]

    # The enabling code was already used: the same time step is refused.
    reused = await client.post(
        "/v1/auth/mfa/verify",
        json={"mfa_token": challenge, "code": totp.code_at(secret, used_step)},
    )
    assert reused.status_code == 401
    ok = await client.post(
        "/v1/auth/mfa/verify",
        json={"mfa_token": challenge, "recovery_code": recovery[0].upper().replace("-", " ")},
    )
    assert ok.status_code == 200, ok.text
    assert "pv_session" in client.cookies
    sessions = (await client.get("/v1/account/sessions")).json()
    assert {s["auth_method"] for s in sessions} == {"mfa"}  # enabling upgraded the first one

    # A recovery code works once.
    again = make_client()
    challenge2 = (
        await again.post("/v1/auth/login", json={"email": "ada@example.com", "password": PASSWORD})
    ).json()["mfa_token"]
    used = await again.post(
        "/v1/auth/mfa/verify", json={"mfa_token": challenge2, "recovery_code": recovery[0]}
    )
    assert used.status_code == 401


async def test_mfa_challenge_attempt_limit(
    make_client: ClientFactory, register: RegisterFn
) -> None:
    owner = make_client()
    await register(owner)
    await _enable_mfa(owner)
    client = make_client()
    challenge = (
        await client.post("/v1/auth/login", json={"email": "ada@example.com", "password": PASSWORD})
    ).json()["mfa_token"]
    codes = []
    for _ in range(6):
        response = await client.post(
            "/v1/auth/mfa/verify", json={"mfa_token": challenge, "code": "123456"}
        )
        codes.append(response.json()["code"])
    assert codes[:5] == ["invalid_mfa_code"] * 5
    assert codes[5] == "mfa_expired"


async def test_disable_mfa_and_regenerate_codes(
    make_client: ClientFactory, register: RegisterFn
) -> None:
    owner = make_client()
    await register(owner)
    _, recovery, _ = await _enable_mfa(owner)
    regenerated = await owner.post("/v1/account/mfa/recovery-codes", json={"code": "999999"})
    assert regenerated.status_code == 400
    no_password = await owner.post("/v1/account/mfa/disable", json={"recovery_code": recovery[1]})
    assert no_password.json()["code"] == "invalid_password"
    disabled = await owner.post(
        "/v1/account/mfa/disable", json={"password": PASSWORD, "recovery_code": recovery[1]}
    )
    assert disabled.status_code == 204
    login = await make_client().post(
        "/v1/auth/login", json={"email": "ada@example.com", "password": PASSWORD}
    )
    assert login.json()["mfa_required"] is False


async def test_workspace_can_require_mfa(make_client: ClientFactory, register: RegisterFn) -> None:
    owner = make_client()
    body = await register(owner)
    member = make_client()
    await register(member, email="bob@example.com", name="Bob")
    await owner.post("/v1/members", json={"email": "bob@example.com"})
    member.headers["x-workspace-id"] = body["workspace_id"]

    refused = await owner.patch("/v1/workspace", json={"require_mfa": True})
    assert refused.json()["code"] == "mfa_required_for_change"
    await _enable_mfa(owner)
    updated = await owner.patch("/v1/workspace", json={"require_mfa": True})
    assert updated.status_code == 200
    assert updated.json()["require_mfa"] is True

    blocked = await member.get("/v1/agents")
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "workspace_requires_mfa"
    assert (await owner.get("/v1/agents")).status_code == 200
    # API keys are not affected (they are not interactive sign-ins).
    key = (await owner.post("/v1/api-keys", json={"name": "k", "role": "viewer"})).json()["key"]
    api = make_client(authorization=f"Bearer {key}")
    assert (await api.get("/v1/agents")).status_code == 200


async def test_auth_options(client: AsyncClient) -> None:
    options = (await client.get("/v1/auth/options")).json()
    assert options == {
        "password_login": True,
        "signup": True,
        "sso": False,
        "sso_display_name": None,
        "email": False,
    }
