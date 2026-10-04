"""The Python SDK against the real app, authenticated with an API key."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from projectvoice import AsyncProjectVoice, AuthenticationError, NotFoundError, ValidationError

from tests.integration import fake_providers
from tests.integration.conftest import RegisterFn


@pytest.fixture(autouse=True)
async def upstream(app: FastAPI) -> AsyncIterator[None]:
    original = app.state.provider_http
    app.state.provider_http = fake_providers.fake_http()
    yield
    app.state.provider_http = original


async def _sdk(app: FastAPI, client: AsyncClient, register: RegisterFn) -> AsyncProjectVoice:
    await register(client)
    created = await client.post("/v1/api-keys", json={"name": "SDK", "role": "admin"})
    assert created.status_code == 201, created.text
    return AsyncProjectVoice(
        api_key=created.json()["key"],
        base_url="http://test",
        http_client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app)),
    )


async def test_sdk_end_to_end(app: FastAPI, client: AsyncClient, register: RegisterFn) -> None:
    pv = await _sdk(app, client, register)
    async with pv:
        credential = await pv.create_credential(
            {
                "provider": "openai_compatible",
                "label": "Models",
                "values": {"base_url": "http://llm.internal:11434/v1"},
            }
        )
        agent = await pv.create_agent({"name": "Ava", "template": "booking"})  # type: ignore[typeddict-item]
        config = agent["config"]
        config["llm"] = {"credential_id": credential["id"], "model": "m"}
        await pv.update_agent(agent["id"], {"config": config})
        assert [a["name"] for a in await pv.list_agents()] == ["Ava"]

        conversation = await pv.start_conversation(
            agent["id"], {"variables": {"business_name": "Glow"}}
        )
        assert conversation["messages"][0]["content"].startswith("Hello, this is Glow")
        events = [e async for e in pv.send_message(conversation["id"], {"content": "hi there"})]
        assert events[0].event == "user"
        assert events[-1].event == "done"
        text = "".join(e.data["text"] for e in events if e.event == "delta")
        assert text == "You said: hi there"
        stored = await pv.get_conversation(conversation["id"])
        assert [m["role"] for m in stored["messages"]] == ["assistant", "user", "assistant"]

        again = await pv.start_conversation(agent["id"], {}, idempotency_key="same-1")
        repeat = await pv.start_conversation(agent["id"], {}, idempotency_key="same-1")
        assert again["id"] == repeat["id"]

        report = await pv.get_analytics(days=7)
        assert report["conversations"]["total"] == 2
        assert report["usage"][0]["input_tokens"] == 42

        hook = await pv.create_webhook({"url": "https://hooks.example.com/x"})  # type: ignore[typeddict-item]
        assert hook["secret"].startswith("whsec_")
        types = {t["type"] for t in await pv.list_event_types()}
        assert "call.ended" in types

        with pytest.raises(NotFoundError):
            await pv.get_call(str(uuid.uuid4()))
        with pytest.raises(ValidationError) as invalid:
            await pv.create_agent({"name": ""})  # type: ignore[typeddict-item]
        assert invalid.value.body["errors"]


async def test_sdk_rejects_bad_keys(app: FastAPI) -> None:
    async with AsyncProjectVoice(
        api_key="pv_test_not_a_real_key",
        base_url="http://test",
        http_client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app)),
    ) as pv:
        with pytest.raises(AuthenticationError) as denied:
            await pv.list_agents()
    assert denied.value.code == "invalid_api_key"
