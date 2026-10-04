from __future__ import annotations

import uuid

from fastapi import APIRouter, status

from app.api.deps import AdminCtx, DbDep, SettingsDep, UserDep
from app.schemas.api_key import ApiKeyCreate, ApiKeyCreated, ApiKeyOut
from app.services.api_keys import ApiKeyService

router = APIRouter(prefix="/api-keys", tags=["api-keys"])


@router.get("", summary="List API keys of the current workspace")
async def list_api_keys(ctx: AdminCtx, db: DbDep, settings: SettingsDep) -> list[ApiKeyOut]:
    keys = await ApiKeyService(db, settings).list(ctx.workspace)
    return [ApiKeyOut.model_validate(k) for k in keys]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Create an API key",
    description="The full key is returned only in this response.",
)
async def create_api_key(
    body: ApiKeyCreate, ctx: AdminCtx, user: UserDep, db: DbDep, settings: SettingsDep
) -> ApiKeyCreated:
    key, plaintext = await ApiKeyService(db, settings).create(
        ctx.workspace, body, ctx.role, user.id, ctx.actor
    )
    return ApiKeyCreated.model_validate(
        {**ApiKeyOut.model_validate(key).model_dump(), "key": plaintext}
    )


@router.delete("/{key_id}", summary="Revoke an API key (idempotent)")
async def revoke_api_key(
    key_id: uuid.UUID, ctx: AdminCtx, _user: UserDep, db: DbDep, settings: SettingsDep
) -> ApiKeyOut:
    key = await ApiKeyService(db, settings).revoke(ctx.workspace, key_id, ctx.actor)
    return ApiKeyOut.model_validate(key)
