from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.deps import (
    AdminCtx,
    DbDep,
    MailerDep,
    SettingsDep,
    UserDep,
    client_ip,
    rate_limit_by_ip,
)
from app.models import Role, User
from app.repositories.users import UserRepository
from app.schemas.workspace import (
    InvitationAccepted,
    InvitationCreate,
    InvitationIssued,
    InvitationOut,
    InvitationPreview,
)
from app.services.invitations import InvitationService, IssuedInvitation

router = APIRouter(tags=["members"])


def _issued(issued: IssuedInvitation) -> InvitationIssued:
    return InvitationIssued(
        **InvitationOut.model_validate(issued.invitation).model_dump(), url=issued.url
    )


@router.get("/invitations", summary="List open invitations of the current workspace")
async def list_invitations(
    ctx: AdminCtx, db: DbDep, settings: SettingsDep, mailer: MailerDep
) -> list[InvitationOut]:
    rows = await InvitationService(db, settings, mailer).list_open(ctx.workspace.id)
    return [InvitationOut.model_validate(r) for r in rows]


@router.post(
    "/invitations",
    status_code=status.HTTP_201_CREATED,
    summary="Invite someone by email",
    description="Emails the link when email is set up. The link is returned either way, "
    "so it can be shared another way.",
)
async def create_invitation(
    body: InvitationCreate,
    ctx: AdminCtx,
    user: UserDep,
    db: DbDep,
    settings: SettingsDep,
    mailer: MailerDep,
) -> InvitationIssued:
    issued = await InvitationService(db, settings, mailer).create(
        ctx.workspace, body.email, body.role, ctx.role, user, ctx.actor
    )
    return _issued(issued)


@router.post(
    "/invitations/{invitation_id}/resend",
    summary="Send the invitation again with a new link (the old link stops working)",
)
async def resend_invitation(
    invitation_id: uuid.UUID,
    ctx: AdminCtx,
    user: UserDep,
    db: DbDep,
    settings: SettingsDep,
    mailer: MailerDep,
) -> InvitationIssued:
    issued = await InvitationService(db, settings, mailer).resend(
        ctx.workspace, invitation_id, user, ctx.actor
    )
    return _issued(issued)


@router.delete(
    "/invitations/{invitation_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke an invitation",
)
async def revoke_invitation(
    invitation_id: uuid.UUID,
    ctx: AdminCtx,
    _user: UserDep,
    db: DbDep,
    settings: SettingsDep,
    mailer: MailerDep,
) -> Response:
    await InvitationService(db, settings, mailer).revoke(ctx.workspace, invitation_id, ctx.actor)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/invitation-links/{token}",
    dependencies=[Depends(rate_limit_by_ip)],
    summary="Describe an invitation link (public, for the accept page)",
)
async def get_invitation_link(
    token: str, db: DbDep, settings: SettingsDep, mailer: MailerDep
) -> InvitationPreview:
    invitation, workspace = await InvitationService(db, settings, mailer).find_by_token(token)
    users = UserRepository(db)
    inviter: User | None = (
        await users.get(invitation.invited_by_user_id) if invitation.invited_by_user_id else None
    )
    return InvitationPreview(
        workspace_name=workspace.name,
        email=invitation.email,
        role=invitation.role,
        inviter_name=inviter.display_name if inviter else None,
        expires_at=invitation.expires_at,
        account_exists=await users.get_by_email(invitation.email) is not None,
    )


@router.post(
    "/invitation-links/{token}/accept",
    summary="Join the workspace (signed in with the invited email)",
)
async def accept_invitation(
    token: str,
    request: Request,
    user: UserDep,
    db: DbDep,
    settings: SettingsDep,
    mailer: MailerDep,
) -> InvitationAccepted:
    service = InvitationService(db, settings, mailer)
    workspace = await service.accept(token, user, client_ip(request))
    await db.commit()
    membership = await service.workspaces.get_membership(workspace.id, user.id)
    role = membership.role if membership else Role.VIEWER
    return InvitationAccepted(workspace_id=workspace.id, workspace_name=workspace.name, role=role)
