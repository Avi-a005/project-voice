from tests.integration.conftest import ClientFactory, RegisterFn


async def test_actions_are_audited_and_paginated(
    make_client: ClientFactory, register: RegisterFn
) -> None:
    client = make_client()
    await register(client)
    for i in range(3):
        key = (await client.post("/v1/api-keys", json={"name": f"k{i}"})).json()
        await client.delete(f"/v1/api-keys/{key['id']}")

    first = (await client.get("/v1/audit-logs", params={"limit": 4})).json()
    assert len(first["items"]) == 4
    assert first["next_cursor"]
    rest = (await client.get("/v1/audit-logs", params={"cursor": first["next_cursor"]})).json()
    entries = first["items"] + rest["items"]
    actions = [e["action"] for e in entries]
    assert actions.count("api_key.created") == 3
    assert actions.count("api_key.revoked") == 3
    assert "workspace.created" in actions
    assert rest["next_cursor"] is None
    assert len({e["id"] for e in entries}) == len(entries)
    assert all("key" not in e["details"] for e in entries)  # secrets never audited


async def test_invalid_cursor(make_client: ClientFactory, register: RegisterFn) -> None:
    client = make_client()
    await register(client)
    response = await client.get("/v1/audit-logs", params={"cursor": "!!!"})
    assert response.status_code == 400
