from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ApiKey


class ApiKeyRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def add(self, key: ApiKey) -> ApiKey:
        self.db.add(key)
        return key

    async def get_by_prefix(self, prefix: str) -> ApiKey | None:
        result = await self.db.execute(select(ApiKey).where(ApiKey.prefix == prefix))
        return result.scalar_one_or_none()

    async def get_in_workspace(self, workspace_id: uuid.UUID, key_id: uuid.UUID) -> ApiKey | None:
        result = await self.db.execute(
            select(ApiKey).where(ApiKey.id == key_id, ApiKey.workspace_id == workspace_id)
        )
        return result.scalar_one_or_none()

    async def list_for_workspace(self, workspace_id: uuid.UUID) -> list[ApiKey]:
        result = await self.db.execute(
            select(ApiKey)
            .where(ApiKey.workspace_id == workspace_id)
            .order_by(ApiKey.created_at.desc())
        )
        return list(result.scalars())

    async def touch(self, key_id: uuid.UUID, now: datetime) -> None:
        await self.db.execute(update(ApiKey).where(ApiKey.id == key_id).values(last_used_at=now))
