from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ForbiddenError, NotFoundError
from app.core.security import digest_secret, generate_api_key
from app.models import ApiKey, Role, Workspace
from app.repositories.api_keys import ApiKeyRepository
from app.schemas.api_key import ApiKeyCreate
from app.services import audit
from app.services.audit import Actor
from app.services.auth import API_KEY_PURPOSE


class ApiKeyService:
    def __init__(self, db: AsyncSession, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        self.repo = ApiKeyRepository(db)

    async def create(
        self,
        workspace: Workspace,
        req: ApiKeyCreate,
        actor_role: Role,
        created_by: uuid.UUID | None,
        actor: Actor,
    ) -> tuple[ApiKey, str]:
        """Returns the stored key and its plaintext (which is never persisted)."""
        if not actor_role.at_least(req.role):
            raise ForbiddenError("You cannot create a key with a higher role than your own")
        generated = generate_api_key(production=self.settings.is_production)
        while await self.repo.get_by_prefix(generated.prefix):  # astronomically rare
            generated = generate_api_key(production=self.settings.is_production)
        key = self.repo.add(
            ApiKey(
                id=uuid.uuid4(),
                workspace_id=workspace.id,
                created_by_user_id=created_by,
                name=req.name,
                prefix=generated.prefix,
                key_hash=digest_secret(
                    self.settings.secret_key.get_secret_value(),
                    API_KEY_PURPOSE,
                    generated.plaintext,
                ),
                role=req.role,
                expires_at=(
                    datetime.now(UTC) + timedelta(days=req.expires_in_days)
                    if req.expires_in_days
                    else None
                ),
            )
        )
        audit.record(
            self.db,
            actor,
            "api_key.created",
            workspace_id=workspace.id,
            target_type="api_key",
            target_id=key.id,
            details={"name": req.name, "prefix": generated.prefix, "role": req.role.value},
        )
        await self.db.commit()
        await self.db.refresh(key)
        return key, generated.plaintext

    async def list(self, workspace: Workspace) -> list[ApiKey]:
        return await self.repo.list_for_workspace(workspace.id)

    async def revoke(self, workspace: Workspace, key_id: uuid.UUID, actor: Actor) -> ApiKey:
        key = await self.repo.get_in_workspace(workspace.id, key_id)
        if key is None:
            raise NotFoundError("API key not found")
        if key.revoked_at is None:
            key.revoked_at = datetime.now(UTC)
            audit.record(
                self.db,
                actor,
                "api_key.revoked",
                workspace_id=workspace.id,
                target_type="api_key",
                target_id=key.id,
                details={"prefix": key.prefix},
            )
            await self.db.commit()
        return key
