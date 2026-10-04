from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import EmailStr, Field

from app.models.workspace import Role
from app.schemas.api_key import ApiKeyOut
from app.schemas.common import ApiModel, RequestModel

# NIST SP 800-63B: favour length over composition rules; cap length to bound hashing cost.
PASSWORD_MIN, PASSWORD_MAX = 12, 128


class RegisterRequest(RequestModel):
    email: EmailStr
    password: str = Field(min_length=PASSWORD_MIN, max_length=PASSWORD_MAX)
    display_name: str = Field(min_length=1, max_length=120)
    workspace_name: str | None = Field(default=None, min_length=1, max_length=80)
    # Token from an invitation link: joins that workspace instead of creating one,
    # and works when public sign-up is off. The email must match the invitation.
    invitation_token: str | None = Field(default=None, max_length=256)


class LoginRequest(RequestModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=PASSWORD_MAX)


class MfaVerifyRequest(RequestModel):
    mfa_token: str = Field(min_length=1, max_length=256)
    code: str | None = Field(default=None, max_length=12, description="Code from the app")
    recovery_code: str | None = Field(default=None, max_length=32)


class UserOut(ApiModel):
    id: uuid.UUID
    email: str
    display_name: str
    created_at: datetime
    mfa_enabled: bool = False
    has_password: bool = True
    sso_linked: bool = False


class WorkspaceMembership(ApiModel):
    id: uuid.UUID
    name: str
    slug: str
    role: Role


class MeResponse(ApiModel):
    principal_type: Literal["user", "api_key"]
    user: UserOut | None = None
    api_key: ApiKeyOut | None = None
    workspaces: list[WorkspaceMembership]


class LoginResponse(MeResponse):
    """The signed-in user, or (`mfa_required`) a token for `/v1/auth/mfa/verify`."""

    mfa_required: bool = False
    mfa_token: str | None = None


class AuthOptionsOut(ApiModel):
    """What the sign-in page offers on this instance (public)."""

    password_login: bool
    signup: bool
    sso: bool
    sso_display_name: str | None = None
    email: bool = Field(description="Outgoing email is set up (password reset, invitations)")


class PasswordResetRequest(RequestModel):
    email: EmailStr


class PasswordResetConfirm(RequestModel):
    token: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=PASSWORD_MIN, max_length=PASSWORD_MAX)


# --- Account (the signed-in user) ----------------------------------------------


class AccountUpdate(RequestModel):
    display_name: str = Field(min_length=1, max_length=120)


class PasswordChange(RequestModel):
    current_password: str | None = Field(
        default=None, max_length=PASSWORD_MAX, description="Not needed if no password is set yet"
    )
    new_password: str = Field(min_length=PASSWORD_MIN, max_length=PASSWORD_MAX)


class PasswordChanged(ApiModel):
    other_sessions_signed_out: int


class SessionOut(ApiModel):
    id: uuid.UUID
    created_at: datetime
    expires_at: datetime
    last_seen_at: datetime | None
    ip_address: str | None
    user_agent: str | None
    auth_method: str
    current: bool = False


class SessionsRevoked(ApiModel):
    revoked: int


class MfaSetupOut(ApiModel):
    secret: str = Field(description="Base32 secret for manual entry")
    otpauth_uri: str = Field(description="Show as a QR code to the authenticator app")


class MfaCode(RequestModel):
    code: str = Field(min_length=6, max_length=12)


class MfaDisable(RequestModel):
    password: str | None = Field(default=None, max_length=PASSWORD_MAX)
    code: str | None = Field(default=None, max_length=12)
    recovery_code: str | None = Field(default=None, max_length=32)


class RecoveryCodesOut(ApiModel):
    recovery_codes: list[str] = Field(description="Shown once; each works one time")
