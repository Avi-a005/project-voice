from __future__ import annotations

import re
import secrets
import string
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.models import Role, User, Workspace, WorkspaceMember
from app.repositories.users import UserRepository
from app.repositories.workspaces import WorkspaceRepository
from app.services import audit
from app.services.audit import Actor


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "workspace"
    suffix = "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(6))
    return f"{base}-{suffix}"


class WorkspaceService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.repo = WorkspaceRepository(db)
        self.users = UserRepository(db)

    async def create(self, owner: User, name: str, actor: Actor) -> Workspace:
        """Creates a workspace with `owner` as its first owner. Caller commits."""
        slug = _slugify(name)
        while await self.repo.slug_exists(slug):
            slug = _slugify(name)
        workspace = self.repo.add(Workspace(id=uuid.uuid4(), name=name, slug=slug))
        await self.db.flush()
        self.repo.add_member(workspace.id, owner, Role.OWNER)
        audit.record(
            self.db,
            actor,
            "workspace.created",
            workspace_id=workspace.id,
            target_type="workspace",
            target_id=workspace.id,
            details={"name": name},
        )
        return workspace

    async def rename(self, workspace: Workspace, name: str, actor: Actor) -> Workspace:
        old = workspace.name
        workspace.name = name
        audit.record(
            self.db,
            actor,
            "workspace.renamed",
            workspace_id=workspace.id,
            target_type="workspace",
            target_id=workspace.id,
            details={"from": old, "to": name},
        )
        await self.db.commit()
        await self.db.refresh(workspace)
        return workspace

    async def set_require_mfa(self, workspace: Workspace, value: bool, actor: Actor) -> Workspace:
        workspace.require_mfa = value
        audit.record(
            self.db,
            actor,
            "workspace.mfa_required" if value else "workspace.mfa_not_required",
            workspace_id=workspace.id,
            target_type="workspace",
            target_id=workspace.id,
        )
        await self.db.commit()
        await self.db.refresh(workspace)
        return workspace

    async def set_tool_hosts(
        self, workspace: Workspace, hosts: list[str], actor: Actor
    ) -> Workspace:
        old = list(workspace.tool_allowed_hosts)
        workspace.tool_allowed_hosts = hosts
        audit.record(
            self.db,
            actor,
            "workspace.tool_hosts_changed",
            workspace_id=workspace.id,
            target_type="workspace",
            target_id=workspace.id,
            details={"from": old, "to": hosts},
        )
        await self.db.commit()
        await self.db.refresh(workspace)
        return workspace

    async def delete(self, workspace: Workspace, actor: Actor) -> None:
        # Recorded without workspace_id: the workspace (and its scoped log view) is gone,
        # but the instance-level trail keeps the deletion.
        audit.record(
            self.db,
            actor,
            "workspace.deleted",
            target_type="workspace",
            target_id=workspace.id,
            details={"name": workspace.name, "slug": workspace.slug},
        )
        await self.repo.delete(workspace)
        await self.db.commit()

    # --- Members -----------------------------------------------------------

    async def add_member(
        self, workspace: Workspace, email: str, role: Role, actor_role: Role, actor: Actor
    ) -> WorkspaceMember:
        self.ensure_can_assign(actor_role, role)
        user = await self.users.get_by_email(email)
        if user is None or not user.is_active:
            raise NotFoundError(
                "No active account uses this email. The person must sign up first.",
                code="user_not_found",
            )
        if await self.repo.get_membership(workspace.id, user.id):
            raise ConflictError("This user is already a member", code="already_member")
        member = self.repo.add_member(workspace.id, user, role)
        audit.record(
            self.db,
            actor,
            "member.added",
            workspace_id=workspace.id,
            target_type="user",
            target_id=user.id,
            details={"role": role.value},
        )
        await self.db.commit()
        return member

    async def change_role(
        self,
        workspace: Workspace,
        user_id: uuid.UUID,
        new_role: Role,
        actor_role: Role,
        actor: Actor,
    ) -> WorkspaceMember:
        member = await self._get_member(workspace.id, user_id)
        self._ensure_can_manage(actor_role, member.role)
        self.ensure_can_assign(actor_role, new_role)
        if member.role is Role.OWNER and new_role is not Role.OWNER:
            await self._ensure_not_last_owner(workspace.id)
        old = member.role
        member.role = new_role
        audit.record(
            self.db,
            actor,
            "member.role_changed",
            workspace_id=workspace.id,
            target_type="user",
            target_id=user_id,
            details={"from": old.value, "to": new_role.value},
        )
        await self.db.commit()
        return member

    async def remove_member(
        self, workspace: Workspace, user_id: uuid.UUID, actor_role: Role, actor: Actor
    ) -> None:
        member = await self._get_member(workspace.id, user_id)
        is_self = actor.type == "user" and actor.id == user_id
        if not is_self:
            self._ensure_can_manage(actor_role, member.role)
        if member.role is Role.OWNER:
            await self._ensure_not_last_owner(workspace.id)
        await self.repo.remove_member(member)
        audit.record(
            self.db,
            actor,
            "member.left" if is_self else "member.removed",
            workspace_id=workspace.id,
            target_type="user",
            target_id=user_id,
        )
        await self.db.commit()

    async def _get_member(self, workspace_id: uuid.UUID, user_id: uuid.UUID) -> WorkspaceMember:
        member = await self.repo.get_membership(workspace_id, user_id)
        if member is None:
            raise NotFoundError("Member not found")
        return member

    async def _ensure_not_last_owner(self, workspace_id: uuid.UUID) -> None:
        if await self.repo.count_owners(workspace_id) <= 1:
            raise BadRequestError("A workspace must keep at least one owner", code="last_owner")

    @staticmethod
    def ensure_can_assign(actor_role: Role, role: Role) -> None:
        # Only owners may grant ownership; admins may grant up to admin.
        if role is Role.OWNER and actor_role is not Role.OWNER:
            raise ForbiddenError("Only owners can grant the owner role")
        if not actor_role.at_least(role):
            raise ForbiddenError("You cannot grant a role higher than your own")

    @staticmethod
    def _ensure_can_manage(actor_role: Role, target_role: Role) -> None:
        if target_role is Role.OWNER and actor_role is not Role.OWNER:
            raise ForbiddenError("Only owners can modify other owners")
        if not actor_role.at_least(Role.ADMIN):
            raise ForbiddenError("Admin role required")
