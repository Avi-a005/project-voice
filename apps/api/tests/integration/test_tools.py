"""Tools end to end: CRUD with encrypted headers, sandboxed calls, MCP, agents."""

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from httpx import AsyncClient
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from app.tools.runtime import ToolServices
from tests.integration import fake_providers
from tests.integration.conftest import ClientFactory, RegisterFn

UPSTREAM: list[httpx.Request] = []
ORDER_SCHEMA = {
    "type": "object",
    "properties": {"order_id": {"type": "string", "description": "Order number"}},
    "required": ["order_id"],
}


def make_mcp_server() -> FastMCP:
    server = FastMCP(
        "test-tools",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(allowed_hosts=["mcp.example.com"]),
    )

    @server.tool()
    def add(a: int, b: int) -> int:
        """Add two numbers."""
        return a + b

    @server.tool()
    def explode() -> str:
        """Always fails."""
        raise ValueError("kaboom")

    return server


def api_handler(request: httpx.Request) -> httpx.Response:
    request.read()
    UPSTREAM.append(request)
    if request.url.path.startswith("/orders/"):
        order = request.url.raw_path.decode().split("?")[0].rsplit("/", 1)[-1]
        return httpx.Response(200, json={"order": order, "status": "shipped"})
    return httpx.Response(404, json={"error": "not found"})


class Dispatch(httpx.AsyncBaseTransport):
    """Routes pinned requests by Host header (the URL already carries the IP)."""

    def __init__(self, mcp_app: Any) -> None:
        self.api = httpx.MockTransport(api_handler)
        self.mcp = httpx.ASGITransport(app=mcp_app)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.headers["host"].startswith("mcp.example.com"):
            return await self.mcp.handle_async_request(request)
        return await self.api.handle_async_request(request)


async def resolver(host: str, port: int) -> list[str]:
    return {"internal.example.com": ["10.0.0.5"]}.get(host, ["93.184.216.34"])


@pytest.fixture(autouse=True)
async def upstreams(app: FastAPI) -> AsyncIterator[None]:
    UPSTREAM.clear()
    fake_providers.CHAT_REQUESTS.clear()
    mcp_app = make_mcp_server().streamable_http_app()
    original_tools, original_http = app.state.tools, app.state.provider_http
    async with LifespanManager(mcp_app):
        app.state.tools = ToolServices.create(
            app.state.settings,
            app.state.sessionmaker,
            app.state.keyring,
            app.state.rate_limiter,
            app.state.redis,
            inner=Dispatch(mcp_app),
            resolver=resolver,
            stdio_servers={},
        )
        app.state.provider_http = fake_providers.fake_http()
        yield
        await app.state.tools.aclose()
        await app.state.provider_http.aclose()
    app.state.tools, app.state.provider_http = original_tools, original_http


async def create_http_tool(client: AsyncClient, **overrides: Any) -> Any:
    body = {
        "kind": "http",
        "name": "lookup_order",
        "description": "Look up an order by its number",
        "http": {
            "method": "GET",
            "url": "https://api.example.com/orders/{order_id}",
            "headers": {"X-Api-Version": "2"},
            "parameters": ORDER_SCHEMA,
        },
        "secret_headers": {"Authorization": "Bearer top-secret-token"},
    } | overrides
    response = await client.post("/v1/tools", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def test_http_tool_crud_never_returns_secrets(
    client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    tool = await create_http_tool(client)
    assert tool["secret_header_names"] == ["Authorization"]
    assert "top-secret-token" not in json.dumps(tool)
    assert tool["functions"][0]["name"] == "lookup_order"
    listed = (await client.get("/v1/tools")).json()
    assert [t["name"] for t in listed] == ["lookup_order"]
    assert "top-secret-token" not in json.dumps(listed)

    duplicate = await client.post(
        "/v1/tools",
        json={
            "kind": "http",
            "name": "lookup_order",
            "description": "x",
            "http": {"url": "https://api.example.com/x"},
        },
    )
    assert duplicate.status_code == 409

    url = "/v1/tools/" + tool["id"]
    updated = await client.patch(url, json={"secret_headers": {"Authorization": None}})
    assert updated.json()["secret_header_names"] == []
    audit = (await client.get("/v1/audit-logs")).json()["items"]
    actions = [entry["action"] for entry in audit]
    assert "tool.created" in actions
    assert "tool.updated" in actions
    assert (await client.delete(url)).status_code == 204
    assert (await client.get(url)).status_code == 404


async def test_invalid_definitions_are_rejected(client: AsyncClient, register: RegisterFn) -> None:
    await register(client)
    bad_host = await client.post(
        "/v1/tools",
        json={
            "kind": "http",
            "name": "bad_tool",
            "description": "x",
            "http": {"url": "https://{order_id}.example.com/", "parameters": ORDER_SCHEMA},
        },
    )
    assert bad_host.status_code == 422
    reserved = await client.post(
        "/v1/tools",
        json={
            "kind": "http",
            "name": "bad_tool",
            "description": "x",
            "http": {"url": "https://api.example.com/x"},
            "secret_headers": {"Host": "evil.example.com"},
        },
    )
    assert reserved.status_code == 422


async def test_members_cannot_manage_tools(
    client: AsyncClient, register: RegisterFn, make_client: ClientFactory
) -> None:
    await register(client)
    key = (await client.post("/v1/api-keys", json={"name": "m", "role": "member"})).json()["key"]
    member = make_client(authorization="Bearer " + key)
    assert (await member.get("/v1/tools")).status_code == 200
    created = await member.post(
        "/v1/tools",
        json={"kind": "mcp", "name": "crm", "mcp": {"url": "https://mcp.example.com/mcp"}},
    )
    assert created.status_code == 403


async def test_test_call_sends_secret_and_records_trace(
    client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    tool = await create_http_tool(client)
    response = await client.post(
        "/v1/tools/" + tool["id"] + "/test", json={"arguments": {"order_id": "A/1"}}
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == "ok"
    assert json.loads(result["content"]) == {"order": "A%2F1", "status": "shipped"}
    sent = UPSTREAM[-1]
    assert sent.headers["authorization"] == "Bearer top-secret-token"
    assert sent.headers["x-api-version"] == "2"
    assert sent.url.raw_path == b"/orders/A%2F1"

    traces = (await client.get("/v1/tool-executions?tool_id=" + tool["id"])).json()
    assert len(traces) == 1
    assert traces[0]["source"] == "test"
    assert traces[0]["arguments"] == {"order_id": "A/1"}
    assert "top-secret-token" not in json.dumps(traces)


async def test_invalid_arguments_and_blocked_hosts_never_reach_upstream(
    client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    tool = await create_http_tool(client)
    invalid = (
        await client.post("/v1/tools/" + tool["id"] + "/test", json={"arguments": {}})
    ).json()
    assert invalid["status"] == "invalid_arguments"
    assert "order_id" in invalid["content"]

    internal = await create_http_tool(
        client,
        name="internal_tool",
        http={"url": "https://internal.example.com/orders/{order_id}", "parameters": ORDER_SCHEMA},
        secret_headers={},
    )
    blocked = (
        await client.post(
            "/v1/tools/" + internal["id"] + "/test", json={"arguments": {"order_id": "1"}}
        )
    ).json()
    assert blocked["status"] == "blocked"
    assert "TOOL_ALLOW_PRIVATE_NETWORKS" in blocked["error"]
    assert UPSTREAM == []


async def test_mcp_server_discovery_enable_and_call(
    client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    created = await client.post(
        "/v1/tools",
        json={"kind": "mcp", "name": "calc", "mcp": {"url": "https://mcp.example.com/mcp"}},
    )
    assert created.status_code == 201, created.text
    tool = created.json()
    assert tool["functions"] == []
    url = "/v1/tools/" + tool["id"]

    premature = await client.patch(
        url, json={"mcp": {"url": "https://mcp.example.com/mcp", "enabled_tools": ["nope"]}}
    )
    assert premature.status_code == 422

    discovered = await client.post(url + "/discover")
    assert discovered.status_code == 200, discovered.text
    offered = [t["name"] for t in discovered.json()["config"]["tools"]]
    assert sorted(offered) == ["add", "explode"]

    enabled = await client.patch(
        url,
        json={"mcp": {"url": "https://mcp.example.com/mcp", "enabled_tools": ["add", "explode"]}},
    )
    functions = [f["name"] for f in enabled.json()["functions"]]
    assert functions == ["calc__add", "calc__explode"]

    added = (
        await client.post(
            url + "/test", json={"function": "calc__add", "arguments": {"a": 2, "b": 40}}
        )
    ).json()
    assert added["status"] == "ok"
    assert added["content"] == "42"
    failed = (await client.post(url + "/test", json={"function": "calc__explode"})).json()
    assert failed["status"] == "error"
    assert "kaboom" in failed["content"]


async def _agent_with_tool(client: AsyncClient, tool_id: str) -> Any:
    credential = (
        await client.post(
            "/v1/credentials",
            json={
                "provider": "openai_compatible",
                "label": "Local",
                "values": {"base_url": "http://llm.internal:11434/v1"},
            },
        )
    ).json()
    agent = (await client.post("/v1/agents", json={"name": "Ava", "template": "support"})).json()
    config = agent["config"] | {
        "llm": {"credential_id": credential["id"], "model": "llama3.1:8b", "max_tokens": 120},
        "tools": [tool_id],
    }
    response = await client.patch("/v1/agents/" + agent["id"], json={"config": config})
    assert response.status_code == 200, response.text
    return response.json()


def parse_sse(body: str) -> list[tuple[str, Any]]:
    events = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


async def test_agent_conversation_calls_tools(client: AsyncClient, register: RegisterFn) -> None:
    await register(client)
    tool = await create_http_tool(client)
    agent = await _agent_with_tool(client, tool["id"])
    started = await client.post("/v1/agents/" + agent["id"] + "/conversations", json={})
    conversation = started.json()
    assert (
        "## Using tools"
        in (await client.post("/v1/agents/" + agent["id"] + "/prompt-preview", json={})).json()[
            "system_prompt"
        ]
    )

    response = await client.post(
        "/v1/conversations/" + conversation["id"] + "/messages",
        json={"content": 'TOOL lookup_order {"order_id": "A1"}'},
    )
    assert response.status_code == 200, response.text
    events = parse_sse(response.text)
    events = [(kind, data) for kind, data in events if kind != "user"]
    kinds = [kind for kind, _ in events]
    assert kinds == ["delta", "tool_call", "tool_result", "delta", "delta", "done"]
    assert events[1][1]["arguments"] == {"order_id": "A1"}
    assert events[2][1]["status"] == "ok"
    message = events[-1][1]["message"]
    assert message["content"].startswith("Let me check. Tool said: ")
    assert '"shipped"' in message["content"]
    assert message["metrics"]["tools"][0]["name"] == "lookup_order"
    assert message["metrics"]["tool_ms"] >= 0

    # The second model request carried the tool call and its result.
    followup = [r for r in fake_providers.CHAT_REQUESTS if r["max_tokens"] != 1][-1]
    roles = [m["role"] for m in followup["messages"]]
    assert roles[-2:] == ["assistant", "tool"]
    assert followup["tools"][0]["function"]["name"] == "lookup_order"

    traces = (await client.get("/v1/tool-executions?conversation_id=" + conversation["id"])).json()
    assert [t["source"] for t in traces] == ["chat"]


async def test_tool_references_are_checked_and_cleaned_up(
    client: AsyncClient, register: RegisterFn, make_client: ClientFactory
) -> None:
    await register(client)
    tool = await create_http_tool(client)
    agent = await _agent_with_tool(client, tool["id"])
    assert agent["config"]["tools"] == [tool["id"]]

    other = make_client()
    await register(other, email="eve@example.com", name="Eve")
    foreign = (await other.post("/v1/agents", json={"name": "Spy"})).json()
    config = foreign["config"] | {"tools": [tool["id"]]}
    rejected = await other.patch("/v1/agents/" + foreign["id"], json={"config": config})
    assert rejected.status_code == 422
    assert rejected.json()["code"] == "tool_not_found"
    assert (await other.get("/v1/tools/" + tool["id"])).status_code == 404
    assert (await other.post("/v1/tools/" + tool["id"] + "/test", json={})).status_code == 404

    await client.delete("/v1/tools/" + tool["id"])
    refreshed = (await client.get("/v1/agents/" + agent["id"])).json()
    assert refreshed["config"]["tools"] == []
