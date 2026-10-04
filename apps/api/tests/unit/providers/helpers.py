"""In-memory HTTP transport for adapter tests: records requests, returns canned responses."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx

from app.providers.http import ProviderHttp, allow_all

Handler = Callable[[httpx.Request], httpx.Response]


class Recorder:
    def __init__(self, handler: Handler) -> None:
        self.handler = handler
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.requests.append(request)
        return self.handler(request)

    @property
    def last(self) -> httpx.Request:
        return self.requests[-1]

    def last_json(self) -> Any:
        return json.loads(self.last.content)


def make_http(handler: Handler) -> tuple[ProviderHttp, Recorder]:
    recorder = Recorder(handler)
    client = httpx.AsyncClient(transport=httpx.MockTransport(recorder), follow_redirects=False)
    return ProviderHttp(client, allow_all), recorder


def sse(*events: tuple[str | None, Any]) -> httpx.Response:
    lines: list[str] = []
    for event, data in events:
        if event:
            lines.append("event: " + event)
        lines.append("data: " + (data if isinstance(data, str) else json.dumps(data)))
        lines.append("")
    body = ("\n".join(lines) + "\n").encode()
    return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})


async def collect(stream: Any) -> list[Any]:
    return [item async for item in stream]
