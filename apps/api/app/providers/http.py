"""HTTP transport shared by all adapters.

* One pooled client per process, no redirect following.
* Every request passes the egress policy first, and the connection is pinned to
  the address that passed it (no DNS rebinding between check and connect).
* Transport failures become `ProviderError`s; secrets never appear in messages.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx

from app.core.egress import EgressError, EgressPolicy, check_url
from app.core.pinned import EgressBlockedError, PinnedTransport
from app.providers.errors import ProviderError, ProviderErrorKind, error_from_response

UrlGuard = Callable[[str], Awaitable[None]]

DEFAULT_TIMEOUT = httpx.Timeout(connect=5.0, read=60.0, write=30.0, pool=5.0)


def make_guard(policy: EgressPolicy) -> UrlGuard:
    async def guard(url: str) -> None:
        await check_url(url, policy)

    return guard


async def allow_all(url: str) -> None:
    """Guard for tests that use an in-memory transport."""


class ProviderHttp:
    def __init__(self, client: httpx.AsyncClient, guard: UrlGuard) -> None:
        self.client = client
        self._guard = guard

    @classmethod
    def create(cls, policy: EgressPolicy) -> ProviderHttp:
        client = httpx.AsyncClient(
            transport=PinnedTransport(policy),
            timeout=DEFAULT_TIMEOUT,
            follow_redirects=False,
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
            headers={"user-agent": "project-voice/0.2"},
        )
        return cls(client, make_guard(policy))

    async def aclose(self) -> None:
        await self.client.aclose()

    async def _check(self, url: str) -> None:
        try:
            await self._guard(url)
        except EgressError as exc:
            raise ProviderError(ProviderErrorKind.BLOCKED, str(exc)) from exc

    async def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        await self._check(url)
        try:
            response = await self.client.request(method, url, **kwargs)
        except EgressBlockedError as exc:
            raise ProviderError(ProviderErrorKind.BLOCKED, str(exc)) from exc
        except httpx.TimeoutException as exc:
            raise ProviderError(
                ProviderErrorKind.TIMEOUT, "Provider did not respond in time"
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                ProviderErrorKind.UNAVAILABLE, f"Could not reach provider ({type(exc).__name__})"
            ) from exc
        if response.is_redirect:
            raise ProviderError(
                ProviderErrorKind.PROTOCOL, "Provider responded with a redirect (not followed)"
            )
        if response.is_error:
            raise error_from_response(response)
        return response

    async def json(self, method: str, url: str, **kwargs: Any) -> Any:
        response = await self.request(method, url, **kwargs)
        try:
            return response.json()
        except ValueError as exc:
            raise ProviderError(
                ProviderErrorKind.PROTOCOL, "Provider returned invalid JSON"
            ) from exc

    @asynccontextmanager
    async def stream(self, method: str, url: str, **kwargs: Any) -> AsyncIterator[httpx.Response]:
        await self._check(url)
        try:
            async with self.client.stream(method, url, **kwargs) as response:
                if response.is_redirect:
                    raise ProviderError(
                        ProviderErrorKind.PROTOCOL,
                        "Provider responded with a redirect (not followed)",
                    )
                if response.is_error:
                    await response.aread()
                    raise error_from_response(response)
                yield response
        except EgressBlockedError as exc:
            raise ProviderError(ProviderErrorKind.BLOCKED, str(exc)) from exc
        except httpx.TimeoutException as exc:
            raise ProviderError(
                ProviderErrorKind.TIMEOUT, "Provider did not respond in time"
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(
                ProviderErrorKind.UNAVAILABLE, f"Could not reach provider ({type(exc).__name__})"
            ) from exc


async def iter_sse(response: httpx.Response) -> AsyncIterator[tuple[str | None, str]]:
    """Yields (event, data) pairs from a text/event-stream body (per the SSE spec)."""
    event: str | None = None
    data: list[str] = []
    async for line in response.aiter_lines():
        if line == "":
            if data:
                yield event, "\n".join(data)
            event, data = None, []
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if field == "event":
            event = value
        elif field == "data":
            data.append(value)
    if data:
        yield event, "\n".join(data)


def parse_json_event(data: str) -> Any:
    try:
        return json.loads(data)
    except ValueError as exc:
        raise ProviderError(ProviderErrorKind.PROTOCOL, "Malformed streaming event") from exc
