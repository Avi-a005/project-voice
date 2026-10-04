from __future__ import annotations

import uuid
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import RedirectResponse

from app.api.deps import (
    AdminCtx,
    MemberCtx,
    ToolServiceDep,
    UserDep,
    client_ip,
    rate_limit_provider_ops,
)
from app.core.errors import AppError
from app.models import Tool
from app.schemas.tools import (
    OAuthStartOut,
    OAuthStartRequest,
    StdioServerOut,
    ToolCreate,
    ToolExecutionOut,
    ToolFunctionOut,
    ToolOut,
    ToolTestRequest,
    ToolTestResult,
    ToolUpdate,
)
from app.services.tools import ToolService

router = APIRouter(tags=["tools"])
ToolOps = [Depends(rate_limit_provider_ops)]


def _out(tool: Tool) -> ToolOut:
    return ToolOut(
        id=tool.id,
        kind=tool.kind,
        name=tool.name,
        description=tool.description,
        enabled=tool.enabled,
        config=tool.config,
        secret_header_names=tool.secret_header_names,
        functions=[ToolFunctionOut(**f) for f in ToolService.functions(tool)],
        created_at=tool.created_at,
        updated_at=tool.updated_at,
    )


@router.get("/tools", summary="List tools (secret header values are never returned)")
async def list_tools(ctx: MemberCtx, service: ToolServiceDep) -> list[ToolOut]:
    return [_out(t) for t in await service.list_all(ctx.workspace)]


@router.post(
    "/tools", status_code=status.HTTP_201_CREATED, summary="Create an HTTP tool or MCP server"
)
async def create_tool(body: ToolCreate, ctx: AdminCtx, service: ToolServiceDep) -> ToolOut:
    user_id = ctx.principal.user.id if ctx.principal.user else None
    return _out(await service.create(ctx.workspace, body, user_id, ctx.actor))


@router.get("/tools/stdio-servers", summary="Local MCP servers the operator allows")
async def list_stdio_servers(ctx: MemberCtx, service: ToolServiceDep) -> list[StdioServerOut]:
    return [StdioServerOut(**s) for s in service.stdio_servers()]


@router.get("/tools/{tool_id}", summary="Get a tool")
async def get_tool(tool_id: uuid.UUID, ctx: MemberCtx, service: ToolServiceDep) -> ToolOut:
    return _out(await service.get(ctx.workspace, tool_id))


@router.patch("/tools/{tool_id}", summary="Update a tool, enable MCP tools or rotate secrets")
async def update_tool(
    tool_id: uuid.UUID, body: ToolUpdate, ctx: AdminCtx, service: ToolServiceDep
) -> ToolOut:
    return _out(await service.update(ctx.workspace, tool_id, body, ctx.actor))


@router.delete("/tools/{tool_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a tool")
async def delete_tool(tool_id: uuid.UUID, ctx: AdminCtx, service: ToolServiceDep) -> None:
    await service.delete(ctx.workspace, tool_id, ctx.actor)


@router.post(
    "/tools/{tool_id}/discover",
    dependencies=ToolOps,
    summary="Fetch the tools an MCP server offers",
)
async def discover_tools(tool_id: uuid.UUID, ctx: AdminCtx, service: ToolServiceDep) -> ToolOut:
    tool = await service.get(ctx.workspace, tool_id)
    return _out(await service.discover(ctx.workspace, tool, ctx.actor))


@router.post(
    "/tools/{tool_id}/test", dependencies=ToolOps, summary="Call a tool with test arguments"
)
async def test_tool(
    tool_id: uuid.UUID, body: ToolTestRequest, ctx: AdminCtx, service: ToolServiceDep
) -> ToolTestResult:
    tool = await service.get(ctx.workspace, tool_id)
    result = await service.test(ctx.workspace, tool, body, ctx.actor)
    return ToolTestResult(
        function=result.function,
        status=result.outcome.status.value,
        content=result.outcome.content,
        http_status=result.outcome.http_status,
        error=result.outcome.error,
        duration_ms=result.duration_ms,
        execution_id=result.execution_id,
    )


@router.get("/tool-executions", summary="Tool call traces, newest first")
async def list_tool_executions(
    ctx: MemberCtx,
    service: ToolServiceDep,
    tool_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[ToolExecutionOut]:
    rows = await service.executions(
        ctx.workspace, tool_id=tool_id, conversation_id=conversation_id, limit=limit
    )
    return [ToolExecutionOut.model_validate(r) for r in rows]


@router.post(
    "/tools/{tool_id}/oauth/start",
    dependencies=ToolOps,
    summary="Start signing in to an MCP server (returns the URL to open)",
)
async def start_oauth(
    tool_id: uuid.UUID,
    body: OAuthStartRequest,
    ctx: AdminCtx,
    user: UserDep,
    service: ToolServiceDep,
) -> OAuthStartOut:
    tool = await service.get(ctx.workspace, tool_id)
    url = await service.start_oauth(ctx.workspace, tool, user.id, body, ctx.actor)
    return OAuthStartOut(authorization_url=url, redirect_uri=service.services.oauth_redirect_uri)


@router.post("/tools/{tool_id}/oauth/disconnect", summary="Forget the MCP sign-in")
async def disconnect_oauth(tool_id: uuid.UUID, ctx: AdminCtx, service: ToolServiceDep) -> ToolOut:
    tool = await service.get(ctx.workspace, tool_id)
    return _out(await service.disconnect_oauth(ctx.workspace, tool, ctx.actor))


@router.get(
    "/oauth/mcp/callback",
    summary="Redirect target of MCP sign-in (opened by the browser)",
    response_class=RedirectResponse,
)
async def oauth_callback(
    request: Request,
    user: UserDep,
    service: ToolServiceDep,
    state: str = "",
    code: str = "",
    error: str = "",
    error_description: str = "",
) -> RedirectResponse:
    base = service.services.base_url + "/tools?"
    if error or not code or not state:
        message = error_description or error or "The sign-in was cancelled"
        if state:
            await service.services.redis.delete("mcp-oauth:" + state)
        return RedirectResponse(base + urlencode({"oauth": "error", "message": message[:200]}), 303)
    try:
        tool = await service.complete_oauth(state, code, user.id, client_ip(request))
    except AppError as exc:
        return RedirectResponse(base + urlencode({"oauth": "error", "message": exc.detail}), 303)
    return RedirectResponse(base + urlencode({"oauth": "connected", "tool": tool.name}), 303)
