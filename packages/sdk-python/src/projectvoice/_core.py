"""Transport: authentication, errors, safe retries and event streams."""

from __future__ import annotations

import asyncio
import json
import random
import time
import uuid
from collections.abc import AsyncIterator, Iterator, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from projectvoice._errors import APIConnectionError, error_for_response
from projectvoice._version import __version__

RETRY_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
# Methods safe to repeat. POSTs are only retried when the operation accepts an
# Idempotency-Key (the SDK then sends one, so the server runs it once).
SAFE_METHODS = frozenset({"GET", "HEAD", "PUT", "DELETE", "PATCH"})
MAX_RETRY_DELAY = 8.0


def _seg(value: object) -> str:
    """One URL path segment, escaped (ids never contain slashes)."""
    return quote(str(value), safe="")


@dataclass(frozen=True, slots=True)
class StreamEvent:
    """One server-sent event of a streamed reply (event name and JSON data)."""

    event: str
    data: Any


def _clean(params: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not params:
        return None
    return {
        k: str(v) if not isinstance(v, (str, int, float)) else v
        for k, v in params.items()
        if v is not None
    }


def _delay(attempt: int, response: httpx.Response | None) -> float:
    if response is not None:
        retry_after = response.headers.get("retry-after", "")
        if retry_after.isdigit():
            return min(float(retry_after), MAX_RETRY_DELAY)
    base: float = min(0.5 * 2.0**attempt, MAX_RETRY_DELAY)
    return base * (0.75 + random.random() / 2)  # noqa: S311 - jitter, not security


def _parse_sse(lines: Iterator[str]) -> Iterator[StreamEvent]:
    event: str = "message"
    data: list[str] = []
    for line in lines:
        if line == "":
            if data:
                yield StreamEvent(event, _json("\n".join(data)))
            event, data = "message", []
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data:
        yield StreamEvent(event, _json("\n".join(data)))


async def _aparse_sse(lines: AsyncIterator[str]) -> AsyncIterator[StreamEvent]:
    event: str = "message"
    data: list[str] = []
    async for line in lines:
        if line == "":
            if data:
                yield StreamEvent(event, _json("\n".join(data)))
            event, data = "message", []
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data:
        yield StreamEvent(event, _json("\n".join(data)))


def _json(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return text


class _Base:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        workspace_id: str | None,
        max_retries: int,
    ) -> None:
        if not api_key:
            raise ValueError("An API key is required (argument or PROJECT_VOICE_API_KEY)")
        self.base_url = base_url.rstrip("/")
        self.max_retries = max(0, max_retries)
        self._headers = {
            "authorization": "Bearer " + api_key,
            "user-agent": "project-voice-python/" + __version__,
            "accept": "application/json",
        }
        if workspace_id:
            self._headers["x-workspace-id"] = workspace_id

    def _plan(
        self, method: str, idempotency_key: str | None, idempotent: bool
    ) -> tuple[dict[str, str], bool]:
        headers = dict(self._headers)
        retryable = method in SAFE_METHODS
        if idempotent:
            headers["idempotency-key"] = idempotency_key or str(uuid.uuid4())
            retryable = True
        return headers, retryable


class SyncTransportBase(_Base):
    _http: httpx.Client

    def _send(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None,
        json: Any,
        files: Any,
        idempotency_key: str | None,
        idempotent: bool,
        stream: bool = False,
    ) -> httpx.Response:
        headers, retryable = self._plan(method, idempotency_key, idempotent)
        attempt = 0
        while True:
            response: httpx.Response | None = None
            try:
                request = self._http.build_request(
                    method,
                    self.base_url + path,
                    params=_clean(params),
                    json=json,
                    files=files,
                    headers=headers,
                )
                response = self._http.send(request, stream=stream)
            except httpx.TransportError as exc:
                if not retryable or attempt >= self.max_retries:
                    raise APIConnectionError(str(exc) or type(exc).__name__) from exc
            else:
                if (
                    response.status_code not in RETRY_STATUSES
                    or not retryable
                    or attempt >= self.max_retries
                ):
                    if response.is_error:
                        if stream:
                            response.read()
                        raise error_for_response(response)
                    return response
                response.close()
            time.sleep(_delay(attempt, response))
            attempt += 1

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        files: Any = None,
        idempotency_key: str | None = None,
        idempotent: bool = False,
        raw: bool = False,
    ) -> Any:
        response = self._send(
            method,
            path,
            params=params,
            json=json,
            files=files,
            idempotency_key=idempotency_key,
            idempotent=idempotent,
        )
        if raw:
            return response.content
        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    def _stream(
        self, method: str, path: str, *, json: Any = None, **_: Any
    ) -> Iterator[StreamEvent]:
        response = self._send(
            method,
            path,
            params=None,
            json=json,
            files=None,
            idempotency_key=None,
            idempotent=False,
            stream=True,
        )
        try:
            yield from _parse_sse(response.iter_lines())
        finally:
            response.close()


class AsyncTransportBase(_Base):
    _http: httpx.AsyncClient

    async def _send(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None,
        json: Any,
        files: Any,
        idempotency_key: str | None,
        idempotent: bool,
        stream: bool = False,
    ) -> httpx.Response:
        headers, retryable = self._plan(method, idempotency_key, idempotent)
        attempt = 0
        while True:
            response: httpx.Response | None = None
            try:
                request = self._http.build_request(
                    method,
                    self.base_url + path,
                    params=_clean(params),
                    json=json,
                    files=files,
                    headers=headers,
                )
                response = await self._http.send(request, stream=stream)
            except httpx.TransportError as exc:
                if not retryable or attempt >= self.max_retries:
                    raise APIConnectionError(str(exc) or type(exc).__name__) from exc
            else:
                if (
                    response.status_code not in RETRY_STATUSES
                    or not retryable
                    or attempt >= self.max_retries
                ):
                    if response.is_error:
                        if stream:
                            await response.aread()
                        raise error_for_response(response)
                    return response
                await response.aclose()
            await asyncio.sleep(_delay(attempt, response))
            attempt += 1

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        files: Any = None,
        idempotency_key: str | None = None,
        idempotent: bool = False,
        raw: bool = False,
    ) -> Any:
        response = await self._send(
            method,
            path,
            params=params,
            json=json,
            files=files,
            idempotency_key=idempotency_key,
            idempotent=idempotent,
        )
        if raw:
            return response.content
        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    async def _stream(
        self, method: str, path: str, *, json: Any = None, **_: Any
    ) -> AsyncIterator[StreamEvent]:
        response = await self._send(
            method,
            path,
            params=None,
            json=json,
            files=None,
            idempotency_key=None,
            idempotent=False,
            stream=True,
        )
        try:
            async for event in _aparse_sse(response.aiter_lines()):
                yield event
        finally:
            await response.aclose()
