"""Workspace isolation: nothing in workspace A is reachable with B's credentials."""

from tests.integration.conftest import ClientFactory, RegisterFn


async def test_user_cannot_select_foreign_workspace(
    make_client: ClientFactory, register: RegisterFn
) -> None:
    alice, bob = make_client(), make_client()
    a = await register(alice, email="alice@example.com", name="Alice")
    await register(bob, email="bob@example.com", name="Bob")

    bob.headers["x-workspace-id"] = a["workspace_id"]
    for path in ["/v1/workspace", "/v1/members", "/v1/api-keys", "/v1/audit-logs"]:
        response = await bob.get(path)
        assert response.status_code == 404, path

    listed = (await bob.get("/v1/workspaces")).json()
    assert a["workspace_id"] not in [w["id"] for w in listed]


async def test_api_key_bound_to_its_workspace(
    make_client: ClientFactory, register: RegisterFn
) -> None:
    alice, bob = make_client(), make_client()
    a = await register(alice, email="alice@example.com", name="Alice")
    b = await register(bob, email="bob@example.com", name="Bob")
    key = (await alice.post("/v1/api-keys", json={"name": "k", "role": "admin"})).json()["key"]

    bot = make_client(authorization=f"Bearer {key}")
    response = await bot.get("/v1/workspace", headers={"x-workspace-id": b["workspace_id"]})
    assert response.status_code == 403
    assert response.json()["code"] == "workspace_mismatch"

    assert [w["id"] for w in (await bot.get("/v1/workspaces")).json()] == [a["workspace_id"]]
    entries = (await bot.get("/v1/audit-logs")).json()["items"]
    assert entries
    assert all(e["actor_id"] != b["user"]["id"] for e in entries)


async def test_missing_or_invalid_workspace_header(
    make_client: ClientFactory, register: RegisterFn
) -> None:
    client = make_client()
    await register(client)
    del client.headers["x-workspace-id"]
    assert (await client.get("/v1/workspace")).json()["code"] == "workspace_required"
    client.headers["x-workspace-id"] = "not-a-uuid"
    assert (await client.get("/v1/workspace")).status_code == 404
