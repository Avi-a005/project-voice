from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ProviderCredential


class CredentialRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def add(self, credential: ProviderCredential) -> ProviderCredential:
        self.db.add(credential)
        return credential

    async def get_in_workspace(
        self, workspace_id: uuid.UUID, credential_id: uuid.UUID
    ) -> ProviderCredential | None:
        result = await self.db.execute(
            select(ProviderCredential).where(
                ProviderCredential.id == credential_id,
                ProviderCredential.workspace_id == workspace_id,
            )
        )
        return result.scalar_one_or_none()

    async def list_for_workspace(self, workspace_id: uuid.UUID) -> list[ProviderCredential]:
        result = await self.db.execute(
            select(ProviderCredential)
            .where(ProviderCredential.workspace_id == workspace_id)
            .order_by(ProviderCredential.created_at)
        )
        return list(result.scalars())

    async def label_exists(
        self, workspace_id: uuid.UUID, label: str, exclude: uuid.UUID | None = None
    ) -> bool:
        stmt = select(ProviderCredential.id).where(
            ProviderCredential.workspace_id == workspace_id, ProviderCredential.label == label
        )
        if exclude is not None:
            stmt = stmt.where(ProviderCredential.id != exclude)
        return bool(await self.db.scalar(stmt))

    async def delete(self, credential: ProviderCredential) -> None:
        await self.db.delete(credential)
