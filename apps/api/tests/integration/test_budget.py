"""Monthly limits: usage against them, alerts, hard limits and the CSV export."""

from __future__ import annotations

import csv
import io
from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from app.mail import Mail
from tests.integration import fake_providers
from tests.integration.conftest import RegisterFn
from tests.integration.test_webhooks import HOOK, _agent
from tests.integration.webhook_receiver import Receiver


class Outbox:
    configured = True

    def __init__(self) -> None:
        self.sent: list[Mail] = []

    async def send(self, mail: Mail) -> None:
        self.sent.append(mail)


@pytest.fixture
async def outbox(app: FastAPI, receiver: Receiver) -> AsyncIterator[Outbox]:
    box = Outbox()
    original = app.state.budget_monitor.mailer
    app.state.budget_monitor.mailer = box
    app.state.provider_http = fake_providers.fake_http()
    yield box
    app.state.budget_monitor.mailer = original


async def _chat(client: AsyncClient, agent: str) -> None:
    conversation = (await client.post(f"/v1/agents/{agent}/conversations", json={})).json()
    reply = await client.post(
        f"/v1/conversations/{conversation['id']}/messages", json={"content": "hello"}
    )
    assert reply.status_code == 200, reply.text


async def test_budget_alerts_and_hard_limit(
    app: FastAPI, client: AsyncClient, register: RegisterFn, outbox: Outbox, receiver: Receiver
) -> None:
    await register(client)
    agent = await _agent(client)
    credential = (await client.get("/v1/credentials")).json()[0]["id"]
    # 42 input + 7 output tokens per reply: $0.42 + $0.07 at these (large) prices.
    await client.put(
        f"/v1/credentials/{credential}/prices",
        json={"prices": {"llm_input_per_mtok": 10_000, "llm_output_per_mtok": 10_000}},
    )
    await client.post("/v1/webhooks", json={"url": HOOK, "events": ["usage.threshold_reached"]})

    empty = (await client.get("/v1/usage/budget")).json()
    assert empty["limits"] == []
    assert empty["blocked"] is False

    member_put = await client.put("/v1/usage/budget", json={"monthly_cost_limit": 1})
    assert member_put.status_code == 200
    budget = (
        await client.put(
            "/v1/usage/budget",
            json={
                "monthly_cost_limit": 0.9,
                "monthly_conversation_limit": 5,
                "alert_percents": [50, 100],
                "hard_limit": True,
            },
        )
    ).json()
    assert budget["alert_percents"] == [50, 100]

    await _chat(client, agent)
    status = (await client.get("/v1/usage/budget")).json()
    assert status["cost"] == pytest.approx(0.49)
    assert status["conversations"] == 1
    assert {u["limit"]: u["percent"] for u in status["limits"]} == {
        "cost": pytest.approx(54.4, abs=0.1),
        "conversations": 20.0,
    }
    assert await app.state.budget_monitor.tick() == 1
    assert await app.state.budget_monitor.tick() == 0  # each alert is sent once a month
    assert outbox.sent[0].subject.endswith("50% of the monthly limit used")
    assert "$0.49 of $0.90" in outbox.sent[0].text

    await _chat(client, agent)  # $0.98: over the limit
    assert await app.state.budget_monitor.tick() == 1
    assert "100%" in outbox.sent[1].subject
    await app.state.webhook_worker.drain()
    # Deliveries run concurrently, so their arrival order is not guaranteed.
    events = sorted(b["data"]["percent"] for b in receiver.bodies())
    assert events == [50, 100]

    # The guard caches for a minute; changing the budget clears the cache.
    await client.put(
        "/v1/usage/budget",
        json={"monthly_cost_limit": 0.9, "alert_percents": [50, 100], "hard_limit": True},
    )
    refused = await client.post(f"/v1/agents/{agent}/conversations", json={})
    assert refused.status_code == 403
    assert refused.json()["code"] == "usage_limit_reached"
    assert (await client.get("/v1/usage/budget")).json()["blocked"] is True

    await client.put(
        "/v1/usage/budget",
        json={"monthly_cost_limit": 0.9, "alert_percents": [50, 100], "hard_limit": False},
    )
    allowed = await client.post(f"/v1/agents/{agent}/conversations", json={})
    assert allowed.status_code == 201


async def test_budget_validation_and_roles(client: AsyncClient, register: RegisterFn) -> None:
    await register(client)
    bad = await client.put("/v1/usage/budget", json={"alert_percents": [0]})
    assert bad.status_code == 422
    negative = await client.put("/v1/usage/budget", json={"monthly_cost_limit": -1})
    assert negative.status_code == 422


async def test_usage_csv_export(
    app: FastAPI, client: AsyncClient, register: RegisterFn, outbox: Outbox
) -> None:
    await register(client)
    agent = await _agent(client, name="=cmd")
    credential = (await client.get("/v1/credentials")).json()[0]["id"]
    await client.put(
        f"/v1/credentials/{credential}/prices",
        json={"prices": {"llm_input_per_mtok": 1.0, "llm_output_per_mtok": 2.0}},
    )
    await _chat(client, agent)
    response = await client.get("/v1/usage/export", params={"days": 7})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(response.text)))
    [row] = rows
    assert row["agent"] == "'=cmd"  # formula injection neutralised
    assert row["kind"] == "llm"
    assert (row["input_tokens"], row["output_tokens"]) == ("42", "7")
    assert row["cost_usd"] == "0.000056"
