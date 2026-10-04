"""Webhook agent filters and automatic disabling of endpoints that keep failing."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import update

from app.mail import Mail
from app.models import WebhookDelivery, WebhookEndpoint
from tests.integration.conftest import RegisterFn
from tests.integration.test_webhooks import HOOK, _agent
from tests.integration.webhook_receiver import Receiver


async def test_agent_filter(
    app: FastAPI, client: AsyncClient, register: RegisterFn, receiver: Receiver
) -> None:
    await register(client)
    ava = await _agent(client)
    other = await _agent(client, name="Bea")
    unknown = await client.post(
        "/v1/webhooks", json={"url": HOOK, "agent_ids": [str(uuid.uuid4())]}
    )
    assert unknown.json()["code"] == "unknown_agents"
    hook = (
        await client.post(
            "/v1/webhooks",
            json={"url": HOOK, "events": ["conversation.started"], "agent_ids": [ava]},
        )
    ).json()
    assert hook["agent_ids"] == [ava]

    await client.post(f"/v1/agents/{other}/conversations", json={})
    await client.post(f"/v1/agents/{ava}/conversations", json={})
    assert await app.state.webhook_worker.drain() == 1
    assert receiver.bodies()[0]["data"]["agent_id"] == ava

    cleared = await client.patch("/v1/webhooks/" + hook["id"], json={"agent_ids": []})
    assert cleared.json()["agent_ids"] == []
    await client.post(f"/v1/agents/{other}/conversations", json={})
    assert await app.state.webhook_worker.drain() == 1


class Outbox:
    configured = True

    def __init__(self) -> None:
        self.sent: list[Mail] = []

    async def send(self, mail: Mail) -> None:
        self.sent.append(mail)


async def test_endpoint_is_turned_off_after_days_of_failures(
    app: FastAPI, client: AsyncClient, register: RegisterFn, receiver: Receiver
) -> None:
    await register(client)
    outbox = Outbox()
    app.state.webhooks.mailer = outbox
    app.state.webhooks.auto_disable_after = timedelta(days=3)
    receiver.status = 500
    hook = (await client.post("/v1/webhooks", json={"url": HOOK})).json()
    agent = await _agent(client)

    async def fail_once() -> None:
        await client.post(f"/v1/agents/{agent}/conversations", json={})
        await app.state.webhook_worker.drain()

    for _ in range(10):
        await fail_once()
    state = (await client.get("/v1/webhooks/" + hook["id"])).json()
    assert state["enabled"] is True  # many failures, but not for long
    assert state["failing_since"] is not None

    async with app.state.sessionmaker() as db:
        await db.execute(
            update(WebhookEndpoint)
            .where(WebhookEndpoint.id == uuid.UUID(hook["id"]))
            .values(failing_since=datetime.now(UTC) - timedelta(days=3, minutes=1))
        )
        await db.commit()
    await fail_once()
    state = (await client.get("/v1/webhooks/" + hook["id"])).json()
    assert state["enabled"] is False
    assert "every delivery failed for 3 day(s)" in state["disabled_reason"]
    assert [m.to for m in outbox.sent] == ["ada@example.com"]
    assert "turned off" in outbox.sent[0].subject
    actions = [e["action"] for e in (await client.get("/v1/audit-logs")).json()["items"]]
    assert "webhook.auto_disabled" in actions

    # Turning it back on clears the failure state; a success also resets it.
    enabled = (await client.patch("/v1/webhooks/" + hook["id"], json={"enabled": True})).json()
    assert enabled["disabled_reason"] is None
    assert enabled["failing_since"] is None
    receiver.status = 200
    async with app.state.sessionmaker() as db:
        await db.execute(update(WebhookDelivery).values(status="failed"))
        await db.commit()
    await fail_once()
    state = (await client.get("/v1/webhooks/" + hook["id"])).json()
    assert state["failures_in_a_row"] == 0
    assert state["enabled"] is True
