from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import Field, field_validator

from app.models.workspace import Role
from app.schemas.common import ApiModel, RequestModel


class ApiKeyCreate(RequestModel):
    name: str = Field(min_length=1, max_length=80)
    role: Role = Role.MEMBER
    expires_in_days: int | None = Field(default=None, ge=1, le=730)

    @field_validator("role")
    @classmethod
    def _not_owner(cls, value: Role) -> Role:
        if value is Role.OWNER:
            raise ValueError("API keys cannot hold the owner role")
        return value


class ApiKeyOut(ApiModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    name: str
    prefix: str
    role: Role
    created_by_user_id: uuid.UUID | None
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None


class ApiKeyCreated(ApiKeyOut):
    key: str = Field(description="The full secret. Shown exactly once; store it securely.")
