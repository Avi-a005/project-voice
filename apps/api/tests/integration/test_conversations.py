import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.integration import fake_providers
from tests.integration.conftest import RegisterFn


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
    return events


async def _ready_agent(client: AsyncClient, model: str = "llama3.1:8b") -> Any:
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
    agent = (await client.post("/v1/agents", json={"name": "Ava", "template": "booking"})).json()
    config = agent["config"]
    config["llm"] = {"credential_id": credential["id"], "model": model, "max_tokens": 120}
    await client.patch("/v1/agents/" + agent["id"], json={"config": config})
    return agent


async def _start(client: AsyncClient, agent: Any, **body: Any) -> Any:
    response = await client.post("/v1/agents/" + agent["id"] + "/conversations", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _messages_url(conversation: Any) -> str:
    return "/v1/conversations/" + conversation["id"] + "/messages"


async def _send(client: AsyncClient, conversation: Any, text: str) -> list[tuple[str, Any]]:
    response = await client.post(_messages_url(conversation), json={"content": text})
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    return parse_sse(response.text)


def _last_chat() -> Any:
    """Most recent real chat request (ignores one-token warm-up requests)."""
    return [r for r in fake_providers.CHAT_REQUESTS if r["max_tokens"] != 1][-1]


def _text(events: list[tuple[str, Any]]) -> str:
    return "".join(data["text"] for event, data in events if event == "delta")


async def test_conversation_streams_and_persists(client: AsyncClient, register: RegisterFn) -> None:
    await register(client)
    agent = await _ready_agent(client)
    conversation = await _start(client, agent, variables={"business_name": "Glow"})
    assert [m["role"] for m in conversation["messages"]] == ["assistant"]
    assert conversation["messages"][0]["content"].startswith("Hello, this is Glow.")

    events = await _send(client, conversation, "I need a haircut")
    assert events[0][0] == "user"
    assert events[-1][0] == "done"
    assert _text(events) == "You said: I need a haircut"
    metrics = events[-1][1]["message"]["metrics"]
    assert metrics["input_tokens"] == 42
    assert metrics["output_tokens"] == 7
    assert metrics["finish_reason"] == "stop"
    assert metrics["ttft_ms"] >= 0
    assert metrics["total_ms"] >= metrics["ttft_ms"]
    assert metrics["provider"] == "openai_compatible"

    sent = _last_chat()
    system = sent["messages"][0]
    assert system["role"] == "system"
    # The greeting stays an assistant turn after an opening placeholder.
    assert [m["role"] for m in sent["messages"][1:]] == ["user", "assistant", "user"]
    assert sent["messages"][1]["content"] == "(The conversation started.)"
    assert sent["messages"][2]["content"].startswith("Hello, this is Glow.")
    assert sent["max_tokens"] == 120

    await _send(client, conversation, "Tomorrow at 5")
    roles = [m["role"] for m in _last_chat()["messages"]]
    assert roles == ["system", "user", "assistant", "user", "assistant", "user"]

    stored = (await client.get("/v1/conversations/" + conversation["id"])).json()
    expected = ["assistant", "user", "assistant", "user", "assistant"]
    assert [m["role"] for m in stored["messages"]] == expected
    listed = (await client.get("/v1/agents/" + agent["id"] + "/conversations")).json()
    assert listed[0]["message_count"] == 5
    assert listed[0]["preview"] == "I need a haircut"


async def test_reasoning_is_hidden_and_reported(client: AsyncClient, register: RegisterFn) -> None:
    await register(client)
    agent = await _ready_agent(client, model="thinking-model")
    events = await _send(client, await _start(client, agent), "Hi")
    assert _text(events) == "Sure, I can help."
    assert events[-1][1]["message"]["metrics"]["reasoning_chars"] == len("private reasoning")


async def test_provider_failure_becomes_error_event(
    client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    agent = await _ready_agent(client, model="fail-model")
    events = await _send(client, await _start(client, agent), "Hi")
    event, data = events[-1]
    assert event == "error"
    assert data["code"] == "provider_invalid_request"
    assert data["message"] == "model failed to load"


async def test_conversation_is_frozen_at_start(client: AsyncClient, register: RegisterFn) -> None:
    await register(client)
    agent = await _ready_agent(client)
    conversation = await _start(client, agent)
    url = "/v1/agents/" + agent["id"]
    config = (await client.get(url)).json()["config"]
    config["instructions"]["role"] = "Completely different role."
    await client.patch(url, json={"config": config})
    await _send(client, conversation, "Hi")
    system = _last_chat()["messages"][0]["content"]
    assert "Completely different role." not in system
    assert "You book appointments" in system


async def test_published_version_and_unconfigured_agent(
    client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    agent = await _ready_agent(client)
    await client.post("/v1/agents/" + agent["id"] + "/publish", json={})
    conversation = await _start(client, agent, version=1)
    assert conversation["agent_version"] == 1
    missing = await client.post("/v1/agents/" + agent["id"] + "/conversations", json={"version": 9})
    assert missing.status_code == 404

    blank = (await client.post("/v1/agents", json={"name": "Blank"})).json()
    events = await _send(client, await _start(client, blank), "Hi")
    assert events[-1][0] == "error"
    assert events[-1][1]["code"] == "llm_not_configured"


async def test_concurrent_reply_is_rejected(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    conversation = await _start(client, await _ready_agent(client))
    lock = "conversation-reply:" + conversation["id"]
    await app.state.redis.set(lock, "1", ex=30)
    response = await client.post(_messages_url(conversation), json={"content": "Hi"})
    assert response.status_code == 409
    assert response.json()["code"] == "reply_in_progress"
    await app.state.redis.delete(lock)
    assert (await _send(client, conversation, "Hi"))[-1][0] == "done"


async def test_conversations_are_workspace_isolated(make_client: Any, register: RegisterFn) -> None:
    alice, bob = make_client(), make_client()
    await register(alice, email="alice@example.com")
    await register(bob, email="bob@example.com")
    conversation = await _start(alice, await _ready_agent(alice))
    assert (await bob.get("/v1/conversations/" + conversation["id"])).status_code == 404
    response = await bob.post(_messages_url(conversation), json={"content": "Hi"})
    assert response.status_code == 404


async def test_self_hosted_model_is_warmed_up_on_start(
    client: AsyncClient, register: RegisterFn
) -> None:
    import asyncio

    await register(client)
    agent = await _ready_agent(client)
    await _start(client, agent)
    for _ in range(50):
        if fake_providers.CHAT_REQUESTS:
            break
        await asyncio.sleep(0.02)
    warmup = fake_providers.CHAT_REQUESTS[0]
    assert warmup["max_tokens"] == 1
    assert warmup["messages"][0]["role"] == "system"
    assert warmup["model"] == "llama3.1:8b"
