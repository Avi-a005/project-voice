from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Response, UploadFile, status

from app.api.deps import AdminCtx, KnowledgeServiceDep, MemberCtx, rate_limit_provider_ops
from app.core.errors import UnprocessableError
from app.models import KnowledgeBase, KnowledgeDocument
from app.schemas.knowledge import (
    DocumentDetail,
    DocumentOut,
    DocumentUpdate,
    KnowledgeBaseCreate,
    KnowledgeBaseOut,
    KnowledgeBaseUpdate,
    SearchHitOut,
    SearchOut,
    SearchRequest,
    TextDocumentCreate,
    UrlDocumentCreate,
)

router = APIRouter(prefix="/knowledge-bases", tags=["knowledge"])
ProviderOps = [Depends(rate_limit_provider_ops)]
PREVIEW_CHARS = 4000


def _base(kb: KnowledgeBase, stats: dict[str, int]) -> KnowledgeBaseOut:
    return KnowledgeBaseOut.model_validate(kb).model_copy(update=stats)


def _user(ctx: MemberCtx) -> uuid.UUID | None:
    return ctx.principal.user.id if ctx.principal.user else None


def _detail(document: KnowledgeDocument) -> DocumentDetail:
    return DocumentDetail.model_validate(
        {
            **DocumentOut.model_validate(document).model_dump(),
            "text_preview": document.text[:PREVIEW_CHARS],
            "text_length": len(document.text),
        }
    )


@router.get("", summary="List knowledge bases with document counts")
async def list_knowledge_bases(
    ctx: MemberCtx, service: KnowledgeServiceDep
) -> list[KnowledgeBaseOut]:
    return [_base(kb, stats) for kb, stats in await service.list_bases(ctx.workspace)]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    dependencies=ProviderOps,
    summary="Create a knowledge base (embeds a test sentence to check the model)",
)
async def create_knowledge_base(
    body: KnowledgeBaseCreate, ctx: AdminCtx, service: KnowledgeServiceDep
) -> KnowledgeBaseOut:
    kb = await service.create_base(ctx.workspace, body, _user(ctx), ctx.actor)
    return _base(kb, await service.stats(kb))


@router.get("/{kb_id}", summary="Get a knowledge base")
async def get_knowledge_base(
    kb_id: uuid.UUID, ctx: MemberCtx, service: KnowledgeServiceDep
) -> KnowledgeBaseOut:
    kb = await service.get_base(ctx.workspace, kb_id)
    return _base(kb, await service.stats(kb))


@router.patch("/{kb_id}", summary="Rename or describe a knowledge base")
async def update_knowledge_base(
    kb_id: uuid.UUID, body: KnowledgeBaseUpdate, ctx: AdminCtx, service: KnowledgeServiceDep
) -> KnowledgeBaseOut:
    kb = await service.update_base(ctx.workspace, kb_id, body, ctx.actor)
    return _base(kb, await service.stats(kb))


@router.delete(
    "/{kb_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a knowledge base"
)
async def delete_knowledge_base(
    kb_id: uuid.UUID, ctx: AdminCtx, service: KnowledgeServiceDep
) -> Response:
    await service.delete_base(ctx.workspace, kb_id, ctx.actor)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{kb_id}/reindex", summary="Index every document of the base again")
async def reindex_knowledge_base(
    kb_id: uuid.UUID, ctx: AdminCtx, service: KnowledgeServiceDep
) -> dict[str, int]:
    kb = await service.get_base(ctx.workspace, kb_id)
    return {"queued": await service.reindex(kb, None, ctx.actor)}


@router.get("/{kb_id}/documents", summary="List documents and their indexing status")
async def list_documents(
    kb_id: uuid.UUID, ctx: MemberCtx, service: KnowledgeServiceDep
) -> list[DocumentOut]:
    kb = await service.get_base(ctx.workspace, kb_id)
    return [DocumentOut.model_validate(d) for d in await service.list_documents(kb)]


@router.post(
    "/{kb_id}/documents/text", status_code=status.HTTP_201_CREATED, summary="Add pasted text"
)
async def add_text_document(
    kb_id: uuid.UUID, body: TextDocumentCreate, ctx: MemberCtx, service: KnowledgeServiceDep
) -> DocumentOut:
    kb = await service.get_base(ctx.workspace, kb_id)
    return DocumentOut.model_validate(await service.add_text(kb, body, _user(ctx), ctx.actor))


@router.post(
    "/{kb_id}/documents/upload",
    status_code=status.HTTP_201_CREATED,
    summary="Upload a file (PDF, Word, HTML, Markdown, text, CSV, JSON; up to 10 MB)",
)
async def upload_document(
    kb_id: uuid.UUID,
    ctx: MemberCtx,
    service: KnowledgeServiceDep,
    file: Annotated[UploadFile, File()],
) -> DocumentOut:
    kb = await service.get_base(ctx.workspace, kb_id)
    data = await file.read()
    if not data:
        raise UnprocessableError("The file is empty", code="unreadable_file")
    document = await service.add_upload(
        kb, data, file.filename or "upload", file.content_type, _user(ctx), ctx.actor
    )
    return DocumentOut.model_validate(document)


@router.post(
    "/{kb_id}/documents/url",
    status_code=status.HTTP_201_CREATED,
    dependencies=ProviderOps,
    summary="Import a web page",
)
async def add_url_document(
    kb_id: uuid.UUID, body: UrlDocumentCreate, ctx: MemberCtx, service: KnowledgeServiceDep
) -> DocumentOut:
    kb = await service.get_base(ctx.workspace, kb_id)
    return DocumentOut.model_validate(await service.add_url(kb, body, _user(ctx), ctx.actor))


@router.get("/{kb_id}/documents/{document_id}", summary="A document with its extracted text")
async def get_document(
    kb_id: uuid.UUID, document_id: uuid.UUID, ctx: MemberCtx, service: KnowledgeServiceDep
) -> DocumentDetail:
    kb = await service.get_base(ctx.workspace, kb_id)
    return _detail(await service.get_document(kb, document_id))


@router.delete(
    "/{kb_id}/documents/{document_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a document and its chunks",
)
async def delete_document(
    kb_id: uuid.UUID, document_id: uuid.UUID, ctx: MemberCtx, service: KnowledgeServiceDep
) -> Response:
    kb = await service.get_base(ctx.workspace, kb_id)
    await service.delete_document(kb, document_id, ctx.actor)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch(
    "/{kb_id}/documents/{document_id}",
    summary="Rename a document, set its tags, or schedule re-imports of a web page",
)
async def update_document(
    kb_id: uuid.UUID,
    document_id: uuid.UUID,
    body: DocumentUpdate,
    ctx: MemberCtx,
    service: KnowledgeServiceDep,
) -> DocumentOut:
    kb = await service.get_base(ctx.workspace, kb_id)
    return DocumentOut.model_validate(
        await service.update_document(kb, document_id, body, ctx.actor)
    )


@router.post("/{kb_id}/documents/{document_id}/reindex", summary="Index a document again")
async def reindex_document(
    kb_id: uuid.UUID, document_id: uuid.UUID, ctx: MemberCtx, service: KnowledgeServiceDep
) -> dict[str, int]:
    kb = await service.get_base(ctx.workspace, kb_id)
    return {"queued": await service.reindex(kb, document_id, ctx.actor)}


@router.post("/{kb_id}/search", dependencies=ProviderOps, summary="Search the knowledge base")
async def search_knowledge_base(
    kb_id: uuid.UUID, body: SearchRequest, ctx: MemberCtx, service: KnowledgeServiceDep
) -> SearchOut:
    kb = await service.get_base(ctx.workspace, kb_id)
    result = await service.search(kb, body.query, body.top_k, body.tags or None)
    return SearchOut(
        hits=[SearchHitOut.model_validate(h, from_attributes=True) for h in result.hits],
        embed_ms=result.embed_ms,
        search_ms=result.search_ms,
    )
