"""The signed-in user's own account: profile, password, sessions, two-factor sign-in."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.deps import (
    DbDep,
    PrincipalDep,
    SettingsDep,
    UserDep,
    client_ip,
    rate_limit_secret_checks,
)
from app.schemas.auth import (
    AccountUpdate,
    MfaCode,
    MfaDisable,
    MfaSetupOut,
    PasswordChange,
    PasswordChanged,
    RecoveryCodesOut,
    SessionOut,
    SessionsRevoked,
    UserOut,
)
from app.services import audit
from app.services.audit import Actor
from app.services.auth import AuthService
from app.services.mfa import MfaService

router = APIRouter(prefix="/account", tags=["account"])
# Endpoints that check a password or a two-factor code get the sign-in rate limit.
GUESS_LIMIT = [Depends(rate_limit_secret_checks)]


@router.patch("", summary="Change your display name")
async def update_account(
    body: AccountUpdate, request: Request, user: UserDep, db: DbDep
) -> UserOut:
    user.display_name = body.display_name
    audit.record(db, Actor("user", user.id, client_ip(request)), "account.updated")
    await db.commit()
    return UserOut.model_validate(user)


@router.post(
    "/password",
    summary="Change (or set) your password; signs out other sessions",
    dependencies=GUESS_LIMIT,
)
async def change_password(
    body: PasswordChange,
    request: Request,
    principal: PrincipalDep,
    user: UserDep,
    db: DbDep,
    settings: SettingsDep,
) -> PasswordChanged:
    count = await AuthService(db, settings).change_password(
        user, body.current_password, body.new_password, principal.session, client_ip(request)
    )
    return PasswordChanged(other_sessions_signed_out=count)


@router.get("/sessions", summary="List your active sign-in sessions")
async def list_sessions(
    principal: PrincipalDep, user: UserDep, db: DbDep, settings: SettingsDep
) -> list[SessionOut]:
    current = principal.session.id if principal.session else None
    sessions = await AuthService(db, settings).list_sessions(user.id)
    return [
        SessionOut.model_validate(s).model_copy(update={"current": s.id == current})
        for s in sessions
    ]


@router.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Sign out one session",
)
async def revoke_session(
    session_id: uuid.UUID, request: Request, user: UserDep, db: DbDep, settings: SettingsDep
) -> Response:
    await AuthService(db, settings).revoke_session(user, session_id, client_ip(request))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/sessions/revoke-others", summary="Sign out every other session")
async def revoke_other_sessions(
    request: Request, principal: PrincipalDep, user: UserDep, db: DbDep, settings: SettingsDep
) -> SessionsRevoked:
    service = AuthService(db, settings)
    keep = principal.session.id if principal.session else None
    count = await service.revoke_other_sessions(user, keep, client_ip(request), reason="user")
    await db.commit()
    return SessionsRevoked(revoked=count)


@router.post("/mfa/setup", summary="Start turning on two-factor sign-in (returns the secret)")
async def setup_mfa(
    request: Request, user: UserDep, db: DbDep, settings: SettingsDep
) -> MfaSetupOut:
    setup = await MfaService(db, settings).begin_setup(user, client_ip(request))
    return MfaSetupOut(secret=setup.secret, otpauth_uri=setup.otpauth_uri)


@router.post(
    "/mfa/enable",
    summary="Confirm a code from the app; turns two-factor on and returns recovery codes",
    dependencies=GUESS_LIMIT,
)
async def enable_mfa(
    body: MfaCode,
    request: Request,
    principal: PrincipalDep,
    user: UserDep,
    db: DbDep,
    settings: SettingsDep,
) -> RecoveryCodesOut:
    codes = await MfaService(db, settings).enable(
        user, body.code, principal.session, client_ip(request)
    )
    return RecoveryCodesOut(recovery_codes=codes)


@router.post(
    "/mfa/disable",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Turn two-factor sign-in off (password plus a code or recovery code)",
    dependencies=GUESS_LIMIT,
)
async def disable_mfa(
    body: MfaDisable, request: Request, user: UserDep, db: DbDep, settings: SettingsDep
) -> Response:
    await MfaService(db, settings).disable(
        user, body.password, body.code, body.recovery_code, client_ip(request)
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/mfa/recovery-codes", summary="Replace your recovery codes", dependencies=GUESS_LIMIT)
async def regenerate_recovery_codes(
    body: MfaCode, request: Request, user: UserDep, db: DbDep, settings: SettingsDep
) -> RecoveryCodesOut:
    codes = await MfaService(db, settings).regenerate_recovery_codes(
        user, body.code, client_ip(request)
    )
    return RecoveryCodesOut(recovery_codes=codes)
