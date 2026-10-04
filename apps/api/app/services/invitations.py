"""Workspace invitations by email.

An admin invites an email address with a role. The link in the email (also
shown to the admin, so it works without SMTP) lets the person join: signed-in
users whose email matches accept directly; new people create an account with
the invitation, even when public sign-up is off.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, ForbiddenError, NotFoundError
from app.core.security import digest_secret, generate_session_token
from app.mail import Mailer, MailError, templates
from app.models import Role, User, Workspace, WorkspaceInvitation
from app.repositories.users import UserRepository
from app.repositories.workspaces import WorkspaceRepository
from app.services import audit
from app.services.audit import Actor
from app.services.workspaces import WorkspaceService

INVITATION_PURPOSE = "workspace-invitation"
MAX_OPEN_INVITATIONS = 100


@dataclass(frozen=True, slots=True)
class IssuedInvitation:
    invitation: WorkspaceInvitation
    url: str


class InvitationService:
    def __init__(self, db: AsyncSession, settings: Settings, mailer: Mailer) -> None:
        self.db = db
        self.settings = settings
        self.mailer = mailer
        self.workspaces = WorkspaceRepository(db)

    def _digest(self, token: str) -> str:
        return digest_secret(self.settings.secret_key.get_secret_value(), INVITATION_PURPOSE, token)

    def _url(self, token: str) -> str:
        return f"{self.settings.base_url}/invite/{token}"

    def _new_token(self, invitation: WorkspaceInvitation) -> str:
        token = generate_session_token()
        invitation.token_hash = self._digest(token)
        invitation.expires_at = datetime.now(UTC) + timedelta(
            days=self.settings.invitation_ttl_days
        )
        return token

    # --- Admin side --------------------------------------------------------

    async def list_open(self, workspace_id: uuid.UUID) -> list[WorkspaceInvitation]:
        result = await self.db.execute(
            select(WorkspaceInvitation)
            .where(
                WorkspaceInvitation.workspace_id == workspace_id,
                WorkspaceInvitation.accepted_at.is_(None),
                WorkspaceInvitation.revoked_at.is_(None),
            )
            .order_by(WorkspaceInvitation.created_at.desc())
        )
        return list(result.scalars())

    async def create(
        self,
        workspace: Workspace,
        email: str,
        role: Role,
        actor_role: Role,
        inviter: User,
        actor: Actor,
    ) -> IssuedInvitation:
        WorkspaceService.ensure_can_assign(actor_role, role)
        email = email.lower()
        existing = await UserRepository(self.db).get_by_email(email)
        if existing and await self.workspaces.get_membership(workspace.id, existing.id):
            raise ConflictError("This person is already a member", code="already_member")
        if len(await self.list_open(workspace.id)) >= MAX_OPEN_INVITATIONS:
            raise ConflictError(
                f"A workspace can have at most {MAX_OPEN_INVITATIONS} open invitations",
                code="invitation_limit",
            )
        invitation = WorkspaceInvitation(
            id=uuid.uuid4(),
            workspace_id=workspace.id,
            email=email,
            role=role,
            invited_by_user_id=inviter.id,
        )
        token = self._new_token(invitation)
        self.db.add(invitation)
        try:
            await self.db.flush()
        except IntegrityError as exc:
            await self.db.rollback()
            raise ConflictError(
                "This email already has an open invitation. Resend or revoke it.",
                code="invitation_exists",
            ) from exc
        audit.record(
            self.db,
            actor,
            "invitation.created",
            workspace_id=workspace.id,
            target_type="invitation",
            target_id=invitation.id,
            details={"email": email, "role": role.value},
        )
        await self.db.commit()
        await self._send(invitation, token, workspace, inviter)
        return IssuedInvitation(invitation, self._url(token))

    async def resend(
        self, workspace: Workspace, invitation_id: uuid.UUID, inviter: User, actor: Actor
    ) -> IssuedInvitation:
        invitation = await self._get_open(workspace.id, invitation_id)
        token = self._new_token(invitation)  # the old link stops working
        audit.record(
            self.db,
            actor,
            "invitation.resent",
            workspace_id=workspace.id,
            target_type="invitation",
            target_id=invitation.id,
        )
        await self.db.commit()
        await self._send(invitation, token, workspace, inviter)
        return IssuedInvitation(invitation, self._url(token))

    async def revoke(self, workspace: Workspace, invitation_id: uuid.UUID, actor: Actor) -> None:
        invitation = await self._get_open(workspace.id, invitation_id)
        invitation.revoked_at = datetime.now(UTC)
        audit.record(
            self.db,
            actor,
            "invitation.revoked",
            workspace_id=workspace.id,
            target_type="invitation",
            target_id=invitation.id,
            details={"email": invitation.email},
        )
        await self.db.commit()

    async def _get_open(
        self, workspace_id: uuid.UUID, invitation_id: uuid.UUID
    ) -> WorkspaceInvitation:
        invitation = await self.db.get(WorkspaceInvitation, invitation_id)
        if (
            invitation is None
            or invitation.workspace_id != workspace_id
            or invitation.accepted_at is not None
            or invitation.revoked_at is not None
        ):
            raise NotFoundError("Invitation not found")
        return invitation

    async def _send(
        self, invitation: WorkspaceInvitation, token: str, workspace: Workspace, inviter: User
    ) -> None:
        mail = templates.invitation(
            invitation.email,
            inviter.display_name,
            workspace.name,
            invitation.role.value,
            self._url(token),
            self.settings.invitation_ttl_days,
        )
        if not self.mailer.configured:
            await self.mailer.send(mail)  # development: logged
            invitation.email_sent_at = None
            invitation.email_error = "Email is not set up; share the link yourself."
        else:
            try:
                await self.mailer.send(mail)
            except MailError as exc:
                invitation.email_sent_at = None
                invitation.email_error = str(exc)[:300]
            else:
                invitation.email_sent_at = datetime.now(UTC)
                invitation.email_error = None
        await self.db.commit()

    # --- Invitee side ------------------------------------------------------

    async def find_by_token(self, token: str) -> tuple[WorkspaceInvitation, Workspace]:
        invalid = NotFoundError(
            "This invitation is invalid, expired or already used", code="invitation_invalid"
        )
        if not token or len(token) > 256:
            raise invalid
        invitation = await self.db.scalar(
            select(WorkspaceInvitation).where(WorkspaceInvitation.token_hash == self._digest(token))
        )
        if (
            invitation is None
            or invitation.accepted_at is not None
            or invitation.revoked_at is not None
            or invitation.expires_at <= datetime.now(UTC)
        ):
            raise invalid
        workspace = await self.workspaces.get(invitation.workspace_id)
        if workspace is None:
            raise invalid
        return invitation, workspace

    async def accept(self, token: str, user: User, ip: str | None) -> Workspace:
        """Adds `user` to the invitation's workspace. The caller commits."""
        invitation, workspace = await self.find_by_token(token)
        if invitation.email != user.email.lower():
            raise ForbiddenError(
                f"This invitation is for {invitation.email}. Sign in with that account.",
                code="invitation_email_mismatch",
            )
        if await self.workspaces.get_membership(workspace.id, user.id) is None:
            self.workspaces.add_member(workspace.id, user, invitation.role)
        invitation.accepted_at = datetime.now(UTC)
        invitation.accepted_by_user_id = user.id
        audit.record(
            self.db,
            Actor("user", user.id, ip),
            "invitation.accepted",
            workspace_id=workspace.id,
            target_type="invitation",
            target_id=invitation.id,
            details={"role": invitation.role.value},
        )
        return workspace
