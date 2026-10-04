import asyncio
import json

import httpx
import pytest

from app.core.egress import EgressPolicy
from app.core.pinned import PinnedTransport
from app.tools.definitions import HttpToolConfig
from app.tools.executor import (
    MAX_RESULT_CHARS,
    BoundTool,
    ToolStatus,
    argument_error,
    build_http_call,
    run_http,
)

PUBLIC_IP = "93.184.216.34"
SCHEMA = {
    "type": "object",
    "properties": {"order_id": {"type": "string"}, "limit": {"type": "integer"}},
    "required": ["order_id"],
}
SEEN: list[httpx.Request] = []


async def public(host: str, port: int) -> list[str]:
    return [PUBLIC_IP]


async def metadata(host: str, port: int) -> list[str]:
    return ["169.254.169.254"]


async def private(host: str, port: int) -> list[str]:
    return ["10.0.0.7"]


async def upstream(request: httpx.Request) -> httpx.Response:
    SEEN.append(request)
    path = request.url.path
    if path.startswith("/orders/"):
        return httpx.Response(200, json={"id": path.rsplit("/", 1)[-1], "status": "shipped"})
    if path == "/missing":
        return httpx.Response(404, text="no such order")
    if path == "/redirect":
        return httpx.Response(302, headers={"location": "http://169.254.169.254/"})
    if path == "/slow":
        await asyncio.sleep(5)
        return httpx.Response(200)
    if path == "/huge":
        return httpx.Response(200, text="x" * 300_000)
    return httpx.Response(200, text="ok")


def tool(url: str, timeout: float = 5, method: str = "GET") -> BoundTool:
    config = HttpToolConfig(
        method=method,  # type: ignore[arg-type]
        url=url,
        parameters=SCHEMA if "{order_id}" in url else {"type": "object", "properties": {}},
        timeout_secs=timeout,
    )
    return BoundTool(
        function="t",
        description="",
        parameters=config.parameters,
        tool_id=None,
        kind="http",
        headers={"Authorization": "Bearer secret"},
        timeout_secs=timeout,
        http=config,
    )


def client(resolver=public, allow_private: bool = False) -> httpx.AsyncClient:  # type: ignore[no-untyped-def]
    transport = PinnedTransport(
        EgressPolicy(allow_private=allow_private), httpx.MockTransport(upstream), resolver
    )
    return httpx.AsyncClient(transport=transport, follow_redirects=False)


def test_path_values_are_encoded_and_rest_goes_to_query_or_body() -> None:
    config = HttpToolConfig(url="https://api.example.com/orders/{order_id}", parameters=SCHEMA)
    call = build_http_call(config, {"order_id": "../admin?x=1", "limit": 3})
    assert call.url == "https://api.example.com/orders/..%2Fadmin%3Fx%3D1"
    assert call.params == [("limit", "3")]
    post = HttpToolConfig(method="POST", url="https://api.example.com/orders", parameters=SCHEMA)
    assert build_http_call(post, {"order_id": "A1"}).json_body == {"order_id": "A1"}


def test_argument_validation_messages() -> None:
    assert argument_error(SCHEMA, {"order_id": "A1"}) is None
    assert "order_id" in (argument_error(SCHEMA, {}) or "")
    assert "limit" in (argument_error(SCHEMA, {"order_id": "A", "limit": "x"}) or "")


async def test_connection_is_pinned_to_the_vetted_address() -> None:
    SEEN.clear()
    async with client() as http:
        outcome = await run_http(
            http, tool("https://api.example.com/orders/{order_id}"), {"order_id": "A1"}
        )
    assert outcome.status is ToolStatus.OK
    assert json.loads(outcome.content) == {"id": "A1", "status": "shipped"}
    request = SEEN[-1]
    assert request.url.host == PUBLIC_IP
    assert request.headers["host"] == "api.example.com"
    assert request.extensions["sni_hostname"] == "api.example.com"
    assert request.headers["authorization"] == "Bearer secret"


@pytest.mark.parametrize(
    ("resolver", "allow_private", "url"),
    [
        (metadata, True, "https://api.example.com/x"),
        (private, False, "https://api.example.com/x"),
        (public, False, "http://api.example.com/x"),
    ],
)
async def test_blocked_destinations(resolver, allow_private: bool, url: str) -> None:  # type: ignore[no-untyped-def]
    SEEN.clear()
    async with client(resolver, allow_private) as http:
        outcome = await run_http(http, tool(url), {})
    assert outcome.status is ToolStatus.BLOCKED
    assert SEEN == []


async def test_errors_redirects_timeouts_and_size_cap() -> None:
    async with client() as http:
        missing = await run_http(http, tool("https://api.example.com/missing"), {})
        assert missing.status is ToolStatus.ERROR
        assert missing.http_status == 404
        assert "no such order" in missing.content
        redirect = await run_http(http, tool("https://api.example.com/redirect"), {})
        assert redirect.status is ToolStatus.ERROR
        assert "redirect" in redirect.content
        slow = await run_http(http, tool("https://api.example.com/slow", timeout=1), {})
        assert slow.status is ToolStatus.TIMEOUT
        huge = await run_http(http, tool("https://api.example.com/huge"), {})
        assert huge.status is ToolStatus.OK
        assert len(huge.content) == MAX_RESULT_CHARS
        assert huge.content.endswith("[truncated]")
