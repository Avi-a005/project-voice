"""Sandboxed tool execution.

Policy for every call:

* Arguments are validated against the tool JSON Schema before anything runs.
* Requests go through `PinnedTransport` (egress policy checked on every request,
  connection pinned to the vetted address), redirects are never followed.
* Each call has a hard deadline and the response body is read up to a size cap.
* The result handed back to the model is plain text, truncated to a fixed size.
"""

from __future__ import annotations

import asyncio
import enum
import json
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlsplit

import httpx
from jsonschema import Draft202012Validator
from jsonschema.exceptions import best_match
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import McpError

from app.core.pinned import EgressBlockedError, SharedTransport
from app.tools.definitions import HttpToolConfig, McpServerConfig, McpToolInfo, url_placeholders

if TYPE_CHECKING:
    from app.tools.mcp_pool import McpConnection, SessionOpener
    from app.tools.stdio import StdioServer

MAX_RESPONSE_BYTES = 256_000
MAX_RESULT_CHARS = 4_000
MAX_DISCOVERY_PAGES = 5
TRUNCATED = " ... [truncated]"
BLOCKED_TEXT = "The tool address is not allowed."


class ToolSetupError(Exception):
    """The tool cannot run with its current setup (sign-in needed, server not
    configured). The message is safe to show and is given to the model."""


class ToolStatus(enum.StrEnum):
    OK = "ok"
    ERROR = "error"  # the tool ran and reported a failure (HTTP 4xx/5xx, MCP isError)
    INVALID_ARGUMENTS = "invalid_arguments"
    TIMEOUT = "timeout"
    BLOCKED = "blocked"  # refused by the egress policy
    UNAVAILABLE = "unavailable"  # could not connect, or protocol failure
    RATE_LIMITED = "rate_limited"
    NOT_FOUND = "not_found"
    NEEDS_CONFIRMATION = "needs_confirmation"  # waiting for the caller to agree


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    status: ToolStatus
    content: str  # what the model reads
    http_status: int | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status is ToolStatus.OK


@dataclass(frozen=True, slots=True)
class BoundTool:
    """A callable function: one HTTP tool, or one enabled tool of an MCP server.
    `headers` already includes the decrypted secret headers."""

    function: str
    description: str
    parameters: Mapping[str, Any]
    tool_id: Any
    kind: str
    headers: Mapping[str, str]
    timeout_secs: float
    http: HttpToolConfig | None = None
    mcp: McpServerConfig | None = None
    remote_name: str | None = None
    confirm: bool = False

    @property
    def host(self) -> str | None:
        url = self.http.url if self.http else (self.mcp.url if self.mcp else None)
        return urlsplit(url.replace("{", "").replace("}", "")).hostname if url else None


def truncate(text: str, limit: int = MAX_RESULT_CHARS) -> str:
    return text if len(text) <= limit else text[: limit - len(TRUNCATED)] + TRUNCATED


def argument_error(schema: Mapping[str, Any], arguments: Mapping[str, Any]) -> str | None:
    error = best_match(Draft202012Validator(dict(schema)).iter_errors(dict(arguments)))
    if error is None:
        return None
    where = "/".join(str(p) for p in error.absolute_path)
    return (where + ": " if where else "") + str(error.message)


def _scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"))
    return str(value)


@dataclass(frozen=True, slots=True)
class HttpCall:
    method: str
    url: str
    params: list[tuple[str, str | int | float | bool | None]]
    json_body: dict[str, Any] | None


def build_http_call(config: HttpToolConfig, arguments: Mapping[str, Any]) -> HttpCall:
    """Path placeholders take URL-encoded argument values (a value can never add
    path segments); other arguments go to the query (GET, DELETE) or JSON body."""
    url = config.url
    rest = dict(arguments)
    for name in url_placeholders(config.url):
        value = rest.pop(name, None)
        if isinstance(value, (dict, list)) or value is None:
            raise ValueError(name + " must be a single value")
        url = url.replace("{" + name + "}", quote(_scalar(value), safe=""))
    if config.method in ("GET", "DELETE"):
        params: list[tuple[str, str | int | float | bool | None]] = []
        for key, value in rest.items():
            if value is None:
                continue
            values = value if isinstance(value, list) else [value]
            params.extend((key, _scalar(v)) for v in values)
        return HttpCall(config.method, url, params, None)
    return HttpCall(config.method, url, [], rest)


def _render_body(response: httpx.Response, body: bytes) -> str:
    text = body.decode(response.encoding or "utf-8", errors="replace")
    if "json" in response.headers.get("content-type", ""):
        try:
            return json.dumps(json.loads(text), ensure_ascii=False, separators=(",", ":"))
        except ValueError:
            return text
    return text


def _timeout(seconds: float) -> ToolOutcome:
    return ToolOutcome(
        ToolStatus.TIMEOUT,
        "The tool did not respond in time.",
        error="No response within " + str(seconds) + " s",
    )


async def run_http(
    client: httpx.AsyncClient, tool: BoundTool, arguments: Mapping[str, Any]
) -> ToolOutcome:
    if tool.http is None:
        raise ValueError("not an HTTP tool")
    try:
        call = build_http_call(tool.http, arguments)
    except ValueError as exc:
        return ToolOutcome(ToolStatus.INVALID_ARGUMENTS, "Invalid arguments: " + str(exc))
    headers = {"accept": "application/json, text/plain;q=0.9, */*;q=0.5", **tool.headers}
    chunks: list[bytes] = []
    truncated = False
    try:
        async with asyncio.timeout(tool.timeout_secs):
            async with client.stream(
                call.method,
                call.url,
                params=call.params,
                json=call.json_body,
                headers=headers,
                timeout=tool.timeout_secs,
            ) as response:
                size = 0
                async for chunk in response.aiter_bytes():
                    chunks.append(chunk)
                    size += len(chunk)
                    if size >= MAX_RESPONSE_BYTES:
                        truncated = True
                        break
    except EgressBlockedError as exc:
        return ToolOutcome(ToolStatus.BLOCKED, BLOCKED_TEXT, error=str(exc))
    except (TimeoutError, httpx.TimeoutException):
        return _timeout(tool.timeout_secs)
    except httpx.HTTPError as exc:
        return ToolOutcome(
            ToolStatus.UNAVAILABLE,
            "The tool could not be reached.",
            error="Could not reach the tool (" + type(exc).__name__ + ")",
        )
    body = b"".join(chunks)[:MAX_RESPONSE_BYTES]
    text = _render_body(response, body) + (TRUNCATED if truncated else "")
    status = response.status_code
    if response.is_redirect:
        return ToolOutcome(
            ToolStatus.ERROR,
            "The tool endpoint redirected, which is not allowed.",
            http_status=status,
            error="Redirect not followed (HTTP " + str(status) + ")",
        )
    if response.is_error:
        return ToolOutcome(
            ToolStatus.ERROR,
            truncate("The tool failed with HTTP " + str(status) + ": " + text),
            http_status=status,
            error=("HTTP " + str(status) + ": " + text)[:500],
        )
    return ToolOutcome(ToolStatus.OK, truncate(text or "(empty response)"), http_status=status)


# --- MCP ---------------------------------------------------------------------


def _leaves(exc: BaseException) -> list[BaseException]:
    if isinstance(exc, BaseExceptionGroup):
        found: list[BaseException] = []
        for inner in exc.exceptions:
            found += _leaves(inner)
        return found
    return [exc]


def mcp_failure(exc: BaseException, timeout_secs: float) -> ToolOutcome:
    """anyio wraps failures in exception groups; report the most specific cause."""
    leaves = _leaves(exc)
    for leaf in leaves:
        if isinstance(leaf, EgressBlockedError):
            return ToolOutcome(ToolStatus.BLOCKED, BLOCKED_TEXT, error=str(leaf))
        if isinstance(leaf, ToolSetupError):
            return ToolOutcome(
                ToolStatus.UNAVAILABLE, "The tool is not available right now.", error=str(leaf)
            )
    for leaf in leaves:
        if isinstance(leaf, (TimeoutError, httpx.TimeoutException)):
            return _timeout(timeout_secs)
    for leaf in leaves:
        if isinstance(leaf, httpx.HTTPStatusError):
            code = leaf.response.status_code
            hint = " (sign in to the MCP server again)" if code in (401, 403) else ""
            return ToolOutcome(
                ToolStatus.UNAVAILABLE,
                "The tool server rejected the request.",
                http_status=code,
                error="MCP server responded with HTTP " + str(code) + hint,
            )
        if isinstance(leaf, McpError):
            return ToolOutcome(
                ToolStatus.ERROR,
                truncate("The tool failed: " + leaf.error.message),
                error=leaf.error.message[:500],
            )
    first = leaves[0] if leaves else exc
    return ToolOutcome(
        ToolStatus.UNAVAILABLE,
        "The tool could not be reached.",
        error="MCP connection failed (" + type(first).__name__ + ")",
    )


@asynccontextmanager
async def mcp_session(
    transport: httpx.AsyncBaseTransport,
    url: str,
    headers: Mapping[str, str],
    timeout_secs: float,
) -> AsyncIterator[ClientSession]:
    """One MCP session over Streamable HTTP. stdio servers are not supported:
    the platform never starts processes on behalf of a workspace."""
    async with (
        httpx.AsyncClient(
            transport=SharedTransport(transport),
            headers=dict(headers),
            timeout=timeout_secs,
            follow_redirects=False,
        ) as client,
        streamable_http_client(url, http_client=client) as (read, write, _),
        ClientSession(read, write, read_timeout_seconds=timedelta(seconds=timeout_secs)) as session,
    ):
        await session.initialize()
        yield session


@asynccontextmanager
async def stdio_session(server: StdioServer, timeout_secs: float) -> AsyncIterator[ClientSession]:
    """Starts an operator-allowed local MCP server and opens a session with it."""
    params = StdioServerParameters(
        command=server.command, args=server.args, env=server.env or None, cwd=server.cwd
    )
    async with (
        stdio_client(params) as (read, write),
        ClientSession(read, write, read_timeout_seconds=timedelta(seconds=timeout_secs)) as session,
    ):
        await session.initialize()
        yield session


async def discover(opener: SessionOpener, timeout_secs: float) -> list[McpToolInfo]:
    """Lists the tools the server offers. Raises the original exception on failure."""
    tools: list[McpToolInfo] = []
    async with asyncio.timeout(timeout_secs * 2):
        async with opener() as session:
            cursor: str | None = None
            for _ in range(MAX_DISCOVERY_PAGES):
                page = await session.list_tools(cursor)
                for tool in page.tools:
                    schema = tool.inputSchema if isinstance(tool.inputSchema, dict) else {}
                    if schema.get("type") != "object":
                        schema = {"type": "object", "properties": {}}
                    tools.append(
                        McpToolInfo(
                            name=tool.name[:128],
                            description=(tool.description or "")[:4000],
                            input_schema=schema,
                        )
                    )
                cursor = page.nextCursor
                if not cursor:
                    break
    return tools[:200]


def _mcp_content(result: Any) -> str:
    texts: list[str] = []
    for item in result.content or []:
        kind = getattr(item, "type", "")
        if kind == "text":
            texts.append(item.text)
        elif kind == "resource" and hasattr(item.resource, "text"):
            texts.append(item.resource.text)
        else:
            texts.append("[" + str(kind) + " content omitted]")
    if not texts and result.structuredContent is not None:
        texts.append(json.dumps(result.structuredContent, ensure_ascii=False))
    return "\n".join(texts)


async def run_mcp(
    connection: McpConnection, tool: BoundTool, arguments: Mapping[str, Any]
) -> ToolOutcome:
    if tool.remote_name is None:
        raise ValueError("not an MCP tool")
    try:
        result = await connection.call(tool.remote_name, dict(arguments), tool.timeout_secs)
    except Exception as exc:
        return mcp_failure(exc, tool.timeout_secs)
    text = _mcp_content(result)
    if result.isError:
        return ToolOutcome(
            ToolStatus.ERROR, truncate("The tool failed: " + text), error=text[:500] or "isError"
        )
    return ToolOutcome(ToolStatus.OK, truncate(text or "(empty result)"))
