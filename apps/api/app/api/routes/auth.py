from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.deps import (
    DbDep,
    MailerDep,
    PrincipalDep,
    RedisDep,
    SettingsDep,
    client_ip,
    enforce_trusted_origin,
    rate_limit_by_ip,
)
from app.core.config import Settings
from app.core.errors import BadRequestError, ForbiddenError
from app.repositories.workspaces import WorkspaceRepository
from app.schemas.api_key import ApiKeyOut
from app.schemas.auth import (
    AuthOptionsOut,
    LoginRequest,
    LoginResponse,
    MeResponse,
    MfaVerifyRequest,
    PasswordResetConfirm,
    PasswordResetRequest,
    RegisterRequest,
    UserOut,
    WorkspaceMembership,
)
from app.services.auth import AuthService, IssuedSession
from app.services.invitations import InvitationService

router = APIRouter(prefix="/auth", tags=["auth"])


def set_session_cookie(response: Response, settings: Settings, issued: IssuedSession) -> None:
    response.set_cookie(
        key=settings.session_cookie_name,
        value=issued.token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
        path="/",
    )


@router.get("/options", summary="Sign-in methods offered by this instance")
async def get_auth_options(settings: SettingsDep, mailer: MailerDep) -> AuthOptionsOut:
    return AuthOptionsOut(
        password_login=settings.password_login,
        signup=settings.allow_signup and settings.password_login,
        sso=settings.sso_enabled,
        sso_display_name=settings.oidc_display_name if settings.sso_enabled else None,
        email=mailer.configured,
    )


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit_by_ip)],
    summary="Create an account (and a first workspace, or join the inviting one)",
)
async def register(
    body: RegisterRequest,
    request: Request,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
    mailer: MailerDep,
) -> MeResponse:
    enforce_trusted_origin(request, settings)
    service = AuthService(db, settings)
    ip, agent = client_ip(request), request.headers.get("user-agent")
    if body.invitation_token:
        invitations = InvitationService(db, settings, mailer)
        invitation, _ = await invitations.find_by_token(body.invitation_token)
        if invitation.email != body.email.lower():
            raise ForbiddenError(
                f"This invitation is for {invitation.email}", code="invitation_email_mismatch"
            )
        issued = await service.register(body, ip, agent, invited=True)
        await invitations.accept(body.invitation_token, issued.user, ip)
        await db.commit()
    else:
        issued = await service.register(body, ip, agent)
    set_session_cookie(response, settings, issued)
    return await user_me(db, issued)


@router.post(
    "/login",
    dependencies=[Depends(rate_limit_by_ip)],
    summary="Start a dashboard session",
    description="When the account uses two-factor sign-in the response has `mfa_required` "
    "and an `mfa_token`; finish with `POST /v1/auth/mfa/verify`.",
)
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
    redis: RedisDep,
) -> LoginResponse:
    enforce_trusted_origin(request, settings)
    result = await AuthService(db, settings, redis).login(
        body, client_ip(request), request.headers.get("user-agent")
    )
    if not isinstance(result, IssuedSession):
        return LoginResponse(
            principal_type="user", workspaces=[], mfa_required=True, mfa_token=result.token
        )
    set_session_cookie(response, settings, result)
    me = await user_me(db, result)
    return LoginResponse(**me.model_dump())


@router.post(
    "/mfa/verify",
    dependencies=[Depends(rate_limit_by_ip)],
    summary="Finish signing in with a code from the authenticator app (or a recovery code)",
)
async def verify_mfa(
    body: MfaVerifyRequest,
    request: Request,
    response: Response,
    db: DbDep,
    settings: SettingsDep,
    redis: RedisDep,
) -> MeResponse:
    enforce_trusted_origin(request, settings)
    if not body.code and not body.recovery_code:
        raise BadRequestError("Enter a code", code="code_required")
    issued = await AuthService(db, settings, redis).complete_mfa_challenge(
        body.mfa_token,
        body.code,
        body.recovery_code,
        client_ip(request),
        request.headers.get("user-agent"),
    )
    set_session_cookie(response, settings, issued)
    return await user_me(db, issued)


@router.post(
    "/password-reset",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(rate_limit_by_ip)],
    summary="Email a password reset link",
    description="Always answers 202, whether or not the account exists. Needs email (SMTP).",
)
async def request_password_reset(
    body: PasswordResetRequest,
    request: Request,
    db: DbDep,
    settings: SettingsDep,
    redis: RedisDep,
    mailer: MailerDep,
) -> Response:
    enforce_trusted_origin(request, settings)
    if not settings.password_login:
        raise ForbiddenError(
            "This instance uses single sign-on only", code="password_login_disabled"
        )
    await AuthService(db, settings, redis, mailer).request_password_reset(
        body.email, client_ip(request)
    )
    return Response(status_code=status.HTTP_202_ACCEPTED)


@router.post(
    "/password-reset/confirm",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(rate_limit_by_ip)],
    summary="Set a new password with a reset link (signs out every session)",
)
async def confirm_password_reset(
    body: PasswordResetConfirm,
    request: Request,
    db: DbDep,
    settings: SettingsDep,
    redis: RedisDep,
) -> Response:
    enforce_trusted_origin(request, settings)
    await AuthService(db, settings, redis).confirm_password_reset(
        body.token, body.password, client_ip(request)
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, summary="End the current session")
async def logout(
    request: Request, principal: PrincipalDep, db: DbDep, settings: SettingsDep
) -> Response:
    if principal.session is None:
        raise BadRequestError("Logout applies to dashboard sessions only", code="not_a_session")
    await AuthService(db, settings).logout(principal.session, client_ip(request))
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    response.delete_cookie(
        settings.session_cookie_name,
        path="/",
        httponly=True,
        secure=settings.secure_cookies,
        samesite="lax",
    )
    return response


@router.get("/me", summary="Describe the authenticated principal")
async def get_me(principal: PrincipalDep, db: DbDep) -> MeResponse:
    repo = WorkspaceRepository(db)
    if principal.api_key is not None:
        key = principal.api_key
        workspace = await repo.get(key.workspace_id)
        memberships = (
            [
                WorkspaceMembership(
                    id=workspace.id, name=workspace.name, slug=workspace.slug, role=key.role
                )
            ]
            if workspace
            else []
        )
        return MeResponse(
            principal_type="api_key",
            api_key=ApiKeyOut.model_validate(key),
            workspaces=memberships,
        )
    user = principal.require_user()
    return MeResponse(
        principal_type="user",
        user=UserOut.model_validate(user),
        workspaces=await _memberships(repo, user.id),
    )


async def _memberships(repo: WorkspaceRepository, user_id: uuid.UUID) -> list[WorkspaceMembership]:
    rows = await repo.list_for_user(user_id)
    return [
        WorkspaceMembership(id=ws.id, name=ws.name, slug=ws.slug, role=role) for ws, role in rows
    ]


async def user_me(db: DbDep, issued: IssuedSession) -> MeResponse:
    return MeResponse(
        principal_type="user",
        user=UserOut.model_validate(issued.user),
        workspaces=await _memberships(WorkspaceRepository(db), issued.user.id),
    )
