from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.models import Role, User, Workspace, WorkspaceMember


class WorkspaceRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get(self, workspace_id: uuid.UUID) -> Workspace | None:
        return await self.db.get(Workspace, workspace_id)

    async def slug_exists(self, slug: str) -> bool:
        return bool(await self.db.scalar(select(Workspace.id).where(Workspace.slug == slug)))

    def add(self, workspace: Workspace) -> Workspace:
        self.db.add(workspace)
        return workspace

    async def delete(self, workspace: Workspace) -> None:
        await self.db.delete(workspace)

    async def list_for_user(self, user_id: uuid.UUID) -> list[tuple[Workspace, Role]]:
        result = await self.db.execute(
            select(Workspace, WorkspaceMember.role)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .where(WorkspaceMember.user_id == user_id)
            .order_by(Workspace.created_at)
        )
        return [(ws, role) for ws, role in result.all()]

    async def member_count(self, workspace_id: uuid.UUID) -> int:
        stmt = select(func.count()).where(WorkspaceMember.workspace_id == workspace_id)
        return int(await self.db.scalar(stmt) or 0)

    async def get_membership(
        self, workspace_id: uuid.UUID, user_id: uuid.UUID
    ) -> WorkspaceMember | None:
        return await self.db.get(WorkspaceMember, (workspace_id, user_id))

    async def list_members(self, workspace_id: uuid.UUID) -> list[WorkspaceMember]:
        result = await self.db.execute(
            select(WorkspaceMember)
            .options(joinedload(WorkspaceMember.user))
            .where(WorkspaceMember.workspace_id == workspace_id)
            .order_by(WorkspaceMember.created_at)
        )
        return list(result.scalars())

    async def count_owners(self, workspace_id: uuid.UUID) -> int:
        stmt = select(func.count()).where(
            WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.role == Role.OWNER
        )
        return int(await self.db.scalar(stmt) or 0)

    def add_member(self, workspace_id: uuid.UUID, user: User, role: Role) -> WorkspaceMember:
        member = WorkspaceMember(workspace_id=workspace_id, user_id=user.id, role=role)
        member.user = user
        self.db.add(member)
        return member

    async def remove_member(self, member: WorkspaceMember) -> None:
        await self.db.delete(member)
