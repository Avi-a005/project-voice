"""Workflow conversations end to end through the API with the fake model."""

import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.integration import fake_providers
from tests.integration.conftest import RegisterFn

WORKFLOW = {
    "enabled": True,
    "nodes": [
        {"id": "start", "type": "start", "position": {"x": 0, "y": 0}},
        {
            "id": "name",
            "type": "step",
            "name": "Get name",
            "instructions": "Ask for the caller name.",
            "extract": [{"name": "caller_name", "description": "First name"}],
        },
        {
            "id": "reason",
            "type": "step",
            "name": "Get reason",
            "instructions": "Ask {{caller_name}} why they are calling.",
            "extract": [{"name": "reason"}],
        },
        {
            "id": "bye",
            "type": "end",
            "name": "Goodbye",
            "message": "Thanks {{caller_name}}, goodbye.",
        },
    ],
    "edges": [
        {"id": "e0", "source": "start", "target": "name"},
        {"id": "e1", "source": "name", "target": "reason", "label": "caller said their name"},
        {"id": "e2", "source": "reason", "target": "bye", "label": "caller explained"},
    ],
}


@pytest.fixture(autouse=True)
async def upstream(app: FastAPI) -> AsyncIterator[None]:
    original = app.state.provider_http
    app.state.provider_http = fake_providers.fake_http()
    fake_providers.CHAT_REQUESTS.clear()
    yield
    await app.state.provider_http.aclose()
    app.state.provider_http = original


def parse_sse(body: str) -> list[tuple[str, Any]]:
    events = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return [(k, d) for k, d in events if k != "user"]


async def agent_with(client: AsyncClient, workflow: dict[str, Any]) -> Any:
    credential = (
        await client.post(
            "/v1/credentials",
            json={
                "provider": "openai_compatible",
                "label": "Local",
                "values": {"base_url": "http://llm.internal:11434/v1"},
            },
        )
    ).json()
    agent = (await client.post("/v1/agents", json={"name": "Ava", "template": "support"})).json()
    config = agent["config"] | {
        "llm": {"credential_id": credential["id"], "model": "llama3.1:8b", "max_tokens": 120},
        "workflow": workflow,
    }
    response = await client.patch("/v1/agents/" + agent["id"], json={"config": config})
    assert response.status_code == 200, response.text
    return response.json()


async def send(client: AsyncClient, conversation: Any, text: str) -> list[tuple[str, Any]]:
    response = await client.post(
        "/v1/conversations/" + conversation["id"] + "/messages", json={"content": text}
    )
    assert response.status_code == 200, response.text
    return parse_sse(response.text)


def last_system_prompt() -> str:
    request = [r for r in fake_providers.CHAT_REQUESTS if r["max_tokens"] != 1][-1]
    return str(request["messages"][0]["content"])


async def test_workflow_conversation_moves_through_steps_and_ends(
    client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    agent = await agent_with(client, WORKFLOW)
    started = await client.post("/v1/agents/" + agent["id"] + "/conversations", json={})
    assert started.status_code == 201, started.text
    conversation = started.json()
    assert conversation["workflow_state"]["node_id"] == "name"

    hello = await send(client, conversation, "hello")
    assert [k for k, _ in hello] == ["delta", "delta", "done"]
    assert "## Current step: Get name" in last_system_prompt()

    moved = await send(
        client, conversation, 'TOOL step__caller_said_their_name {"caller_name": "Ava"}'
    )
    kinds = [k for k, _ in moved]
    assert kinds[:2] == ["delta", "workflow"]
    workflow_event = moved[1][1]
    assert workflow_event["node"] == {"id": "reason", "name": "Get reason"}
    assert workflow_event["variables"]["caller_name"] == "Ava"
    # The follow-up round already runs with the new step prompt.
    assert "## Current step: Get reason" in last_system_prompt()
    assert "Ask Ava why they are calling." in last_system_prompt()
    assert moved[-1][1]["message"]["metrics"]["workflow"] == ["Get reason"]

    ended = await send(client, conversation, 'TOOL step__caller_explained {"reason": "billing"}')
    assert [k for k, _ in ended] == ["delta", "workflow", "delta", "done"]
    assert ended[1][1]["ended"] is True
    assert ended[-1][1]["message"]["content"] == "Let me check. Thanks Ava, goodbye."

    again = await client.post(
        "/v1/conversations/" + conversation["id"] + "/messages", json={"content": "hi"}
    )
    assert again.status_code == 409
    assert again.json()["code"] == "conversation_ended"
    final = (await client.get("/v1/conversations/" + conversation["id"])).json()
    assert final["workflow_state"]["ended"] is True
    assert final["ended_at"] is not None
    assert final["workflow_state"]["variables"]["reason"] == "billing"

    # A second conversation that stops at the first step, then the report adds them up.
    await client.post("/v1/agents/" + agent["id"] + "/conversations", json={})
    report = (await client.get("/v1/agents/" + agent["id"] + "/workflow/insights")).json()
    assert (report["conversations"], report["ended"]) == (2, 1)
    nodes = {n["node_id"]: n for n in report["nodes"]}
    assert nodes["name"]["reached"] == 2
    assert nodes["name"]["stopped_here"] == 1
    assert nodes["reason"]["reached"] == 1
    assert sum(e["taken"] for e in report["edges"]) >= 2


async def test_missing_details_keep_the_step(client: AsyncClient, register: RegisterFn) -> None:
    await register(client)
    agent = await agent_with(client, WORKFLOW)
    conversation = (
        await client.post("/v1/agents/" + agent["id"] + "/conversations", json={})
    ).json()
    events = await send(client, conversation, "TOOL step__caller_said_their_name {}")
    workflow_event = next(d for k, d in events if k == "workflow")
    assert workflow_event["ok"] is False
    assert workflow_event["node"]["id"] == "name"


async def test_invalid_workflow_is_reported_and_blocks_use(
    client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    broken = json.loads(json.dumps(WORKFLOW))
    broken["edges"] = broken["edges"][:1]
    agent = await agent_with(client, broken)
    url = "/v1/agents/" + agent["id"]

    issues = (await client.post(url + "/workflow/validate", json={})).json()
    errors = [i for i in issues if i["level"] == "error"]
    assert any(i["node_id"] == "name" and "exit" in i["message"] for i in errors)
    fixed = (await client.post(url + "/workflow/validate", json={"workflow": WORKFLOW})).json()
    assert [i for i in fixed if i["level"] == "error"] == []

    start = await client.post(url + "/conversations", json={})
    assert start.status_code == 422
    assert start.json()["code"] == "workflow_invalid"
    publish = await client.post(url + "/publish", json={})
    assert publish.status_code == 422
    assert "workflow" in publish.json()["detail"]

    disabled = broken | {"enabled": False}
    config = agent["config"] | {"workflow": disabled}
    await client.patch(url, json={"config": config})
    assert (await client.post(url + "/conversations", json={})).status_code == 201


async def test_step_check_moves_on_before_the_reply(
    client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    agent = await agent_with(client, WORKFLOW)
    conversation = (
        await client.post("/v1/agents/" + agent["id"] + "/conversations", json={})
    ).json()
    events = await send(
        client, conversation, 'I am Ava EXIT step__caller_said_their_name {"caller_name": "Ava"}'
    )
    kinds = [k for k, _ in events]
    assert kinds[0] == "workflow"  # decided before the model replied
    assert events[0][1]["node"]["id"] == "reason"
    # The reply was generated in the new step.
    assert "## Current step: Get reason" in last_system_prompt()
    metrics = events[-1][1]["message"]["metrics"]
    assert metrics["step_check_ms"] >= 0
    assert metrics["workflow"] == ["Get reason"]


async def test_step_check_can_be_turned_off(client: AsyncClient, register: RegisterFn) -> None:
    await register(client)
    agent = await agent_with(client, WORKFLOW | {"check_steps": False})
    conversation = (
        await client.post("/v1/agents/" + agent["id"] + "/conversations", json={})
    ).json()
    events = await send(
        client, conversation, 'I am Ava EXIT step__caller_said_their_name {"caller_name": "Ava"}'
    )
    assert "workflow" not in [k for k, _ in events]
    assert "step_check_ms" not in events[-1][1]["message"]["metrics"]
