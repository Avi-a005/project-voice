from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import EmailStr, Field, field_validator

from app.models.workspace import Role
from app.schemas.common import ApiModel, RequestModel
from app.tools.definitions import validate_host_patterns


class WorkspaceCreate(RequestModel):
    name: str = Field(min_length=1, max_length=80)


class WorkspaceUpdate(RequestModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    # Members must sign in with two-factor or single sign-on to open the workspace.
    require_mfa: bool | None = None
    # Hosts agent tools may call: "api.example.com" or "*.example.com". [] = any public host.
    tool_allowed_hosts: list[str] | None = Field(default=None, max_length=100)

    @field_validator("tool_allowed_hosts")
    @classmethod
    def _hosts(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else validate_host_patterns(value)


class WorkspaceOut(ApiModel):
    id: uuid.UUID
    name: str
    slug: str
    created_at: datetime
    role: Role
    member_count: int
    require_mfa: bool = False
    tool_allowed_hosts: list[str] = Field(default_factory=list)


class MemberOut(ApiModel):
    user_id: uuid.UUID
    email: str
    display_name: str
    role: Role
    joined_at: datetime


class MemberAdd(RequestModel):
    """Adds an already-registered user directly. To ask someone to join, use an invitation."""

    email: EmailStr
    role: Role = Role.MEMBER


class MemberUpdate(RequestModel):
    role: Role


class InvitationCreate(RequestModel):
    email: EmailStr
    role: Role = Role.MEMBER


class InvitationOut(ApiModel):
    id: uuid.UUID
    email: str
    role: Role
    created_at: datetime
    expires_at: datetime
    email_sent_at: datetime | None
    email_error: str | None


class InvitationIssued(InvitationOut):
    url: str = Field(description="The invitation link (also emailed when email is set up)")


class InvitationPreview(ApiModel):
    """Public description of an invitation, shown on the accept page."""

    workspace_name: str
    email: str
    role: Role
    inviter_name: str | None
    expires_at: datetime
    account_exists: bool


class InvitationAccepted(ApiModel):
    workspace_id: uuid.UUID
    workspace_name: str
    role: Role
