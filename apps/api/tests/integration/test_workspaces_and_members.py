from tests.integration.conftest import ClientFactory, RegisterFn


async def test_workspace_crud(make_client: ClientFactory, register: RegisterFn) -> None:
    client = make_client()
    await register(client)
    created = await client.post("/v1/workspaces", json={"name": "Research Lab"})
    assert created.status_code == 201
    ws = created.json()
    assert ws["role"] == "owner"
    assert ws["member_count"] == 1
    assert ws["slug"].startswith("research-lab-")

    client.headers["x-workspace-id"] = ws["id"]
    renamed = await client.patch("/v1/workspace", json={"name": "Lab"})
    assert renamed.json()["name"] == "Lab"
    assert len((await client.get("/v1/workspaces")).json()) == 2

    assert (await client.delete("/v1/workspace")).status_code == 204
    assert (await client.get("/v1/workspace")).status_code == 404
    assert len((await client.get("/v1/workspaces")).json()) == 1


async def test_member_management_rules(make_client: ClientFactory, register: RegisterFn) -> None:
    alice, bob = make_client(), make_client()
    a = await register(alice, email="alice@example.com", name="Alice")
    b = await register(bob, email="bob@example.com", name="Bob")
    alice_id, bob_id = a["user"]["id"], b["user"]["id"]

    unknown = await alice.post("/v1/members", json={"email": "ghost@example.com"})
    assert unknown.status_code == 404

    added = await alice.post("/v1/members", json={"email": "BOB@example.com", "role": "member"})
    assert added.status_code == 201
    assert added.json()["role"] == "member"
    assert (await alice.post("/v1/members", json={"email": "bob@example.com"})).status_code == 409

    bob.headers["x-workspace-id"] = a["workspace_id"]
    assert (await bob.get("/v1/workspace")).json()["role"] == "member"
    assert (await bob.post("/v1/members", json={"email": "alice@example.com"})).status_code == 403

    promoted = await alice.patch(f"/v1/members/{bob_id}", json={"role": "admin"})
    assert promoted.json()["role"] == "admin"
    # Admins cannot grant ownership or modify owners.
    assert (await bob.patch(f"/v1/members/{bob_id}", json={"role": "owner"})).status_code == 403
    assert (await bob.delete(f"/v1/members/{alice_id}")).status_code == 403

    # The last owner cannot leave.
    last = await alice.delete(f"/v1/members/{alice_id}")
    assert last.status_code == 400
    assert last.json()["code"] == "last_owner"

    assert (await bob.delete(f"/v1/members/{bob_id}")).status_code == 204
    assert (await bob.get("/v1/workspace")).status_code == 404
    members = (await alice.get("/v1/members")).json()
    assert [m["email"] for m in members] == ["alice@example.com"]


async def test_viewer_permissions(make_client: ClientFactory, register: RegisterFn) -> None:
    alice, bob = make_client(), make_client()
    a = await register(alice, email="alice@example.com")
    await register(bob, email="bob@example.com")
    await alice.post("/v1/members", json={"email": "bob@example.com", "role": "viewer"})
    bob.headers["x-workspace-id"] = a["workspace_id"]
    assert (await bob.get("/v1/members")).status_code == 200
    assert (await bob.patch("/v1/workspace", json={"name": "x"})).status_code == 403
    assert (await bob.get("/v1/api-keys")).status_code == 403
