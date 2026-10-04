from typing import Any

from httpx import AsyncClient

from tests.integration.conftest import ClientFactory, RegisterFn


async def _credential(client: AsyncClient, provider: str = "openai_compatible") -> Any:
    values = (
        {"base_url": "http://llm.internal:11434/v1"}
        if provider == "openai_compatible"
        else {"api_key": "xi-good-key-123456"}
    )
    response = await client.post(
        "/v1/credentials", json={"provider": provider, "label": provider, "values": values}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _agent(client: AsyncClient, template: str | None = "booking") -> Any:
    response = await client.post("/v1/agents", json={"name": "Ava", "template": template})
    assert response.status_code == 201, response.text
    return response.json()


async def test_templates_and_create_from_template(
    client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    templates = (await client.get("/v1/agent-templates")).json()
    assert {t["slug"] for t in templates} == {
        "receptionist", "support", "booking", "lead-qualification",
    }  # fmt: skip
    agent = await _agent(client)
    assert agent["config"]["instructions"]["role"].startswith("You book appointments")
    assert agent["latest_version"] is None
    assert agent["has_unpublished_changes"] is True
    blank = await _agent(client, template=None)
    assert blank["config"]["instructions"]["role"] == ""
    bad = await client.post("/v1/agents", json={"name": "X", "template": "nope"})
    assert bad.status_code == 422


async def test_update_validates_credential_references(
    make_client: ClientFactory, register: RegisterFn
) -> None:
    alice, bob = make_client(), make_client()
    await register(alice, email="alice@example.com")
    await register(bob, email="bob@example.com")
    agent = await _agent(alice)
    config = agent["config"]

    foreign = await _credential(bob)
    config["llm"] = {"credential_id": foreign["id"], "model": "m"}
    response = await alice.patch(f"/v1/agents/{agent['id']}", json={"config": config})
    assert response.status_code == 422
    assert response.json()["code"] == "credential_not_found"

    tts_only = await _credential(alice, provider="elevenlabs")
    config["llm"] = {"credential_id": tts_only["id"], "model": "m"}
    response = await alice.patch(f"/v1/agents/{agent['id']}", json={"config": config})
    assert response.json()["code"] == "capability_unsupported"

    own = await _credential(alice)
    config["llm"] = {"credential_id": own["id"], "model": "llama3.1:8b", "max_tokens": 200}
    updated = (await alice.patch(f"/v1/agents/{agent['id']}", json={"config": config})).json()
    assert updated["config"]["llm"]["model"] == "llama3.1:8b"


async def test_publish_versions_and_restore(client: AsyncClient, register: RegisterFn) -> None:
    await register(client)
    agent = await _agent(client)
    url = f"/v1/agents/{agent['id']}"

    blocked = await client.post(url + "/publish", json={})
    assert blocked.status_code == 422
    assert blocked.json()["code"] == "agent_not_publishable"

    credential = await _credential(client)
    config = agent["config"]
    config["llm"] = {"credential_id": credential["id"], "model": "llama3.1:8b"}
    config["instructions"]["role"] = "Version one role for {{business_name}}."
    await client.patch(url, json={"config": config})
    v1 = (await client.post(url + "/publish", json={"note": "first"})).json()
    assert v1["version"] == 1
    assert (await client.get(url)).json()["has_unpublished_changes"] is False

    config["instructions"]["role"] = "Version two role."
    await client.patch(url, json={"config": config})
    assert (await client.get(url)).json()["has_unpublished_changes"] is True
    assert (await client.post(url + "/publish", json={})).json()["version"] == 2
    versions = (await client.get(url + "/versions")).json()
    assert [v["version"] for v in versions] == [2, 1]

    restored = (await client.post(url + "/versions/1/restore")).json()
    assert restored["config"]["instructions"]["role"] == "Version one role for {{business_name}}."
    assert restored["latest_version"] == 2

    config["instructions"]["role"] = "Uses {{missing_var}}."
    await client.patch(url, json={"config": config})
    blocked = await client.post(url + "/publish", json={})
    assert "missing_var" in blocked.json()["detail"]


async def test_prompt_preview(client: AsyncClient, register: RegisterFn) -> None:
    await register(client)
    agent = await _agent(client)
    url = f"/v1/agents/{agent['id']}/prompt-preview"
    preview = (await client.post(url, json={"variables": {"business_name": "Glow Salon"}})).json()
    assert (
        preview["first_message"]
        == "Hello, this is Glow Salon. Would you like to book an appointment?"
    )
    assert preview["system_prompt"].startswith("You are a voice assistant.")
    assert preview["variables"]["business_name"] == "Glow Salon"
    unknown = await client.post(url, json={"variables": {"nope": "x"}})
    assert unknown.status_code == 422


async def test_roles_and_isolation(make_client: ClientFactory, register: RegisterFn) -> None:
    alice, bob = make_client(), make_client()
    a = await register(alice, email="alice@example.com")
    await register(bob, email="bob@example.com")
    agent = await _agent(alice)
    assert (await bob.get(f"/v1/agents/{agent['id']}")).status_code == 404

    await alice.post("/v1/members", json={"email": "bob@example.com", "role": "viewer"})
    bob.headers["x-workspace-id"] = a["workspace_id"]
    assert (await bob.get("/v1/agents")).status_code == 200
    assert (await bob.post("/v1/agents", json={"name": "x"})).status_code == 403
    assert (await bob.patch(f"/v1/agents/{agent['id']}", json={"name": "y"})).status_code == 403

    bob_id = (await bob.get("/v1/auth/me")).json()["user"]["id"]
    await alice.patch(f"/v1/members/{bob_id}", json={"role": "member"})
    assert (await bob.patch(f"/v1/agents/{agent['id']}", json={"name": "y"})).status_code == 200
    assert (await bob.delete(f"/v1/agents/{agent['id']}")).status_code == 403
    assert (await alice.delete(f"/v1/agents/{agent['id']}")).status_code == 204
