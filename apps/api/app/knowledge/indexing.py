"""Indexing: chunk a document, embed the chunks, store them (run by the worker)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.crypto import Keyring
from app.knowledge.chunking import chunk_text
from app.knowledge.extract import MAX_TEXT_CHARS
from app.knowledge.ocr import Ocr, OcrError
from app.models import KnowledgeBase, KnowledgeChunk, KnowledgeDocument, ProviderCredential
from app.providers.http import ProviderHttp
from app.providers.interfaces import EmbeddingProvider, EmbeddingRequest
from app.services.credentials import CredentialService
from app.usage.recorder import estimate_tokens, save_usage, usage_event
from app.webhooks.events import emit

MAX_ATTEMPTS = 3
STALE_MINUTES = 10


class IndexingError(Exception):
    """A document cannot be indexed; the message is shown on the document."""


async def embed_all(
    embedder: EmbeddingProvider, model: str, texts: list[str], purpose: str = "document"
) -> list[list[float]]:
    vectors: list[list[float]] = []
    for start in range(0, len(texts), embedder.max_batch):
        batch = texts[start : start + embedder.max_batch]
        vectors += await embedder.embed(
            EmbeddingRequest(batch, model, "query" if purpose == "query" else "document")
        )
    return vectors


class MeteredEmbedder(EmbeddingProvider):
    """Records embedding usage. Embedding APIs used here do not report token
    counts, so tokens are estimated from the text length (marked estimated)."""

    def __init__(
        self,
        inner: EmbeddingProvider,
        sessionmaker: async_sessionmaker[AsyncSession],
        credential: ProviderCredential,
        source: str,
    ) -> None:
        self.inner = inner
        self.max_batch = inner.max_batch
        self.sessionmaker = sessionmaker
        self.workspace_id = credential.workspace_id
        self.credential_id = credential.id
        self.provider = credential.provider
        self.source = source

    async def embed(self, request: EmbeddingRequest) -> list[list[float]]:
        vectors = await self.inner.embed(request)
        chars = sum(len(t) for t in request.texts)
        await save_usage(
            self.sessionmaker,
            [
                usage_event(
                    workspace_id=self.workspace_id,
                    kind="embedding",
                    source=self.source,
                    provider=self.provider,
                    credential_id=self.credential_id,
                    model=request.model,
                    input_tokens=estimate_tokens(chars),
                    characters=chars,
                    estimated=True,
                )
            ],
        )
        return vectors


@dataclass
class KnowledgeServices:
    sessionmaker: async_sessionmaker[AsyncSession]
    keyring: Keyring
    http: ProviderHttp
    ocr: Ocr | None = None
    # Egress-checked transport for web page imports (shared with tools).
    page_transport: httpx.AsyncBaseTransport | None = None

    async def run_ocr(self, document_id: uuid.UUID) -> None:
        """Extracts the text of a scanned PDF or image waiting for OCR."""
        async with self.sessionmaker() as db:
            row = (
                await db.execute(
                    select(
                        KnowledgeDocument.pending_file,
                        KnowledgeDocument.content_type,
                        KnowledgeDocument.source_ref,
                    ).where(KnowledgeDocument.id == document_id)
                )
            ).first()
        if row is None or row[0] is None:
            return
        data, content_type, name = row
        if data is None:
            return
        if self.ocr is None or not self.ocr.available:
            raise IndexingError("OCR is not available on this server (install Tesseract)")
        is_pdf = (content_type or "") == "application/pdf" or (name or "").lower().endswith(".pdf")
        try:
            text_ = await (self.ocr.pdf(data) if is_pdf else self.ocr.image(data))
        except OcrError as exc:
            raise IndexingError(str(exc)) from exc
        text_ = text_.replace("\x00", "").strip()[:MAX_TEXT_CHARS]
        if not text_:
            raise IndexingError("OCR found no text in the file")
        async with self.sessionmaker() as db:
            await db.execute(
                update(KnowledgeDocument)
                .where(KnowledgeDocument.id == document_id)
                .values(text=text_, pending_file=None)
            )
            await db.commit()

    async def embedder(
        self, db: AsyncSession, kb: KnowledgeBase, source: str = "knowledge"
    ) -> EmbeddingProvider:
        credential = (
            await db.get(ProviderCredential, kb.credential_id) if kb.credential_id else None
        )
        if credential is None or credential.workspace_id != kb.workspace_id:
            raise IndexingError("The embedding provider of this knowledge base was deleted")
        inner = CredentialService(db, self.keyring, self.http).embedder_for(credential)
        return MeteredEmbedder(inner, self.sessionmaker, credential, source)

    async def index(self, document_id: uuid.UUID) -> None:
        await self.run_ocr(document_id)
        async with self.sessionmaker() as db:
            document = await db.get(KnowledgeDocument, document_id)
            if document is None:
                return
            kb = await db.get(KnowledgeBase, document.knowledge_base_id)
            if kb is None:
                return
            embedder = await self.embedder(db, kb)
            model, kb_id = kb.embedding_model, kb.id
            chunks = chunk_text(document.text, kb.chunk_size, kb.chunk_overlap)
        if not chunks:
            raise IndexingError("The document has no text to index")
        vectors = await embed_all(embedder, model, [c.for_embedding for c in chunks])
        sizes = {len(v) for v in vectors}
        if len(sizes) != 1 or len(vectors) != len(chunks):
            raise IndexingError("The embedding provider returned inconsistent vectors")
        dimensions = sizes.pop()
        async with self.sessionmaker() as db:
            locked = await db.execute(
                select(KnowledgeBase).where(KnowledgeBase.id == kb_id).with_for_update()
            )
            kb = locked.scalar_one()
            if kb.dimensions is None:
                kb.dimensions = dimensions
            elif kb.dimensions != dimensions:
                raise IndexingError(
                    "The embedding size changed ("
                    + str(kb.dimensions)
                    + " to "
                    + str(dimensions)
                    + "); re-index the whole knowledge base"
                )
            await db.execute(
                delete(KnowledgeChunk).where(KnowledgeChunk.document_id == document_id)
            )
            db.add_all(
                KnowledgeChunk(
                    id=uuid.uuid4(),
                    document_id=document_id,
                    knowledge_base_id=kb_id,
                    ordinal=chunk.ordinal,
                    content=chunk.content,
                    heading=chunk.heading,
                    dimensions=dimensions,
                    embedding=vector,
                )
                for chunk, vector in zip(chunks, vectors, strict=True)
            )
            document = await db.get(KnowledgeDocument, document_id)
            if document is not None:
                document.status = "ready"
                document.error = None
                document.chunk_count = len(chunks)
                document.indexed_at = datetime.now(UTC)
                await emit(
                    db,
                    kb.workspace_id,
                    "knowledge.document.ready",
                    {
                        "knowledge_base_id": str(kb.id),
                        "document_id": str(document.id),
                        "title": document.title,
                        "passages": len(chunks),
                    },
                )
            await db.commit()
