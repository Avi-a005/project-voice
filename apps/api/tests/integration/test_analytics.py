"""Usage metering, prices and the analytics report against the real app."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from app.models import Conversation, ConversationMessage, PhoneCall, UsageEvent
from tests.integration import fake_providers
from tests.integration.conftest import ClientFactory, RegisterFn


@pytest.fixture(autouse=True)
async def upstream(app: FastAPI) -> AsyncIterator[None]:
    original = app.state.provider_http
    app.state.provider_http = fake_providers.fake_http()
    yield
    await app.state.provider_http.aclose()
    app.state.provider_http = original


async def _agent(client: AsyncClient) -> tuple[str, str]:
    credential = (
        await client.post(
            "/v1/credentials",
            json={
                "provider": "openai_compatible",
                "label": "Models",
                "values": {"base_url": "http://llm.internal:11434/v1"},
            },
        )
    ).json()
    agent = (await client.post("/v1/agents", json={"name": "Ava", "template": "booking"})).json()
    config = agent["config"]
    config["llm"] = {"credential_id": credential["id"], "model": "m-small", "max_tokens": 120}
    await client.patch("/v1/agents/" + agent["id"], json={"config": config})
    return str(agent["id"]), str(credential["id"])


async def _chat(client: AsyncClient, agent_id: str, *texts: str) -> str:
    conversation = (await client.post("/v1/agents/" + agent_id + "/conversations", json={})).json()
    for text in texts:
        response = await client.post(
            "/v1/conversations/" + conversation["id"] + "/messages", json={"content": text}
        )
        assert response.status_code == 200
    return str(conversation["id"])


async def test_chat_usage_is_metered_and_priced(client: AsyncClient, register: RegisterFn) -> None:
    await register(client)
    agent_id, credential_id = await _agent(client)
    await _chat(client, agent_id, "hello", "a haircut please")

    report = (await client.get("/v1/analytics?days=7")).json()
    assert report["conversations"]["total"] == 1
    assert report["chat"]["replies"] == 2
    assert report["chat"]["first_word_p50_ms"] is not None
    [line] = report["usage"]
    assert line["kind"] == "llm"
    assert line["provider"] == "openai_compatible"
    assert line["model"] == "m-small"
    assert line["input_tokens"] == 84  # 42 per reply from the fake provider
    assert line["output_tokens"] == 14
    assert line["cost"] is None
    assert report["cost"] == {"total": 0.0, "unpriced": ["openai_compatible llm"]}
    assert len(report["daily"]) == 7

    priced = await client.put(
        "/v1/credentials/" + credential_id + "/prices",
        json={"prices": {"llm_input_per_mtok": 1.0, "llm_output_per_mtok": 2.0}},
    )
    assert priced.status_code == 200, priced.text
    assert priced.json()["prices"] == {"llm_input_per_mtok": 1.0, "llm_output_per_mtok": 2.0}
    report = (await client.get("/v1/analytics?days=7")).json()
    expected = (84 * 1.0 + 14 * 2.0) / 1_000_000
    assert report["cost"]["total"] == pytest.approx(expected)
    assert report["cost"]["unpriced"] == []
    assert report["daily"][-1]["cost"] == pytest.approx(expected)
    [agent] = report["agents"]
    assert agent["name"] == "Ava"
    assert agent["conversations"] == 1
    assert agent["cost"] == pytest.approx(expected)
    assert agent["cost_complete"] is True

    # Prices: unknown names, prices for kinds the provider does not serve, removal.
    bad = await client.put(
        "/v1/credentials/" + credential_id + "/prices", json={"prices": {"gold": 1}}
    )
    assert bad.status_code == 422
    wrong_kind = await client.put(
        "/v1/credentials/" + credential_id + "/prices",
        json={"prices": {"telephony_per_minute": 0.01}},
    )
    assert wrong_kind.status_code == 422
    assert wrong_kind.json()["code"] == "unknown_price"
    negative = await client.put(
        "/v1/credentials/" + credential_id + "/prices",
        json={"prices": {"llm_input_per_mtok": -1}},
    )
    assert negative.status_code == 422
    removed = await client.put(
        "/v1/credentials/" + credential_id + "/prices",
        json={"prices": {"llm_output_per_mtok": None}},
    )
    assert removed.json()["prices"] == {"llm_input_per_mtok": 1.0}

    catalog = {p["slug"]: p for p in (await client.get("/v1/providers")).json()}
    assert [f["name"] for f in catalog["twilio"]["price_fields"]] == ["telephony_per_minute"]


async def test_voice_calls_and_costs_in_the_report(
    app: FastAPI, make_client: ClientFactory, register: RegisterFn
) -> None:
    client = make_client()
    me = await register(client)
    workspace_id = uuid.UUID(me["workspace_id"])
    agent_id, credential_id = await _agent(client)
    await client.put(
        "/v1/credentials/" + credential_id + "/prices",
        json={"prices": {"llm_input_per_mtok": 0.5, "llm_output_per_mtok": 1.5}},
    )
    phone_cred = (
        await client.post(
            "/v1/credentials",
            json={
                "provider": "twilio",
                "label": "Phone",
                "values": {"account_sid": "AC" + "0" * 32, "auth_token": "t" * 32},
            },
        )
    ).json()["id"]
    await client.put(
        "/v1/credentials/" + phone_cred + "/prices",
        json={"prices": {"telephony_per_minute": 0.02}},
    )

    now = datetime.now(UTC)
    agent = uuid.UUID(agent_id)
    async with app.state.sessionmaker() as db:
        conversation = Conversation(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            agent_id=agent,
            channel="phone",
            config_snapshot={},
            system_prompt="",
            variables={},
        )
        db.add(conversation)
        for v2v, interrupted in ((900, False), (1100, False), (3000, True)):
            db.add(
                ConversationMessage(
                    id=uuid.uuid4(),
                    conversation_id=conversation.id,
                    role="assistant",
                    content="reply",
                    metrics={
                        "kind": "voice",
                        "voice_to_voice_ms": v2v,
                        "llm_ms": 200,
                        "stt_ms": 300,
                        "tts_ms": 400,
                        **({"interrupted": True} if interrupted else {}),
                    },
                )
            )
        await db.flush()
        db.add(
            PhoneCall(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                agent_id=agent,
                conversation_id=conversation.id,
                provider="twilio",
                direction="inbound",
                from_number="+14155550199",
                to_number="+14155550100",
                status="completed",
                answered_at=now - timedelta(minutes=2),
                ended_at=now,
                duration_seconds=120,
            )
        )
        db.add(
            PhoneCall(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                agent_id=agent,
                provider="twilio",
                direction="outbound",
                from_number="+14155550100",
                to_number="+14155550142",
                status="no_answer",
            )
        )
        for kind, credential, fields in (
            ("llm", credential_id, {"input_tokens": 2_000_000, "output_tokens": 1_000_000}),
            ("telephony", phone_cred, {"seconds": 120.0}),
            ("tts", None, {"characters": 500}),
        ):
            db.add(
                UsageEvent(
                    id=uuid.uuid4(),
                    workspace_id=workspace_id,
                    agent_id=agent,
                    conversation_id=conversation.id,
                    credential_id=uuid.UUID(credential) if credential else None,
                    provider="twilio" if kind == "telephony" else "kokoro",
                    kind=kind,
                    source="phone",
                    **fields,
                )
            )
        await db.commit()

    report = (await client.get("/v1/analytics?days=30&timezone=Asia/Kolkata")).json()
    assert report["window"]["timezone"] == "Asia/Kolkata"
    voice = report["voice"]
    assert voice["replies"] == 3
    assert voice["voice_to_voice_p50_ms"] == 1100
    assert voice["llm_p50_ms"] == 200
    assert voice["interrupted_rate"] == pytest.approx(1 / 3)
    calls = report["calls"]
    assert calls["total"] == 2
    assert calls["inbound"] == 1
    assert calls["answered"] == 1
    assert calls["answer_rate"] == 0.5
    assert calls["minutes"] == 2.0
    assert calls["by_status"] == {"completed": 1, "no_answer": 1}
    # 2M input x 0.5 + 1M output x 1.5 = 2.5; 2 phone minutes x 0.02 = 0.04
    assert report["cost"]["total"] == pytest.approx(2.54)
    assert report["cost"]["unpriced"] == ["kokoro tts"]  # no credential, no price
    assert report["agents"][0]["cost_complete"] is False
    assert report["conversations"]["by_channel"] == {"phone": 1}

    # The agent filter, and another workspace sees nothing.
    other_agent = (
        await client.post("/v1/agents", json={"name": "Bo", "template": "booking"})
    ).json()
    filtered = (await client.get("/v1/analytics?agent_id=" + other_agent["id"])).json()
    assert filtered["conversations"]["total"] == 0
    assert filtered["usage"] == []
    stranger = make_client()
    await register(stranger, email="eve@example.com", name="Eve")
    empty = (await stranger.get("/v1/analytics")).json()
    assert empty["conversations"]["total"] == 0
    assert empty["calls"]["total"] == 0
    assert empty["usage"] == []

    bad_tz = await client.get("/v1/analytics?timezone=Mars/Base")
    assert bad_tz.status_code == 422


async def test_knowledge_embeddings_are_metered(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    credential = (
        await client.post(
            "/v1/credentials",
            json={
                "provider": "openai_compatible",
                "label": "Embed",
                "values": {"base_url": "http://llm.internal:11434/v1"},
            },
        )
    ).json()
    original = app.state.knowledge.http
    app.state.knowledge.http = app.state.provider_http
    try:
        kb = await client.post(
            "/v1/knowledge-bases",
            json={"name": "KB", "credential_id": credential["id"], "embedding_model": "e"},
        )
        assert kb.status_code == 201, kb.text
        text = "Opening hours are nine to five. " * 10
        await client.post(
            "/v1/knowledge-bases/" + kb.json()["id"] + "/documents/text",
            json={"title": "Hours", "text": text},
        )
        await app.state.knowledge_worker.drain()
    finally:
        app.state.knowledge.http = original
    report: Any = (await client.get("/v1/analytics")).json()
    [line] = [u for u in report["usage"] if u["kind"] == "embedding"]
    assert line["estimated"] is True
    assert line["characters"] >= len(text.strip())
    assert line["input_tokens"] > 0
