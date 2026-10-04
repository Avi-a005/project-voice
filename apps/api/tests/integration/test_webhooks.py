"""Outbound webhooks end to end: endpoints, the outbox, signed delivery,
retries, egress blocking, event filters, and idempotent requests."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import update

from app.models import WebhookDelivery
from app.webhooks.signing import verify
from tests.integration import fake_telephony
from tests.integration.conftest import ClientFactory, RegisterFn
from tests.integration.webhook_receiver import Receiver

HOOK = "https://hooks.example.com/pv"


async def _agent(
    client: AsyncClient, base_url: str = "http://llm.internal:11434/v1", name: str = "Ava"
) -> str:
    credential = (
        await client.post(
            "/v1/credentials",
            json={
                "provider": "openai_compatible",
                "label": "Models for " + name,
                "values": {"base_url": base_url},
            },
        )
    ).json()
    agent = (await client.post("/v1/agents", json={"name": name, "template": "booking"})).json()
    config = agent["config"]
    config["llm"] = {"credential_id": credential["id"], "model": "m"}
    await client.patch("/v1/agents/" + agent["id"], json={"config": config})
    return str(agent["id"])


async def test_endpoint_management(
    app: FastAPI, make_client: ClientFactory, register: RegisterFn, receiver: Receiver
) -> None:
    client = make_client()
    await register(client)
    types = {t["type"] for t in (await client.get("/v1/webhooks/event-types")).json()}
    assert {"conversation.started", "call.ended", "webhook.test"} <= types

    created = await client.post(
        "/v1/webhooks", json={"url": HOOK, "events": ["call.ended", "conversation.started"]}
    )
    assert created.status_code == 201, created.text
    hook = created.json()
    assert hook["secret"].startswith("whsec_")
    assert hook["secret_hint"] == hook["secret"][-4:]
    assert hook["events"] == ["call.ended", "conversation.started"]
    listed = (await client.get("/v1/webhooks")).json()
    assert "secret" not in listed[0]
    assert hook["secret"] not in json.dumps(listed)

    bad_event = await client.post("/v1/webhooks", json={"url": HOOK, "events": ["nope"]})
    assert bad_event.status_code == 422
    bad_url = await client.post("/v1/webhooks", json={"url": "ftp://example.com/x"})
    assert bad_url.status_code == 422

    rotated = (await client.post("/v1/webhooks/" + hook["id"] + "/rotate-secret")).json()
    assert rotated["secret"] != hook["secret"]
    disabled = await client.patch("/v1/webhooks/" + hook["id"], json={"enabled": False})
    assert disabled.json()["enabled"] is False
    refused = await client.post("/v1/webhooks/" + hook["id"] + "/test")
    assert refused.status_code == 422

    # Members (not admins) cannot see or manage webhooks; other workspaces cannot either.
    stranger = make_client()
    await register(stranger, email="eve@example.com", name="Eve")
    assert (await stranger.get("/v1/webhooks/" + hook["id"])).status_code == 404
    assert (await stranger.get("/v1/webhooks")).json() == []

    assert (await client.delete("/v1/webhooks/" + hook["id"])).status_code == 204


async def test_events_are_signed_retried_and_filtered(
    app: FastAPI, client: AsyncClient, register: RegisterFn, receiver: Receiver
) -> None:
    me = await register(client)
    hook = (
        await client.post("/v1/webhooks", json={"url": HOOK, "events": ["conversation.started"]})
    ).json()
    only_calls = (
        await client.post("/v1/webhooks", json={"url": HOOK + "/calls", "events": ["call.ended"]})
    ).json()
    agent_id = await _agent(client)
    conversation = (await client.post("/v1/agents/" + agent_id + "/conversations", json={})).json()

    assert await app.state.webhook_worker.drain() == 1  # only the subscribed endpoint
    [request] = receiver.requests
    # Pinned to the address the egress policy approved; the name stays in Host/SNI.
    assert str(request.url) == "https://93.184.216.34/pv"
    assert request.headers["host"] == "hooks.example.com"
    assert request.extensions["sni_hostname"] == "hooks.example.com"
    body = request.content
    headers = request.headers
    assert headers["pv-webhook-event"] == "conversation.started"
    assert headers["pv-webhook-attempt"] == "1"
    assert verify(
        hook["secret"],
        headers["pv-webhook-id"],
        headers["pv-webhook-timestamp"],
        body,
        headers["pv-webhook-signature"],
    )
    assert not verify(
        only_calls["secret"],
        headers["pv-webhook-id"],
        headers["pv-webhook-timestamp"],
        body,
        headers["pv-webhook-signature"],
    )
    event = json.loads(body)
    assert event["type"] == "conversation.started"
    assert event["id"] == headers["pv-webhook-id"]
    assert event["workspace_id"] == me["workspace_id"]
    assert event["data"]["conversation_id"] == conversation["id"]
    assert event["data"]["channel"] == "playground"

    # The receiver fails: the delivery is retried later with the same event id.
    receiver.status = 503
    tested = (await client.post("/v1/webhooks/" + hook["id"] + "/test")).json()
    assert tested["status"] == "pending"
    assert tested["attempts"] == 1
    assert tested["response_status"] == 503
    assert tested["error"] == "HTTP 503"
    assert datetime.fromisoformat(tested["next_attempt_at"]) > datetime.now(UTC)
    first_id = receiver.requests[-1].headers["pv-webhook-id"]
    assert await app.state.webhook_worker.drain() == 0  # not due yet
    async with app.state.sessionmaker() as db:
        await db.execute(
            update(WebhookDelivery)
            .where(WebhookDelivery.id == uuid.UUID(tested["id"]))
            .values(next_attempt_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await db.commit()
    receiver.status = 200
    assert await app.state.webhook_worker.drain() == 1
    retry = receiver.requests[-1]
    assert retry.headers["pv-webhook-id"] == first_id
    assert retry.headers["pv-webhook-attempt"] == "2"
    deliveries = (await client.get("/v1/webhooks/" + hook["id"] + "/deliveries")).json()
    assert [d["status"] for d in deliveries] == ["succeeded", "succeeded"]
    assert deliveries[0]["next_attempt_at"] is None
    endpoint = (await client.get("/v1/webhooks/" + hook["id"])).json()
    assert endpoint["failures_in_a_row"] == 0
    assert endpoint["last_success_at"] is not None

    redelivered = await client.post("/v1/webhook-deliveries/" + deliveries[0]["id"] + "/redeliver")
    assert redelivered.json()["status"] == "pending"
    assert await app.state.webhook_worker.drain() == 1
    assert receiver.requests[-1].headers["pv-webhook-id"] == deliveries[0]["event_id"]


async def test_private_destinations_are_blocked(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    hook = (await client.post("/v1/webhooks", json={"url": "http://127.0.0.1:9/hook"})).json()
    delivery = (await client.post("/v1/webhooks/" + hook["id"] + "/test")).json()
    assert delivery["status"] == "pending"
    assert delivery["error"].startswith("Blocked")
    assert delivery["response_status"] is None


async def test_idempotency_keys(
    app: FastAPI, client: AsyncClient, register: RegisterFn, receiver: Receiver
) -> None:
    await register(client)
    agent_id = await _agent(client)
    headers = {"idempotency-key": "order-1234-attempt"}
    first = await client.post("/v1/agents/" + agent_id + "/conversations", json={}, headers=headers)
    again = await client.post("/v1/agents/" + agent_id + "/conversations", json={}, headers=headers)
    other = await client.post(
        "/v1/agents/" + agent_id + "/conversations", json={}, headers={"idempotency-key": "x"}
    )
    assert first.status_code == 201
    assert again.json()["id"] == first.json()["id"]
    assert other.json()["id"] != first.json()["id"]
    too_long = await client.post(
        "/v1/agents/" + agent_id + "/conversations", json={}, headers={"idempotency-key": "k" * 300}
    )
    assert too_long.status_code == 422


async def test_phone_call_is_not_dialed_twice(
    app: FastAPI, client: AsyncClient, register: RegisterFn, receiver: Receiver
) -> None:
    await register(client)
    stt = (
        await client.post(
            "/v1/credentials",
            json={
                "provider": "whisper_compatible",
                "label": "STT",
                "values": {"base_url": "http://127.0.0.1:9/v1", "model": "w"},
            },
        )
    ).json()["id"]
    tts = (
        await client.post(
            "/v1/credentials",
            json={
                "provider": "openai_compatible_tts",
                "label": "TTS",
                "values": {"base_url": "http://127.0.0.1:9/v1", "model": "k"},
            },
        )
    ).json()["id"]
    agent_id = await _agent(client, "http://127.0.0.1:9/v1")
    agent = (await client.get("/v1/agents/" + agent_id)).json()
    config = agent["config"]
    config["voice"] = {"credential_id": tts, "voice_id": "v"}
    config["stt"] = {"credential_id": stt}
    await client.patch("/v1/agents/" + agent_id, json={"config": config})
    phone = (
        await client.post(
            "/v1/credentials",
            json={
                "provider": "twilio",
                "label": "Phone",
                "values": {"account_sid": "AC" + "0" * 32, "auth_token": "t" * 32},
            },
        )
    ).json()["id"]
    number = (
        await client.post(
            "/v1/phone-numbers", json={"credential_id": phone, "number": "+14155550100"}
        )
    ).json()["id"]
    settings = app.state.settings
    original = settings.provider_allow_private_networks
    settings.provider_allow_private_networks = True
    try:
        body = {"agent_id": agent_id, "phone_number_id": number, "to": "+14155550142"}
        key = {"idempotency-key": "renewal-call-42"}
        first = await client.post("/v1/calls", json=body, headers=key)
        again = await client.post("/v1/calls", json=body, headers=key)
    finally:
        settings.provider_allow_private_networks = original
    assert first.status_code == 201, first.text
    assert again.json()["id"] == first.json()["id"]
    dials = [r for r in fake_telephony.REQUESTS if r.url.path.endswith("/Calls.json")]
    assert len(dials) == 1

    # Ending the call emits call.ended to subscribed endpoints.
    await client.post("/v1/webhooks", json={"url": HOOK, "events": ["call.ended"]})
    await client.post("/v1/calls/" + first.json()["id"] + "/hangup")
    assert await app.state.webhook_worker.drain() == 1
    [ended] = receiver.bodies()
    assert ended["type"] == "call.ended"
    assert ended["data"]["call_id"] == first.json()["id"]
    assert ended["data"]["status"] == "canceled"
    assert ended["data"]["to"] == "+14155550142"
