from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import StreamingResponse

from app.api.deps import (
    AdminCtx,
    CredentialServiceDep,
    DbDep,
    MemberCtx,
    rate_limit_provider_ops,
)
from app.models import ProviderCredential
from app.providers.catalog import get_spec
from app.providers.interfaces import ProviderKind, SpeechRequest
from app.schemas.providers import (
    CredentialCreate,
    CredentialOut,
    CredentialTestResult,
    CredentialUpdate,
    ModelOut,
    PricesUpdate,
    SpeechPreviewRequest,
    VoiceOut,
)
from app.services.credentials import kinds_of

router = APIRouter(prefix="/credentials", tags=["credentials"])
ProviderOps = [Depends(rate_limit_provider_ops)]


def _out(credential: ProviderCredential) -> CredentialOut:
    spec = get_spec(credential.provider)
    return CredentialOut(
        id=credential.id,
        provider=credential.provider,
        label=credential.label,
        kinds=kinds_of(spec) if spec else [],
        config=credential.config,
        secret_hint=credential.secret_hint,
        created_by_user_id=credential.created_by_user_id,
        created_at=credential.created_at,
        updated_at=credential.updated_at,
        last_tested_at=credential.last_tested_at,
        last_test_ok=credential.last_test_ok,
        last_test_message=credential.last_test_message,
        prices=dict(credential.prices or {}),
    )


@router.get("", summary="List provider credentials (secrets are never returned)")
async def list_credentials(ctx: MemberCtx, service: CredentialServiceDep) -> list[CredentialOut]:
    return [_out(c) for c in await service.list_all(ctx.workspace)]


@router.post("", status_code=status.HTTP_201_CREATED, summary="Store a provider credential")
async def create_credential(
    body: CredentialCreate, ctx: AdminCtx, service: CredentialServiceDep
) -> CredentialOut:
    user_id = ctx.principal.user.id if ctx.principal.user else None
    return _out(await service.create(ctx.workspace, body, user_id, ctx.actor))


@router.get("/{credential_id}", summary="Get a provider credential")
async def get_credential(
    credential_id: uuid.UUID, ctx: MemberCtx, service: CredentialServiceDep
) -> CredentialOut:
    return _out(await service.get(ctx.workspace, credential_id))


@router.patch("/{credential_id}", summary="Rename, change settings or rotate secrets")
async def update_credential(
    credential_id: uuid.UUID, body: CredentialUpdate, ctx: AdminCtx, service: CredentialServiceDep
) -> CredentialOut:
    return _out(await service.update(ctx.workspace, credential_id, body, ctx.actor))


@router.delete(
    "/{credential_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a credential"
)
async def delete_credential(
    credential_id: uuid.UUID, ctx: AdminCtx, service: CredentialServiceDep
) -> Response:
    await service.delete(ctx.workspace, credential_id, ctx.actor)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{credential_id}/test",
    dependencies=ProviderOps,
    summary="Verify the credential against the provider",
    description="Makes a lightweight authenticated call. A failed check is reported in the body.",
)
async def test_credential(
    credential_id: uuid.UUID, ctx: MemberCtx, service: CredentialServiceDep
) -> CredentialTestResult:
    credential = await service.get(ctx.workspace, credential_id)
    outcome = await service.test(credential, ctx.actor)
    return CredentialTestResult(
        ok=outcome.ok,
        kind=outcome.kind,
        latency_ms=outcome.latency_ms,
        error_code=outcome.error_code,
        message=outcome.message,
    )


@router.get(
    "/{credential_id}/models",
    dependencies=ProviderOps,
    summary="List models available to this credential",
)
async def list_credential_models(
    credential_id: uuid.UUID,
    ctx: MemberCtx,
    service: CredentialServiceDep,
    kind: Annotated[ProviderKind, Query()] = ProviderKind.LLM,
) -> list[ModelOut]:
    credential = await service.get(ctx.workspace, credential_id)
    return [ModelOut(id=m.id, name=m.name) for m in await service.list_models(credential, kind)]


@router.get(
    "/{credential_id}/voices",
    dependencies=ProviderOps,
    summary="List text-to-speech voices",
)
async def list_credential_voices(
    credential_id: uuid.UUID, ctx: MemberCtx, service: CredentialServiceDep
) -> list[VoiceOut]:
    credential = await service.get(ctx.workspace, credential_id)
    return [
        VoiceOut(id=v.id, name=v.name, language=v.language, description=v.description)
        for v in await service.list_voices(credential)
    ]


@router.post(
    "/{credential_id}/speech",
    dependencies=ProviderOps,
    summary="Synthesize a short text-to-speech preview",
    response_class=StreamingResponse,
    responses={200: {"content": {"audio/mpeg": {}}, "description": "Encoded audio stream"}},
)
async def preview_speech(
    credential_id: uuid.UUID,
    body: SpeechPreviewRequest,
    ctx: MemberCtx,
    service: CredentialServiceDep,
    db: DbDep,
) -> StreamingResponse:
    credential = await service.get(ctx.workspace, credential_id)
    stream = await service.speech(
        credential, SpeechRequest(text=body.text, voice=body.voice, model=body.model)
    )
    await db.commit()  # don't hold a pooled connection while the audio streams
    return StreamingResponse(stream.chunks, media_type=stream.content_type)


@router.put(
    "/{credential_id}/prices",
    summary="Set prices for cost reports (USD; null removes a price)",
)
async def set_prices(
    credential_id: uuid.UUID, body: PricesUpdate, ctx: AdminCtx, service: CredentialServiceDep
) -> CredentialOut:
    return _out(await service.set_prices(ctx.workspace, credential_id, body.prices, ctx.actor))
