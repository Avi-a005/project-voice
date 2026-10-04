from __future__ import annotations

from fastapi import APIRouter, Request, Response, status
from sqlalchemy import select

from app.api.deps import (
    STRONG_METHODS,
    AdminCtx,
    DbDep,
    OwnerCtx,
    PrincipalDep,
    UserDep,
    ViewerCtx,
    client_ip,
)
from app.core.errors import BadRequestError
from app.core.logging import get_logger
from app.models import Conversation, Role, Workspace
from app.repositories.workspaces import WorkspaceRepository
from app.schemas.auth import WorkspaceMembership
from app.schemas.workspace import WorkspaceCreate, WorkspaceOut, WorkspaceUpdate
from app.services.audit import Actor
from app.services.workspaces import WorkspaceService
from app.storage import RecordingStore, S3Error

router = APIRouter(tags=["workspaces"])
log = get_logger(__name__)


async def _out(db: DbDep, workspace: Workspace, role: Role) -> WorkspaceOut:
    return WorkspaceOut(
        id=workspace.id,
        name=workspace.name,
        slug=workspace.slug,
        created_at=workspace.created_at,
        role=role,
        member_count=await WorkspaceRepository(db).member_count(workspace.id),
        require_mfa=workspace.require_mfa,
        tool_allowed_hosts=list(workspace.tool_allowed_hosts),
    )


@router.get("/workspaces", summary="List workspaces available to the caller")
async def list_workspaces(principal: PrincipalDep, db: DbDep) -> list[WorkspaceMembership]:
    repo = WorkspaceRepository(db)
    if principal.api_key is not None:
        workspace = await repo.get(principal.api_key.workspace_id)
        if workspace is None:
            return []
        return [
            WorkspaceMembership(
                id=workspace.id,
                name=workspace.name,
                slug=workspace.slug,
                role=principal.api_key.role,
            )
        ]
    user = principal.require_user()
    return [
        WorkspaceMembership(id=ws.id, name=ws.name, slug=ws.slug, role=role)
        for ws, role in await repo.list_for_user(user.id)
    ]


@router.post(
    "/workspaces", status_code=status.HTTP_201_CREATED, summary="Create a workspace you own"
)
async def create_workspace(
    body: WorkspaceCreate, request: Request, user: UserDep, db: DbDep
) -> WorkspaceOut:
    workspace = await WorkspaceService(db).create(
        user, body.name, Actor("user", user.id, client_ip(request))
    )
    await db.commit()
    await db.refresh(workspace)
    return await _out(db, workspace, Role.OWNER)


@router.get("/workspace", summary="Get the current workspace")
async def get_workspace(ctx: ViewerCtx, db: DbDep) -> WorkspaceOut:
    return await _out(db, ctx.workspace, ctx.role)


@router.patch("/workspace", summary="Rename the current workspace or change its sign-in policy")
async def update_workspace(body: WorkspaceUpdate, ctx: AdminCtx, db: DbDep) -> WorkspaceOut:
    service = WorkspaceService(db)
    workspace = ctx.workspace
    if body.require_mfa is not None and body.require_mfa != workspace.require_mfa:
        session = ctx.principal.session
        if body.require_mfa and (session is None or session.auth_method not in STRONG_METHODS):
            raise BadRequestError(
                "Turn on two-factor sign-in for your own account (or sign in with single "
                "sign-on) first, so you keep access.",
                code="mfa_required_for_change",
            )
        workspace = await service.set_require_mfa(workspace, body.require_mfa, ctx.actor)
    if (
        body.tool_allowed_hosts is not None
        and body.tool_allowed_hosts != workspace.tool_allowed_hosts
    ):
        workspace = await service.set_tool_hosts(workspace, body.tool_allowed_hosts, ctx.actor)
    if body.name is not None and body.name != workspace.name:
        workspace = await service.rename(workspace, body.name, ctx.actor)
    return await _out(db, workspace, ctx.role)


@router.delete(
    "/workspace",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete the current workspace and everything in it",
)
async def delete_workspace(request: Request, ctx: OwnerCtx, _user: UserDep, db: DbDep) -> Response:
    recordings: list[str] = [
        ref
        for ref in await db.scalars(
            select(Conversation.recording_path).where(
                Conversation.workspace_id == ctx.workspace.id,
                Conversation.recording_path.is_not(None),
            )
        )
        if ref
    ]
    await WorkspaceService(db).delete(ctx.workspace, ctx.actor)
    store: RecordingStore = request.app.state.recordings
    for ref in recordings:
        try:
            await store.delete(ref)
        except S3Error:
            log.warning("recording_not_deleted", workspace_id=str(ctx.workspace.id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
