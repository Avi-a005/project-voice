"""MCP beyond the basics: OAuth sign-in and refresh, session reuse, stdio servers."""

import base64
import hashlib
import sys
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from httpx import AsyncClient
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy import select

from app.models import Tool
from app.tools.runtime import ToolServices, load_runtime
from app.tools.stdio import StdioServer
from tests.integration.conftest import RegisterFn

MCP_URL = "https://mcp.example.com/mcp"
METADATA_URL = "https://mcp.example.com/.well-known/oauth-protected-resource/mcp"
VALID_TOKENS = {"access-1", "access-2"}
STATE: dict[str, Any] = {}
STDIO_SERVER = Path(__file__).resolve().parents[1] / "fixtures" / "stdio_mcp_server.py"


def make_server() -> FastMCP:
    server = FastMCP(
        "protected",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(allowed_hosts=["mcp.example.com"]),
    )

    @server.tool()
    def add(a: int, b: int) -> int:
        """Add two numbers."""
        return a + b

    return server


class RequireBearer:
    """ASGI wrapper: the MCP endpoint needs a valid bearer token (like a real server)."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            auth = dict(scope["headers"]).get(b"authorization", b"").decode()
            if auth.removeprefix("Bearer ") not in VALID_TOKENS:
                header = 'Bearer resource_metadata="' + METADATA_URL + '"'
                await send(
                    {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [(b"www-authenticate", header.encode())],
                    }
                )
                await send({"type": "http.response.body", "body": b""})
                return
        await self.app(scope, receive, send)


def auth_server(request: httpx.Request) -> httpx.Response:
    """Protected resource metadata, authorization server metadata, registration, tokens."""
    request.read()
    path = request.url.path
    host = request.headers["host"]
    if host == "mcp.example.com" and path == "/.well-known/oauth-protected-resource/mcp":
        return httpx.Response(
            200,
            json={
                "resource": MCP_URL,
                "authorization_servers": ["https://auth.example.com"],
                "scopes_supported": ["tools"],
            },
        )
    if host != "auth.example.com":
        return httpx.Response(404)
    if path == "/.well-known/oauth-authorization-server":
        return httpx.Response(
            200,
            json={
                "issuer": "https://auth.example.com",
                "authorization_endpoint": "https://auth.example.com/authorize",
                "token_endpoint": "https://auth.example.com/token",
                "registration_endpoint": "https://auth.example.com/register",
                "code_challenge_methods_supported": ["S256"],
            },
        )
    if path == "/register" and request.method == "POST":
        STATE["registration"] = request.content
        return httpx.Response(201, json={"client_id": "client-123"})
    if path == "/token" and request.method == "POST":
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        STATE.setdefault("token_requests", []).append(form)
        if form.get("resource") != MCP_URL or form.get("client_id") != "client-123":
            return httpx.Response(400, json={"error": "invalid_request"})
        if form["grant_type"] == "authorization_code":
            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
            if form["code"] != "the-code" or challenge != STATE.get("challenge"):
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(
                200,
                json={"access_token": "access-1", "refresh_token": "refresh-1", "expires_in": 3600},
            )
        if form["grant_type"] == "refresh_token" and form["refresh_token"] == "refresh-1":
            return httpx.Response(200, json={"access_token": "access-2", "expires_in": 3600})
        return httpx.Response(400, json={"error": "invalid_grant"})
    return httpx.Response(404)


class Dispatch(httpx.AsyncBaseTransport):
    def __init__(self, mcp_app: Any) -> None:
        self.auth = httpx.MockTransport(auth_server)
        self.mcp = httpx.ASGITransport(app=RequireBearer(mcp_app))

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        host = request.headers["host"]
        if host == "mcp.example.com" and not request.url.path.startswith("/.well-known"):
            body = request.read()
            if b'"method":"initialize"' in body.replace(b" ", b""):
                STATE["initialize"] = STATE.get("initialize", 0) + 1
            return await self.mcp.handle_async_request(request)
        return await self.auth.handle_async_request(request)


async def resolver(host: str, port: int) -> list[str]:
    return ["93.184.216.34"]


@pytest.fixture(autouse=True)
async def services(app: FastAPI) -> AsyncIterator[None]:
    STATE.clear()
    mcp_app = make_server().streamable_http_app()
    original = app.state.tools
    async with LifespanManager(mcp_app):
        app.state.tools = ToolServices.create(
            app.state.settings,
            app.state.sessionmaker,
            app.state.keyring,
            app.state.rate_limiter,
            app.state.redis,
            inner=Dispatch(mcp_app),
            resolver=resolver,
            stdio_servers={
                "calc": StdioServer(
                    name="calc",
                    command=sys.executable,
                    args=[str(STDIO_SERVER)],
                    description="Test calculator",
                )
            },
        )
        yield
        await app.state.tools.aclose()
    app.state.tools = original


async def create_mcp(client: AsyncClient, **mcp: Any) -> Any:
    body: dict[str, Any] = {"kind": "mcp", "name": "crm", "mcp": {"url": MCP_URL, **mcp}}
    response = await client.post("/v1/tools", json=body)
    assert response.status_code == 201, response.text
    return response.json()


async def test_oauth_sign_in_refresh_and_disconnect(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    tool = await create_mcp(client)
    url = "/v1/tools/" + tool["id"]
    locked = await client.post(url + "/discover")
    assert locked.status_code == 422
    assert locked.json()["code"] == "mcp_auth_required"

    started = await client.post(url + "/oauth/start", json={})
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["redirect_uri"] == "http://localhost:3000/api/v1/oauth/mcp/callback"
    query = {k: v[0] for k, v in parse_qs(urlsplit(body["authorization_url"]).query).items()}
    assert body["authorization_url"].startswith("https://auth.example.com/authorize?")
    assert query["client_id"] == "client-123"
    assert query["code_challenge_method"] == "S256"
    assert query["resource"] == MCP_URL
    assert query["scope"] == "tools"
    assert query["redirect_uri"] == body["redirect_uri"]
    STATE["challenge"] = query["code_challenge"]

    callback = await client.get(
        "/v1/oauth/mcp/callback", params={"state": query["state"], "code": "the-code"}
    )
    assert callback.status_code == 303
    assert callback.headers["location"].startswith("http://localhost:3000/tools?oauth=connected")
    replay = await client.get(
        "/v1/oauth/mcp/callback", params={"state": query["state"], "code": "the-code"}
    )
    assert "oauth=error" in replay.headers["location"]

    connected = (await client.get(url)).json()
    assert connected["config"]["oauth"]["connected"] is True
    assert "access-1" not in str(connected)
    assert "refresh-1" not in str(connected)

    discovered = await client.post(url + "/discover")
    assert discovered.status_code == 200, discovered.text
    await client.patch(url, json={"mcp": {"url": MCP_URL, "enabled_tools": ["add"]}})

    # Expire the access token: the next call refreshes it first.
    async with app.state.sessionmaker() as db:
        row = await db.scalar(select(Tool).where(Tool.id == uuid.UUID(tool["id"])))
        assert row is not None
        config = dict(row.config)
        config["oauth"] = {**config["oauth"], "expires_at": time.time() - 5}
        row.config = config
        await db.commit()
    result = (
        await client.post(
            url + "/test", json={"function": "crm__add", "arguments": {"a": 1, "b": 2}}
        )
    ).json()
    assert result["status"] == "ok", result
    assert result["content"] == "3"
    grants = [r["grant_type"] for r in STATE["token_requests"]]
    assert grants == ["authorization_code", "refresh_token"]

    disconnected = (await client.post(url + "/oauth/disconnect")).json()
    assert disconnected["config"]["oauth"]["connected"] is False
    assert (await client.post(url + "/discover")).status_code == 422
    actions = [e["action"] for e in (await client.get("/v1/audit-logs")).json()["items"]]
    assert "tool.oauth_connected" in actions
    assert "tool.oauth_disconnected" in actions


async def test_runtime_reuses_one_session_for_many_calls(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    me = await register(client)
    response = await client.post(
        "/v1/tools",
        json={
            "kind": "mcp",
            "name": "crm",
            "mcp": {"url": MCP_URL},
            "secret_headers": {"Authorization": "Bearer access-1"},
        },
    )
    tool = response.json()
    url = "/v1/tools/" + tool["id"]
    assert (await client.post(url + "/discover")).status_code == 200
    await client.patch(url, json={"mcp": {"url": MCP_URL, "enabled_tools": ["add"]}})
    STATE["initialize"] = 0

    async with app.state.sessionmaker() as db:
        runtime = await load_runtime(
            app.state.tools,
            db,
            uuid.UUID(me["workspace_id"]),
            [uuid.UUID(tool["id"])],
            source="chat",
        )
    try:
        first = await runtime.execute("crm__add", {"a": 1, "b": 1})
        second = await runtime.execute("crm__add", {"a": 2, "b": 3})
    finally:
        await runtime.aclose()
    assert first.outcome.content == "2"
    assert second.outcome.content == "5"
    assert STATE["initialize"] == 1


async def test_operator_stdio_server(client: AsyncClient, register: RegisterFn) -> None:
    await register(client)
    listed = (await client.get("/v1/tools/stdio-servers")).json()
    assert listed == [{"name": "calc", "description": "Test calculator"}]
    unknown = await client.post(
        "/v1/tools",
        json={"kind": "mcp", "name": "evil", "mcp": {"transport": "stdio", "server": "rm"}},
    )
    assert unknown.status_code == 422
    smuggled = await client.post(
        "/v1/tools",
        json={
            "kind": "mcp",
            "name": "evil",
            "mcp": {"transport": "stdio", "server": "calc", "url": "https://x.example.com/"},
        },
    )
    assert smuggled.status_code == 422

    created = await client.post(
        "/v1/tools",
        json={"kind": "mcp", "name": "calc", "mcp": {"transport": "stdio", "server": "calc"}},
    )
    assert created.status_code == 201, created.text
    url = "/v1/tools/" + created.json()["id"]
    discovered = await client.post(url + "/discover")
    assert discovered.status_code == 200, discovered.text
    assert [t["name"] for t in discovered.json()["config"]["tools"]] == ["multiply"]
    await client.patch(
        url, json={"mcp": {"transport": "stdio", "server": "calc", "enabled_tools": ["multiply"]}}
    )
    result = (
        await client.post(
            url + "/test", json={"function": "calc__multiply", "arguments": {"a": 6, "b": 7}}
        )
    ).json()
    assert result["status"] == "ok", result
    assert result["content"] == "42"
