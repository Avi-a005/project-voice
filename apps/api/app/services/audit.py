"""Audit trail. Entries are added to the caller's transaction so an action and its
audit record are committed atomically."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog
from app.repositories.audit import AuditRepository

ActorType = Literal["user", "api_key", "system"]


@dataclass(frozen=True, slots=True)
class Actor:
    type: ActorType
    id: uuid.UUID | None
    ip: str | None = None


def record(
    db: AsyncSession,
    actor: Actor,
    action: str,
    *,
    workspace_id: uuid.UUID | None = None,
    target_type: str | None = None,
    target_id: uuid.UUID | str | None = None,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    return AuditRepository(db).add(
        AuditLog(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            actor_type=actor.type,
            actor_id=actor.id,
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            ip_address=actor.ip,
            details=details or {},
            created_at=datetime.now(UTC),
        )
    )
