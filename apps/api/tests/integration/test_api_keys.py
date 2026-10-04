import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import update

from app.models import ApiKey
from tests.integration.conftest import ClientFactory, RegisterFn


async def _create_key(client: AsyncClient, role: str = "member", name: str = "ci") -> Any:
    response = await client.post("/v1/api-keys", json={"name": name, "role": role})
    assert response.status_code == 201, response.text
    return response.json()


async def test_key_lifecycle(make_client: ClientFactory, register: RegisterFn) -> None:
    owner = make_client()
    await register(owner)
    created = await _create_key(owner)
    assert created["key"].startswith("pv_test_" + created["prefix"])

    listed = (await owner.get("/v1/api-keys")).json()
    assert [k["id"] for k in listed] == [created["id"]]
    assert "key" not in listed[0]

    bot = make_client(authorization=f"Bearer {created['key']}")
    me = await bot.get("/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["principal_type"] == "api_key"
    assert me.json()["workspaces"][0]["role"] == "member"

    revoked = await owner.delete(f"/v1/api-keys/{created['id']}")
    assert revoked.status_code == 200
    assert revoked.json()["revoked_at"] is not None
    assert (await bot.get("/v1/auth/me")).status_code == 401


async def test_key_secret_is_not_stored(
    app: FastAPI, make_client: ClientFactory, register: RegisterFn
) -> None:
    owner = make_client()
    await register(owner)
    created = await _create_key(owner)
    async with app.state.sessionmaker() as db:
        key = await db.get(ApiKey, uuid.UUID(created["id"]))
        assert key is not None
        assert created["key"] not in key.key_hash
        assert len(key.key_hash) == 64


async def test_invalid_and_malformed_keys(make_client: ClientFactory, register: RegisterFn) -> None:
    owner = make_client()
    await register(owner)
    created = await _create_key(owner)
    last = created["key"][-1]
    tampered = created["key"][:-1] + ("A" if last != "A" else "B")
    for header in [f"Bearer {tampered}", "Bearer nonsense", "Basic abc", "Bearer"]:
        response = await make_client(authorization=header).get("/v1/auth/me")
        assert response.status_code == 401, header


async def test_expired_key_rejected(
    app: FastAPI, make_client: ClientFactory, register: RegisterFn
) -> None:
    owner = make_client()
    await register(owner)
    created = await _create_key(owner)
    async with app.state.sessionmaker() as db:
        await db.execute(
            update(ApiKey)
            .where(ApiKey.prefix == created["prefix"])
            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await db.commit()
    bot = make_client(authorization=f"Bearer {created['key']}")
    assert (await bot.get("/v1/auth/me")).status_code == 401


async def test_keys_cannot_manage_keys_or_members(
    make_client: ClientFactory, register: RegisterFn
) -> None:
    owner = make_client()
    await register(owner)
    admin_key = await _create_key(owner, role="admin")
    bot = make_client(authorization=f"Bearer {admin_key['key']}")
    response = await bot.post("/v1/api-keys", json={"name": "escalate", "role": "admin"})
    assert response.status_code == 403
    assert response.json()["code"] == "user_session_required"
    assert (await bot.post("/v1/members", json={"email": "x@example.com"})).status_code == 403


async def test_key_role_is_enforced(make_client: ClientFactory, register: RegisterFn) -> None:
    owner = make_client()
    await register(owner)
    viewer = await _create_key(owner, role="viewer")
    bot = make_client(authorization=f"Bearer {viewer['key']}")
    assert (await bot.get("/v1/workspace")).status_code == 200
    response = await bot.patch("/v1/workspace", json={"name": "nope"})
    assert response.status_code == 403
    assert response.json()["code"] == "insufficient_role"


async def test_owner_role_key_not_allowed(make_client: ClientFactory, register: RegisterFn) -> None:
    owner = make_client()
    await register(owner)
    response = await owner.post("/v1/api-keys", json={"name": "x", "role": "owner"})
    assert response.status_code == 422
