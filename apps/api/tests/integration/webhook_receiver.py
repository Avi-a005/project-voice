"""A fake webhook receiver and the fixture that routes deliveries to it."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.webhooks.delivery import WebhookServices, WebhookWorker
from tests.integration import fake_telephony
from tests.integration.conftest import make_settings


class Receiver:
    """A webhook receiver: records requests and answers with a chosen status."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.status = 200

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status, text="ok")

    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests]


async def _resolver(host: str, port: int) -> list[str]:
    return ["93.184.216.34"]  # a public address: passes the egress policy


@pytest.fixture
async def receiver(app: FastAPI) -> AsyncIterator[Receiver]:
    original = (app.state.webhooks, app.state.webhook_worker, app.state.provider_http)
    target = Receiver()
    services = WebhookServices.create(
        make_settings(), app.state.sessionmaker, app.state.keyring, httpx.MockTransport(target)
    )
    services.client._transport.resolver = _resolver  # type: ignore[attr-defined]
    app.state.webhooks = services
    app.state.webhook_worker = WebhookWorker(services)
    app.state.provider_http = fake_telephony.fake_http()
    yield target
    await services.aclose()
    app.state.webhooks, app.state.webhook_worker, app.state.provider_http = original
