from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


class AuditRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def add(self, entry: AuditLog) -> AuditLog:
        self.db.add(entry)
        return entry

    async def list_for_workspace(
        self,
        workspace_id: uuid.UUID,
        limit: int,
        before: tuple[datetime, uuid.UUID] | None = None,
    ) -> list[AuditLog]:
        stmt = select(AuditLog).where(AuditLog.workspace_id == workspace_id)
        if before is not None:
            stmt = stmt.where(tuple_(AuditLog.created_at, AuditLog.id) < before)
        stmt = stmt.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit)
        result = await self.db.execute(stmt)
        return list(result.scalars())
