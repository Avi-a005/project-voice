from __future__ import annotations

import uuid

from fastapi import APIRouter, Response, status

from app.api.deps import AdminCtx, DbDep, UserDep, ViewerCtx
from app.models import WorkspaceMember
from app.repositories.workspaces import WorkspaceRepository
from app.schemas.workspace import MemberAdd, MemberOut, MemberUpdate
from app.services.workspaces import WorkspaceService

router = APIRouter(prefix="/members", tags=["members"])


def _out(member: WorkspaceMember) -> MemberOut:
    return MemberOut(
        user_id=member.user_id,
        email=member.user.email,
        display_name=member.user.display_name,
        role=member.role,
        joined_at=member.created_at,
    )


@router.get("", summary="List members of the current workspace")
async def list_members(ctx: ViewerCtx, db: DbDep) -> list[MemberOut]:
    return [_out(m) for m in await WorkspaceRepository(db).list_members(ctx.workspace.id)]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Add an existing user to the workspace",
    description="The user must already have an account. Email invitations are planned.",
)
async def add_member(body: MemberAdd, ctx: AdminCtx, _user: UserDep, db: DbDep) -> MemberOut:
    member = await WorkspaceService(db).add_member(
        ctx.workspace, body.email, body.role, ctx.role, ctx.actor
    )
    await db.refresh(member, attribute_names=["created_at"])
    return _out(member)


@router.patch("/{user_id}", summary="Change a member's role")
async def update_member(
    user_id: uuid.UUID, body: MemberUpdate, ctx: AdminCtx, _user: UserDep, db: DbDep
) -> MemberOut:
    member = await WorkspaceService(db).change_role(
        ctx.workspace, user_id, body.role, ctx.role, ctx.actor
    )
    await db.refresh(member, attribute_names=["user"])
    return _out(member)


@router.delete(
    "/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a member (or leave, when targeting yourself)",
)
async def remove_member(user_id: uuid.UUID, ctx: ViewerCtx, _user: UserDep, db: DbDep) -> Response:
    await WorkspaceService(db).remove_member(ctx.workspace, user_id, ctx.role, ctx.actor)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
