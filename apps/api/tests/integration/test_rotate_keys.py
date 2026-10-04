"""Re-encrypting stored secrets with a new master key (python -m app.rotate_keys)."""

from __future__ import annotations

import base64

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select

from app.core import totp
from app.core.crypto import Keyring, SealedSecret, generate_key_spec
from app.models import ProviderCredential, User, WebhookEndpoint
from app.rotate_keys import run
from app.services.credentials import CredentialService
from app.webhooks.delivery import secret_aad
from tests.integration.conftest import RegisterFn, make_settings


async def test_rotation_moves_every_secret_to_the_new_key(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    await client.post(
        "/v1/credentials",
        json={"provider": "openai", "label": "OpenAI", "values": {"api_key": "sk-rotate-me"}},
    )
    await client.post("/v1/webhooks", json={"url": "https://hooks.example.com/x"})
    secret = (await client.post("/v1/account/mfa/setup")).json()["secret"]
    step = totp.current_step()
    await client.post("/v1/account/mfa/enable", json={"code": totp.code_at(secret, step)})

    old = app.state.keyring  # the development key of the test app ("dev")
    old_spec = "dev:" + base64.b64encode(old._keys["dev"]).decode()
    new_spec = generate_key_spec("k2")
    settings = make_settings(encryption_keys=new_spec + "," + old_spec)

    before = await run(settings, check_only=True)
    assert {r.label: r.outdated for r in before} == {
        "provider credentials": 1,
        "tool secrets": 0,
        "webhook signing secrets": 1,
        "two-factor secrets": 1,
    }
    done = await run(settings, check_only=False)
    assert sum(r.rotated for r in done) == 3
    assert sum(r.failed for r in done) == 0
    assert all(r.outdated == 0 for r in await run(settings, check_only=True))

    only_new = Keyring.parse(new_spec)  # the old key can now be removed
    async with app.state.sessionmaker() as db:
        credential = (await db.scalars(select(ProviderCredential))).one()
        assert credential.key_id == "k2"
        sealed = SealedSecret(credential.key_id, credential.wrapped_key, credential.ciphertext)
        assert b"sk-rotate-me" in only_new.open(sealed, CredentialService._aad(credential))
        hook = (await db.scalars(select(WebhookEndpoint))).one()
        hook_secret = only_new.open(
            SealedSecret(hook.key_id, hook.wrapped_key, hook.ciphertext), secret_aad(hook)
        )
        assert hook_secret.startswith(b"whsec_")
        user = (await db.scalars(select(User))).one()
        assert user.totp_key_id == "k2"
        assert user.totp_wrapped_key is not None
        assert user.totp_ciphertext is not None
        sealed_totp = SealedSecret(user.totp_key_id, user.totp_wrapped_key, user.totp_ciphertext)
        assert only_new.open(sealed_totp, b"totp:" + user.id.bytes).decode() == secret


async def test_secrets_without_their_key_are_reported(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    await client.post("/v1/webhooks", json={"url": "https://hooks.example.com/x"})
    # A keyring that lacks the key the secret was sealed with.
    settings = make_settings(encryption_keys=generate_key_spec("k9"))
    reports = {r.label: r for r in await run(settings, check_only=False)}
    assert reports["webhook signing secrets"].failed == 1
    assert reports["webhook signing secrets"].rotated == 0
