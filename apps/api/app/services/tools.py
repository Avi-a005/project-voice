"""Workspace tools: CRUD with encrypted secrets, MCP discovery and sign-in, test calls."""

from __future__ import annotations

import json
import secrets as pysecrets
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import CryptoError
from app.core.errors import (
    AppError,
    BadGatewayError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    UnprocessableError,
)
from app.core.logging import get_logger
from app.models import Agent, Tool, ToolExecution, Workspace
from app.schemas.tools import (
    McpServerIn,
    OAuthStartRequest,
    ToolCreate,
    ToolTestRequest,
    ToolUpdate,
)
from app.services import audit
from app.services.audit import Actor
from app.tools import mcp_oauth
from app.tools.definitions import McpOAuthConfig, McpServerConfig
from app.tools.executor import discover, mcp_failure
from app.tools.runtime import (
    ToolResult,
    ToolRuntime,
    ToolSecrets,
    ToolServices,
    bind,
    open_secrets,
    seal_secrets,
)

log = get_logger(__name__)
OAUTH_STATE_TTL = 600


class ToolUnreadableError(AppError):
    status_code, code = 500, "tool_unreadable"


def _check_header_overlap(plain: dict[str, str], secret_names: list[str]) -> None:
    overlap = {h.lower() for h in plain} & {h.lower() for h in secret_names}
    if overlap:
        raise UnprocessableError(
            "A header cannot be both plain and secret: " + ", ".join(sorted(overlap)),
            code="duplicate_header",
        )


def _oauth_key(state: str) -> str:
    return "mcp-oauth:" + state


class ToolService:
    def __init__(self, db: AsyncSession, services: ToolServices) -> None:
        self.db = db
        self.services = services

    # --- CRUD -------------------------------------------------------------

    async def list_all(self, workspace: Workspace) -> list[Tool]:
        result = await self.db.execute(
            select(Tool).where(Tool.workspace_id == workspace.id).order_by(Tool.name)
        )
        return list(result.scalars())

    async def get(self, workspace: Workspace, tool_id: uuid.UUID) -> Tool:
        result = await self.db.execute(
            select(Tool).where(Tool.id == tool_id, Tool.workspace_id == workspace.id)
        )
        tool = result.scalar_one_or_none()
        if tool is None:
            raise NotFoundError("Tool not found")
        return tool

    async def _name_taken(
        self, workspace: Workspace, name: str, exclude: uuid.UUID | None = None
    ) -> bool:
        query = select(Tool.id).where(Tool.workspace_id == workspace.id, Tool.name == name)
        if exclude is not None:
            query = query.where(Tool.id != exclude)
        return (await self.db.scalar(query)) is not None

    def _mcp_config(self, body: McpServerIn, previous: McpServerConfig | None) -> McpServerConfig:
        """Builds the stored config. Discovered tools (and the sign-in) are kept
        while the server stays the same."""
        if body.transport == "stdio" and body.server not in self.services.stdio_servers:
            raise UnprocessableError(
                "Unknown local MCP server. The operator lists them in MCP_STDIO_CONFIG.",
                code="unknown_stdio_server",
            )
        candidate = McpServerConfig(
            transport=body.transport, url=body.url, server=body.server, headers=body.headers
        )
        same = previous is not None and previous.endpoint == candidate.endpoint
        discovered = previous.tools if same and previous is not None else []
        unknown = sorted(set(body.enabled_tools) - {t.name for t in discovered})
        if unknown:
            raise UnprocessableError(
                "These tools were not offered by the server: " + ", ".join(unknown),
                code="unknown_mcp_tools",
            )
        not_enabled = sorted(set(body.confirm_tools) - set(body.enabled_tools))
        if not_enabled:
            raise UnprocessableError(
                "Only enabled tools can need confirmation: " + ", ".join(not_enabled),
                code="unknown_mcp_tools",
            )
        return McpServerConfig(
            transport=body.transport,
            url=body.url,
            server=body.server,
            headers=body.headers,
            timeout_secs=body.timeout_secs,
            oauth=previous.oauth if same and previous is not None else None,
            tools=discovered,
            enabled_tools=list(dict.fromkeys(body.enabled_tools)),
            confirm_tools=list(dict.fromkeys(body.confirm_tools)),
            server_name=previous.server_name if same and previous is not None else None,
        )

    async def create(
        self, workspace: Workspace, req: ToolCreate, user_id: uuid.UUID | None, actor: Actor
    ) -> Tool:
        if await self._name_taken(workspace, req.name):
            raise ConflictError("A tool with this name already exists", code="name_taken")
        config: dict[str, Any]
        if req.http is not None:
            config = req.http.model_dump(mode="json")
            _check_header_overlap(req.http.headers, list(req.secret_headers))
        else:
            mcp = req.mcp
            if mcp is None:  # the schema guarantees it
                raise UnprocessableError("mcp settings are required")
            if mcp.enabled_tools:
                raise UnprocessableError(
                    "Discover the server tools before enabling any", code="unknown_mcp_tools"
                )
            if mcp.transport == "stdio" and req.secret_headers:
                raise UnprocessableError("Local MCP servers take no headers", code="invalid")
            config = self._mcp_config(mcp, None).model_dump(mode="json")
            _check_header_overlap(mcp.headers, list(req.secret_headers))
        tool = Tool(
            id=uuid.uuid4(),
            workspace_id=workspace.id,
            kind=req.kind,
            name=req.name,
            description=req.description,
            enabled=req.enabled,
            config=config,
            created_by_user_id=user_id,
        )
        seal_secrets(self.services.keyring, tool, ToolSecrets(headers=dict(req.secret_headers)))
        self.db.add(tool)
        audit.record(
            self.db,
            actor,
            "tool.created",
            workspace_id=workspace.id,
            target_type="tool",
            target_id=tool.id,
            details={"name": req.name, "kind": req.kind},
        )
        await self.db.commit()
        await self.db.refresh(tool)
        return tool

    async def update(
        self, workspace: Workspace, tool_id: uuid.UUID, req: ToolUpdate, actor: Actor
    ) -> Tool:
        tool = await self.get(workspace, tool_id)
        changed: list[str] = []
        if req.name is not None and req.name != tool.name:
            if await self._name_taken(workspace, req.name, exclude=tool.id):
                raise ConflictError("A tool with this name already exists", code="name_taken")
            tool.name = req.name
            changed.append("name")
        if req.description is not None and req.description != tool.description:
            if tool.kind == "http" and not req.description:
                raise UnprocessableError("HTTP tools need a description", code="missing_field")
            tool.description = req.description
            changed.append("description")
        if req.enabled is not None and req.enabled != tool.enabled:
            tool.enabled = req.enabled
            changed.append("enabled")
        secrets = self._secrets(tool)
        reseal = False
        if req.secret_headers is not None:
            for name, value in req.secret_headers.items():
                existing = next((k for k in secrets.headers if k.lower() == name.lower()), None)
                if existing is not None:
                    del secrets.headers[existing]
                if value is not None:
                    secrets.headers[name] = value
                changed.append("secret_header:" + name)
            reseal = True
        if req.http is not None:
            if tool.kind != "http":
                raise UnprocessableError("This tool is not an HTTP tool", code="kind_mismatch")
            new = req.http.model_dump(mode="json")
            if new != tool.config:
                tool.config = new
                changed.append("http")
        if req.mcp is not None:
            if tool.kind != "mcp":
                raise UnprocessableError("This tool is not an MCP server", code="kind_mismatch")
            previous = McpServerConfig.model_validate(tool.config)
            new_config = self._mcp_config(req.mcp, previous)
            if new_config.transport == "stdio" and secrets.headers:
                raise UnprocessableError("Local MCP servers take no headers", code="invalid")
            if previous.oauth is not None and new_config.oauth is None:
                secrets.oauth = {}  # a different server: forget the sign-in
                reseal = True
            new = new_config.model_dump(mode="json")
            if new != tool.config:
                tool.config = new
                changed.append("mcp")
        _check_header_overlap(tool.config.get("headers", {}), list(secrets.headers))
        if reseal:
            seal_secrets(self.services.keyring, tool, secrets)
        if changed:
            audit.record(
                self.db,
                actor,
                "tool.updated",
                workspace_id=workspace.id,
                target_type="tool",
                target_id=tool.id,
                details={"changes": changed},
            )
            await self.db.commit()
            await self.db.refresh(tool)
        return tool

    async def delete(self, workspace: Workspace, tool_id: uuid.UUID, actor: Actor) -> None:
        """Also detaches the tool from agent drafts. Published versions are
        immutable; a deleted tool is skipped when they run."""
        tool = await self.get(workspace, tool_id)
        agents = await self.db.execute(select(Agent).where(Agent.workspace_id == workspace.id))
        for agent in agents.scalars():
            ids = agent.draft_config.get("tools") or []
            if str(tool.id) in ids:
                agent.draft_config = {
                    **agent.draft_config,
                    "tools": [i for i in ids if i != str(tool.id)],
                }
        audit.record(
            self.db,
            actor,
            "tool.deleted",
            workspace_id=workspace.id,
            target_type="tool",
            target_id=tool.id,
            details={"name": tool.name, "kind": tool.kind},
        )
        await self.db.delete(tool)
        await self.db.commit()

    # --- Operations -------------------------------------------------------

    def _secrets(self, tool: Tool) -> ToolSecrets:
        try:
            return open_secrets(self.services.keyring, tool)
        except (CryptoError, ValueError) as exc:
            log.error("tool_decrypt_failed", tool_id=str(tool.id))
            raise ToolUnreadableError(
                "This tool cannot be decrypted with the configured ENCRYPTION_KEYS"
            ) from exc

    @staticmethod
    def functions(tool: Tool) -> list[dict[str, Any]]:
        """What the model sees for this tool (no secrets involved)."""
        return [
            {"name": f.function, "description": f.description, "parameters": dict(f.parameters)}
            for f in bind(tool, {})
        ]

    def stdio_servers(self) -> list[dict[str, str]]:
        return [
            {"name": s.name, "description": s.description}
            for s in sorted(self.services.stdio_servers.values(), key=lambda s: s.name)
        ]

    async def discover(self, workspace: Workspace, tool: Tool, actor: Actor) -> Tool:
        if tool.kind != "mcp":
            raise UnprocessableError("Only MCP servers offer tools", code="kind_mismatch")
        config = McpServerConfig.model_validate(tool.config)
        headers = {**config.headers, **self._secrets(tool).headers}
        opener = self.services.session_opener(config, tool.id, headers)
        try:
            tools = await discover(opener, config.timeout_secs)
        except Exception as exc:
            outcome = mcp_failure(exc, config.timeout_secs)
            message = outcome.error or outcome.content
            if outcome.status.value == "blocked":
                raise UnprocessableError(message, code="egress_blocked") from exc
            if outcome.http_status == 401 and config.transport == "http":
                raise UnprocessableError(
                    "The MCP server requires sign-in. Use Sign in, or add a token header.",
                    code="mcp_auth_required",
                ) from exc
            raise BadGatewayError(message, code="mcp_unavailable") from exc
        names = {t.name for t in tools}
        config.tools = tools
        config.enabled_tools = [n for n in config.enabled_tools if n in names]
        tool.config = config.model_dump(mode="json")
        audit.record(
            self.db,
            actor,
            "tool.discovered",
            workspace_id=workspace.id,
            target_type="tool",
            target_id=tool.id,
            details={"tools": len(tools)},
        )
        await self.db.commit()
        await self.db.refresh(tool)
        return tool

    async def test(
        self, workspace: Workspace, tool: Tool, req: ToolTestRequest, actor: Actor
    ) -> ToolResult:
        functions = bind(tool, self._secrets(tool).headers)
        if not functions:
            raise UnprocessableError(
                "Enable at least one of the server tools first", code="no_functions"
            )
        names = [f.function for f in functions]
        function = req.function or names[0]
        if function not in names:
            raise UnprocessableError(
                "Unknown function. Choose one of: " + ", ".join(names), code="unknown_function"
            )
        runtime = ToolRuntime(
            self.services,
            workspace.id,
            functions,
            source="test",
            allowed_hosts=workspace.tool_allowed_hosts,
        )
        try:
            result = await runtime.execute(function, req.arguments)
        finally:
            await runtime.aclose()
        audit.record(
            self.db,
            actor,
            "tool.tested",
            workspace_id=workspace.id,
            target_type="tool",
            target_id=tool.id,
            details={"function": function, "status": result.outcome.status.value},
        )
        await self.db.commit()
        return result

    async def executions(
        self,
        workspace: Workspace,
        *,
        tool_id: uuid.UUID | None,
        conversation_id: uuid.UUID | None,
        limit: int,
    ) -> list[ToolExecution]:
        query = select(ToolExecution).where(ToolExecution.workspace_id == workspace.id)
        if tool_id is not None:
            query = query.where(ToolExecution.tool_id == tool_id)
        if conversation_id is not None:
            query = query.where(ToolExecution.conversation_id == conversation_id)
        query = query.order_by(ToolExecution.created_at.desc()).limit(limit)
        return list((await self.db.execute(query)).scalars())

    # --- MCP sign-in (OAuth) ---------------------------------------------------

    async def start_oauth(
        self,
        workspace: Workspace,
        tool: Tool,
        user_id: uuid.UUID,
        req: OAuthStartRequest,
        actor: Actor,
    ) -> str:
        """Discovers the authorization server, registers a client when needed and
        returns the URL the admin opens to sign in."""
        config = McpServerConfig.model_validate(tool.config)
        if tool.kind != "mcp" or config.transport != "http" or not config.url:
            raise UnprocessableError("Only remote MCP servers use sign-in", code="kind_mismatch")
        secrets = self._secrets(tool)
        oauth = config.oauth or McpOAuthConfig()
        redirect_uri = self.services.oauth_redirect_uri
        client = self.services.client
        try:
            server = await mcp_oauth.discover(client, config.url)
            client_secret: str | None
            if req.client_id:
                client_id, client_secret, registered = req.client_id, req.client_secret, False
            elif oauth.client_id and oauth.issuer == server.issuer:
                client_id = oauth.client_id
                client_secret = secrets.oauth.get("client_secret")
                registered = oauth.registered
            elif server.registration_endpoint:
                client_id, client_secret = await mcp_oauth.register_client(
                    client, server.registration_endpoint, redirect_uri, "Project Voice"
                )
                registered = True
            else:
                raise mcp_oauth.OAuthError(
                    "This server does not support automatic registration. Register an app with"
                    " redirect URI " + redirect_uri + " and enter its client ID."
                )
        except mcp_oauth.OAuthError as exc:
            raise UnprocessableError(str(exc), code="oauth_failed") from exc
        scope = (
            req.scopes
            if req.scopes is not None
            else (oauth.scopes or " ".join(server.scopes_supported))
        )
        oauth.issuer = server.issuer
        oauth.authorization_endpoint = server.authorization_endpoint
        oauth.token_endpoint = server.token_endpoint
        oauth.client_id = client_id
        oauth.registered = registered
        oauth.scopes = scope
        config.oauth = oauth
        tool.config = config.model_dump(mode="json")
        if client_secret:
            secrets.oauth["client_secret"] = client_secret
        else:
            secrets.oauth.pop("client_secret", None)
        seal_secrets(self.services.keyring, tool, secrets)
        verifier, challenge = mcp_oauth.pkce_pair()
        state = pysecrets.token_urlsafe(32)
        pending = {
            "tool_id": str(tool.id),
            "workspace_id": str(workspace.id),
            "user_id": str(user_id),
            "verifier": verifier,
        }
        await self.services.redis.set(_oauth_key(state), json.dumps(pending), ex=OAUTH_STATE_TTL)
        audit.record(
            self.db,
            actor,
            "tool.oauth_started",
            workspace_id=workspace.id,
            target_type="tool",
            target_id=tool.id,
            details={"issuer": server.issuer, "registered": registered},
        )
        await self.db.commit()
        return mcp_oauth.authorization_url(
            server.authorization_endpoint,
            client_id=client_id,
            redirect_uri=redirect_uri,
            challenge=challenge,
            state=state,
            scope=scope,
            resource=mcp_oauth.canonical_resource(config.url),
        )

    async def complete_oauth(
        self, state: str, code: str, user_id: uuid.UUID, ip: str | None
    ) -> Tool:
        """Finishes the sign-in: the state is single-use and bound to the admin who
        started it; the code is exchanged with the PKCE verifier."""
        raw = await self.services.redis.getdel(_oauth_key(state))
        if not raw:
            raise UnprocessableError(
                "This sign-in link expired or was already used. Start again.",
                code="oauth_state_invalid",
            )
        pending = json.loads(raw)
        if pending["user_id"] != str(user_id):
            raise ForbiddenError("This sign-in was started by another user", code="oauth_user")
        tool = await self.db.scalar(
            select(Tool).where(
                Tool.id == uuid.UUID(pending["tool_id"]),
                Tool.workspace_id == uuid.UUID(pending["workspace_id"]),
            )
        )
        if tool is None:
            raise NotFoundError("Tool not found")
        config = McpServerConfig.model_validate(tool.config)
        oauth = config.oauth
        if oauth is None or not oauth.token_endpoint or not oauth.client_id or not config.url:
            raise UnprocessableError("Start the sign-in again", code="oauth_state_invalid")
        secrets = self._secrets(tool)
        try:
            tokens = await mcp_oauth.exchange_code(
                self.services.client,
                oauth.token_endpoint,
                code=code,
                verifier=pending["verifier"],
                redirect_uri=self.services.oauth_redirect_uri,
                client_id=oauth.client_id,
                client_secret=secrets.oauth.get("client_secret"),
                resource=mcp_oauth.canonical_resource(config.url),
            )
        except mcp_oauth.OAuthError as exc:
            raise UnprocessableError(str(exc), code="oauth_failed") from exc
        secrets.oauth["access_token"] = tokens.access_token
        if tokens.refresh_token:
            secrets.oauth["refresh_token"] = tokens.refresh_token
        else:
            secrets.oauth.pop("refresh_token", None)
        oauth.connected = True
        oauth.connected_at = datetime.now(UTC).isoformat()
        oauth.expires_at = tokens.expires_at
        tool.config = config.model_dump(mode="json")
        seal_secrets(self.services.keyring, tool, secrets)
        audit.record(
            self.db,
            Actor("user", user_id, ip),
            "tool.oauth_connected",
            workspace_id=tool.workspace_id,
            target_type="tool",
            target_id=tool.id,
            details={"issuer": oauth.issuer},
        )
        await self.db.commit()
        await self.db.refresh(tool)
        return tool

    async def disconnect_oauth(self, workspace: Workspace, tool: Tool, actor: Actor) -> Tool:
        config = McpServerConfig.model_validate(tool.config)
        if config.oauth is None:
            return tool
        secrets = self._secrets(tool)
        for key in ("access_token", "refresh_token"):
            secrets.oauth.pop(key, None)
        config.oauth.connected = False
        config.oauth.connected_at = None
        config.oauth.expires_at = None
        tool.config = config.model_dump(mode="json")
        seal_secrets(self.services.keyring, tool, secrets)
        audit.record(
            self.db,
            actor,
            "tool.oauth_disconnected",
            workspace_id=workspace.id,
            target_type="tool",
            target_id=tool.id,
        )
        await self.db.commit()
        await self.db.refresh(tool)
        return tool
