"""Tools available to one conversation (or one test call), with tracing.

`ToolServices` is created once per process and owns the pinned HTTP transport,
the operator stdio registry and OAuth token handling. `ToolRuntime` binds the
tools of a workspace for one chat reply or voice call and executes calls: rate
limit, argument validation, sandboxed run, then a trace row. MCP sessions are
reused for the lifetime of a runtime; call `aclose()` when it ends.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from collections.abc import AsyncIterator, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import httpx
from mcp import ClientSession
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.crypto import Keyring, SealedSecret
from app.core.egress import EgressPolicy, Resolver, _system_resolver
from app.core.logging import get_logger
from app.core.pinned import PinnedTransport
from app.core.ratelimit import RateLimiter
from app.core.telemetry import TOOL_CALLS, TOOL_DURATION, tracer
from app.models import Tool, ToolExecution, Workspace
from app.providers.interfaces import ToolSpec
from app.tools.definitions import (
    HttpToolConfig,
    McpServerConfig,
    function_name,
    host_allowed,
)
from app.tools.executor import (
    BLOCKED_TEXT,
    BoundTool,
    ToolOutcome,
    ToolSetupError,
    ToolStatus,
    argument_error,
    mcp_session,
    run_http,
    run_mcp,
    stdio_session,
)
from app.tools.mcp_oauth import OAuthError, canonical_resource, refresh_tokens
from app.tools.mcp_pool import McpConnection, SessionOpener
from app.tools.stdio import StdioServer, load_stdio_servers

log = get_logger(__name__)
MAX_TRACE_ARGUMENT_BYTES = 8_000
REFRESH_MARGIN_SECS = 60


# --- Secrets ------------------------------------------------------------------


@dataclass
class ToolSecrets:
    """Encrypted per tool: secret request headers and OAuth material
    (access_token, refresh_token, client_secret)."""

    headers: dict[str, str] = field(default_factory=dict)
    oauth: dict[str, str] = field(default_factory=dict)


def _aad(tool: Tool) -> bytes:
    return ("pv:tool:" + str(tool.workspace_id) + ":" + str(tool.id)).encode()


def seal_secrets(keyring: Keyring, tool: Tool, secrets: ToolSecrets) -> None:
    payload = {"headers": secrets.headers, "oauth": secrets.oauth}
    sealed = keyring.seal(json.dumps(payload).encode(), _aad(tool))
    tool.key_id = sealed.key_id
    tool.wrapped_key = sealed.wrapped_key
    tool.ciphertext = sealed.ciphertext
    tool.secret_header_names = sorted(secrets.headers)


def open_secrets(keyring: Keyring, tool: Tool) -> ToolSecrets:
    """Raises CryptoError when the configured keys cannot decrypt the secrets."""
    sealed = SealedSecret(tool.key_id, tool.wrapped_key, tool.ciphertext)
    value = json.loads(keyring.open(sealed, _aad(tool)))
    if isinstance(value.get("headers"), dict):
        return ToolSecrets(
            headers={str(k): str(v) for k, v in value["headers"].items()},
            oauth={str(k): str(v) for k, v in (value.get("oauth") or {}).items()},
        )
    # First Phase 5 format: the blob was the header map itself.
    return ToolSecrets(headers={str(k): str(v) for k, v in value.items()})


# --- Binding ----------------------------------------------------------------------

CONFIRMED = "confirmed"
CONFIRM_SECONDS = 900
NEEDS_CONFIRMATION_TEXT = (
    "Not done yet: this action needs the caller's agreement. Tell the caller exactly what "
    "you are about to do (with the details), ask whether to go ahead, and wait for their "
    "answer. Only if they clearly agree, call this tool again with the same arguments and "
    "confirmed set to true."
)


def with_confirmation(schema: Mapping[str, Any]) -> dict[str, Any]:
    """Adds the `confirmed` flag the model sets after the caller agreed."""
    properties = dict(schema.get("properties") or {})
    properties[CONFIRMED] = {
        "type": "boolean",
        "description": "true only after the caller explicitly agreed to this action",
    }
    return {**schema, "type": "object", "properties": properties}


def confirmation_key(scope: str, function: str, arguments: Mapping[str, Any]) -> str:
    canonical = json.dumps(
        {k: v for k, v in arguments.items() if k != CONFIRMED}, sort_keys=True, default=str
    )
    digest = hashlib.sha256(canonical.encode()).hexdigest()[:32]
    return f"tool-confirm:{scope}:{function}:{digest}"


def bind(tool: Tool, secret_headers: Mapping[str, str]) -> list[BoundTool]:
    """The functions one stored tool contributes (one per enabled MCP tool)."""
    if tool.kind == "http":
        http = HttpToolConfig.model_validate(tool.config)
        return [
            BoundTool(
                function=function_name(tool.name),
                description=tool.description,
                parameters=with_confirmation(http.parameters) if http.confirm else http.parameters,
                tool_id=tool.id,
                kind="http",
                headers={**http.headers, **secret_headers},
                timeout_secs=http.timeout_secs,
                http=http,
                confirm=http.confirm,
            )
        ]
    mcp = McpServerConfig.model_validate(tool.config)
    enabled = set(mcp.enabled_tools)
    return [
        BoundTool(
            function=function_name(tool.name, remote.name),
            description=remote.description or tool.description,
            parameters=(
                with_confirmation(remote.input_schema)
                if remote.name in mcp.confirm_tools
                else remote.input_schema
            ),
            tool_id=tool.id,
            kind="mcp",
            headers={**mcp.headers, **secret_headers},
            timeout_secs=mcp.timeout_secs,
            mcp=mcp,
            remote_name=remote.name,
            confirm=remote.name in mcp.confirm_tools,
        )
        for remote in mcp.tools
        if remote.name in enabled
    ]


@dataclass
class ToolServices:
    sessionmaker: async_sessionmaker[AsyncSession]
    keyring: Keyring
    transport: httpx.AsyncBaseTransport
    client: httpx.AsyncClient
    limiter: RateLimiter
    redis: Redis
    calls_per_minute: int
    base_url: str
    stdio_servers: dict[str, StdioServer] = field(default_factory=dict)

    @classmethod
    def create(
        cls,
        settings: Settings,
        sessionmaker: async_sessionmaker[AsyncSession],
        keyring: Keyring,
        limiter: RateLimiter,
        redis: Redis,
        *,
        inner: httpx.AsyncBaseTransport | None = None,
        resolver: Resolver = _system_resolver,
        stdio_servers: dict[str, StdioServer] | None = None,
    ) -> ToolServices:
        policy = EgressPolicy(
            allow_private=settings.allow_private_tool_urls,
            private_setting="TOOL_ALLOW_PRIVATE_NETWORKS",
        )
        transport = PinnedTransport(policy, inner, resolver)
        client = httpx.AsyncClient(
            transport=transport,
            follow_redirects=False,
            limits=httpx.Limits(max_connections=100, max_keepalive_connections=20),
            headers={"user-agent": "project-voice-tools/0.5"},
        )
        return cls(
            sessionmaker=sessionmaker,
            keyring=keyring,
            transport=transport,
            client=client,
            limiter=limiter,
            redis=redis,
            calls_per_minute=settings.tool_calls_per_minute,
            base_url=settings.base_url,
            stdio_servers=(
                stdio_servers
                if stdio_servers is not None
                else load_stdio_servers(settings.mcp_stdio_config)
            ),
        )

    async def aclose(self) -> None:
        await self.client.aclose()

    @property
    def oauth_redirect_uri(self) -> str:
        return self.base_url + "/api/v1/oauth/mcp/callback"

    def session_opener(
        self, config: McpServerConfig, tool_id: uuid.UUID, headers: Mapping[str, str]
    ) -> SessionOpener:
        """Opens one MCP session: stdio servers from the operator registry, remote
        servers over Streamable HTTP (with a fresh OAuth access token if signed in)."""

        @asynccontextmanager
        async def open_session() -> AsyncIterator[ClientSession]:
            if config.transport == "stdio":
                server = self.stdio_servers.get(config.server or "")
                if server is None:
                    raise ToolSetupError(
                        "The local MCP server " + str(config.server) + " is not configured"
                    )
                async with stdio_session(server, config.timeout_secs) as session:
                    yield session
                return
            request_headers = dict(headers)
            if config.oauth is not None and config.oauth.connected:
                request_headers["authorization"] = "Bearer " + await self.access_token(tool_id)
            async with mcp_session(
                self.transport, config.url or "", request_headers, config.timeout_secs
            ) as session:
                yield session

        return open_session

    async def access_token(self, tool_id: uuid.UUID) -> str:
        """A valid access token for a signed-in MCP server, refreshed when it is
        about to expire. The row lock serializes concurrent refreshes."""
        async with self.sessionmaker() as db:
            tool = (
                await db.execute(select(Tool).where(Tool.id == tool_id).with_for_update())
            ).scalar_one_or_none()
            if tool is None:
                raise OAuthError("The MCP server was deleted")
            config = McpServerConfig.model_validate(tool.config)
            oauth = config.oauth
            secrets = open_secrets(self.keyring, tool)
            token = secrets.oauth.get("access_token")
            if oauth is None or not oauth.connected or not token:
                raise OAuthError("Sign in to this MCP server first")
            if oauth.expires_at is None or oauth.expires_at - time.time() > REFRESH_MARGIN_SECS:
                return token
            refresh = secrets.oauth.get("refresh_token")
            if not refresh or not oauth.token_endpoint or not oauth.client_id:
                raise OAuthError("The MCP sign-in expired; sign in again")
            tokens = await refresh_tokens(
                self.client,
                oauth.token_endpoint,
                refresh_token=refresh,
                client_id=oauth.client_id,
                client_secret=secrets.oauth.get("client_secret"),
                resource=canonical_resource(config.url or ""),
            )
            secrets.oauth["access_token"] = tokens.access_token
            if tokens.refresh_token:
                secrets.oauth["refresh_token"] = tokens.refresh_token
            oauth.expires_at = tokens.expires_at
            tool.config = config.model_dump(mode="json")
            seal_secrets(self.keyring, tool, secrets)
            await db.commit()
            log.info("mcp_token_refreshed", tool_id=str(tool_id))
            return tokens.access_token

    async def load(
        self, db: AsyncSession, workspace_id: uuid.UUID, tool_ids: Iterable[uuid.UUID]
    ) -> list[BoundTool]:
        """Enabled tools of the workspace among `tool_ids`. Tools that were deleted,
        disabled or cannot be decrypted are skipped (and logged)."""
        ids = list(dict.fromkeys(tool_ids))
        if not ids:
            return []
        result = await db.execute(
            select(Tool).where(Tool.workspace_id == workspace_id, Tool.id.in_(ids))
        )
        by_id = {tool.id: tool for tool in result.scalars()}
        bound: list[BoundTool] = []
        names: set[str] = set()
        for tool_id in ids:
            tool = by_id.get(tool_id)
            if tool is None or not tool.enabled:
                continue
            try:
                functions = bind(tool, open_secrets(self.keyring, tool).headers)
            except Exception:
                log.error("tool_unusable", tool_id=str(tool_id))
                continue
            for function in functions:
                if function.function not in names:
                    names.add(function.function)
                    bound.append(function)
        return bound


@dataclass(frozen=True, slots=True)
class ToolResult:
    function: str
    outcome: ToolOutcome
    duration_ms: int
    execution_id: uuid.UUID | None


def _trace_arguments(arguments: Mapping[str, Any]) -> dict[str, Any]:
    data = dict(arguments)
    if len(json.dumps(data, default=str)) > MAX_TRACE_ARGUMENT_BYTES:
        return {"_omitted": "arguments too large to store"}
    return data


class ToolRuntime:
    def __init__(
        self,
        services: ToolServices,
        workspace_id: uuid.UUID,
        tools: list[BoundTool],
        *,
        source: str,
        conversation_id: uuid.UUID | None = None,
        allowed_hosts: list[str] | None = None,
    ) -> None:
        self.services = services
        self.workspace_id = workspace_id
        self.tools = {tool.function: tool for tool in tools}
        self.source = source
        self.conversation_id = conversation_id
        self.allowed_hosts = list(allowed_hosts or [])
        # Identifies the caller's current turn. A confirmation is accepted only in a
        # later turn than the one that asked for it, so the model cannot agree on the
        # caller's behalf. Text replies use a new runtime per turn; voice sessions
        # call `next_turn()` whenever the caller speaks.
        self.turn = uuid.uuid4().hex
        self._scope = str(conversation_id) if conversation_id else uuid.uuid4().hex
        # One MCP session per server, reused by every call of this runtime.
        self._connections: dict[uuid.UUID, McpConnection] = {}

    @property
    def specs(self) -> tuple[ToolSpec, ...]:
        return tuple(
            ToolSpec(t.function, t.description or t.function, t.parameters)
            for t in self.tools.values()
        )

    def __bool__(self) -> bool:
        return bool(self.tools)

    def next_turn(self) -> None:
        self.turn = uuid.uuid4().hex

    async def _confirmed(self, tool: BoundTool, arguments: Mapping[str, Any]) -> bool:
        """True when the caller agreed in an earlier turn; otherwise records the request."""
        redis = self.services.redis
        key = confirmation_key(self._scope, tool.function, arguments)
        if arguments.get(CONFIRMED) is True:
            asked_in = await redis.get(key)
            if asked_in is not None and asked_in != self.turn:
                await redis.delete(key)
                return True
        await redis.set(key, self.turn, ex=CONFIRM_SECONDS)
        return False

    def _connection(self, tool: BoundTool) -> McpConnection:
        connection = self._connections.get(tool.tool_id)
        if connection is None:
            if tool.mcp is None:
                raise ValueError("not an MCP tool")
            opener = self.services.session_opener(tool.mcp, tool.tool_id, tool.headers)
            connection = McpConnection(opener)
            self._connections[tool.tool_id] = connection
        return connection

    async def _run_mcp(self, tool: BoundTool, arguments: Mapping[str, Any]) -> ToolOutcome:
        connection = self._connection(tool)
        reused = connection.alive and connection.calls > 0
        outcome = await run_mcp(connection, tool, arguments)
        if outcome.status is ToolStatus.UNAVAILABLE and reused:
            # The server may have dropped an idle session: reconnect once.
            await connection.aclose()
            outcome = await run_mcp(connection, tool, arguments)
        return outcome

    async def _run(
        self, tool: BoundTool | None, arguments: Mapping[str, Any], raw: str | None
    ) -> ToolOutcome:
        if tool is None:
            return ToolOutcome(ToolStatus.NOT_FOUND, "There is no tool with that name.")
        limit = await self.services.limiter.hit(
            "tools:" + str(self.workspace_id), self.services.calls_per_minute
        )
        if not limit.allowed:
            return ToolOutcome(
                ToolStatus.RATE_LIMITED,
                "Too many tool calls right now. Try again shortly.",
                error="Workspace tool call limit reached",
            )
        if raw is not None:
            return ToolOutcome(
                ToolStatus.INVALID_ARGUMENTS, "Invalid arguments: they were not a JSON object."
            )
        problem = argument_error(tool.parameters, arguments)
        if problem is not None:
            return ToolOutcome(ToolStatus.INVALID_ARGUMENTS, "Invalid arguments: " + problem)
        if not host_allowed(tool.host, self.allowed_hosts):
            return ToolOutcome(
                ToolStatus.BLOCKED,
                BLOCKED_TEXT,
                error=f"{tool.host} is not in the workspace's allowed tool destinations",
            )
        if tool.confirm and self.source != "test" and not await self._confirmed(tool, arguments):
            return ToolOutcome(ToolStatus.NEEDS_CONFIRMATION, NEEDS_CONFIRMATION_TEXT)
        if tool.confirm:
            arguments = {k: v for k, v in arguments.items() if k != CONFIRMED}
        if tool.kind == "http":
            return await run_http(self.services.client, tool, arguments)
        return await self._run_mcp(tool, arguments)

    async def execute(
        self, function: str, arguments: Mapping[str, Any], raw_arguments: str | None = None
    ) -> ToolResult:
        tool = self.tools.get(function)
        started = time.perf_counter()
        with tracer.start_as_current_span(
            "tool.call", attributes={"pv.function": function, "pv.source": self.source}
        ) as span:
            outcome = await self._run(tool, arguments, raw_arguments)
            span.set_attribute("pv.status", outcome.status.value)
        duration_ms = round((time.perf_counter() - started) * 1000)
        attrs = {"status": outcome.status.value, "source": self.source}
        TOOL_CALLS.add(1, attrs)
        TOOL_DURATION.record(duration_ms, attrs)
        execution_id = await self._trace(function, tool, arguments, outcome, duration_ms)
        log.info(
            "tool_called",
            function=function,
            status=outcome.status.value,
            duration_ms=duration_ms,
            source=self.source,
        )
        return ToolResult(function, outcome, duration_ms, execution_id)

    async def aclose(self) -> None:
        connections, self._connections = self._connections, {}
        for connection in connections.values():
            await connection.aclose()

    async def _trace(
        self,
        function: str,
        tool: BoundTool | None,
        arguments: Mapping[str, Any],
        outcome: ToolOutcome,
        duration_ms: int,
    ) -> uuid.UUID | None:
        execution = ToolExecution(
            id=uuid.uuid4(),
            workspace_id=self.workspace_id,
            tool_id=tool.tool_id if tool else None,
            conversation_id=self.conversation_id,
            function_name=function[:64],
            source=self.source,
            arguments=_trace_arguments(arguments),
            status=outcome.status.value,
            http_status=outcome.http_status,
            duration_ms=duration_ms,
            result=outcome.content,
            error=outcome.error[:500] if outcome.error else None,
        )
        try:
            async with self.services.sessionmaker() as db:
                db.add(execution)
                await db.commit()
        except Exception:
            log.warning("tool_trace_not_saved", function=function)
            return None
        return execution.id


async def load_runtime(
    services: ToolServices,
    db: AsyncSession,
    workspace_id: uuid.UUID,
    tool_ids: Iterable[uuid.UUID],
    *,
    source: str,
    conversation_id: uuid.UUID | None = None,
) -> ToolRuntime:
    tools = await services.load(db, workspace_id, tool_ids)
    workspace = await db.get(Workspace, workspace_id)
    return ToolRuntime(
        services,
        workspace_id,
        tools,
        source=source,
        conversation_id=conversation_id,
        allowed_hosts=workspace.tool_allowed_hosts if workspace else [],
    )


def now_iso() -> str:
    return datetime.now(UTC).isoformat()
