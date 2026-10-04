"""Knowledge bases: CRUD, adding documents (upload, text, web page), search."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import (
    BadGatewayError,
    ConflictError,
    NotFoundError,
    UnprocessableError,
)
from app.knowledge.extract import ExtractionError, OcrNeededError, extract_text
from app.knowledge.fetch import FetchError, fetch_page
from app.knowledge.indexing import IndexingError, KnowledgeServices, embed_all
from app.knowledge.search import SearchResult, search
from app.knowledge.worker import KnowledgeWorker
from app.models import Agent, KnowledgeBase, KnowledgeChunk, KnowledgeDocument, Workspace
from app.providers.catalog import get_spec
from app.providers.errors import ProviderError
from app.providers.interfaces import ProviderKind
from app.repositories.credentials import CredentialRepository
from app.schemas.knowledge import (
    DocumentUpdate,
    KnowledgeBaseCreate,
    KnowledgeBaseUpdate,
    TextDocumentCreate,
    UrlDocumentCreate,
)
from app.services import audit
from app.services.audit import Actor
from app.services.credentials import to_app_error
from app.tools.runtime import ToolServices

MAX_BASES = 50
MAX_DOCUMENTS = 2000


class KnowledgeService:
    def __init__(
        self,
        db: AsyncSession,
        services: KnowledgeServices,
        tools: ToolServices,
        worker: KnowledgeWorker | None,
    ) -> None:
        self.db = db
        self.services = services
        self.tools = tools
        self.worker = worker

    # --- Bases -------------------------------------------------------------

    async def list_bases(self, workspace: Workspace) -> list[tuple[KnowledgeBase, dict[str, int]]]:
        result = await self.db.execute(
            select(KnowledgeBase)
            .where(KnowledgeBase.workspace_id == workspace.id)
            .order_by(KnowledgeBase.name)
        )
        return [(kb, await self.stats(kb)) for kb in result.scalars()]

    async def stats(self, kb: KnowledgeBase) -> dict[str, int]:
        rows = await self.db.execute(
            select(
                KnowledgeDocument.status,
                func.count(),
                func.coalesce(func.sum(KnowledgeDocument.chunk_count), 0),
            )
            .where(KnowledgeDocument.knowledge_base_id == kb.id)
            .group_by(KnowledgeDocument.status)
        )
        counts = {"documents": 0, "ready": 0, "pending": 0, "failed": 0, "chunks": 0}
        for status, count, chunks in rows.all():
            counts["documents"] += int(count)
            key = "pending" if status in ("pending", "processing") else status
            if key in counts:
                counts[key] += int(count)
            if status == "ready":
                counts["chunks"] += int(chunks)
        return counts

    async def get_base(self, workspace: Workspace, kb_id: uuid.UUID) -> KnowledgeBase:
        kb = await self.db.scalar(
            select(KnowledgeBase).where(
                KnowledgeBase.id == kb_id, KnowledgeBase.workspace_id == workspace.id
            )
        )
        if kb is None:
            raise NotFoundError("Knowledge base not found")
        return kb

    async def _name_taken(
        self, workspace: Workspace, name: str, exclude: uuid.UUID | None = None
    ) -> bool:
        query = select(KnowledgeBase.id).where(
            KnowledgeBase.workspace_id == workspace.id, KnowledgeBase.name == name
        )
        if exclude is not None:
            query = query.where(KnowledgeBase.id != exclude)
        return (await self.db.scalar(query)) is not None

    async def create_base(
        self,
        workspace: Workspace,
        req: KnowledgeBaseCreate,
        user_id: uuid.UUID | None,
        actor: Actor,
    ) -> KnowledgeBase:
        existing = await self.db.scalar(
            select(func.count()).where(KnowledgeBase.workspace_id == workspace.id)
        )
        if (existing or 0) >= MAX_BASES:
            raise UnprocessableError("This workspace has too many knowledge bases", code="limit")
        if await self._name_taken(workspace, req.name):
            raise ConflictError("A knowledge base with this name exists", code="name_taken")
        credential = await CredentialRepository(self.db).get_in_workspace(
            workspace.id, req.credential_id
        )
        spec = get_spec(credential.provider) if credential else None
        if credential is None or spec is None or ProviderKind.EMBEDDING not in spec.kinds:
            raise UnprocessableError(
                "Choose a provider that supports embeddings", code="capability_unsupported"
            )
        kb = KnowledgeBase(
            id=uuid.uuid4(),
            workspace_id=workspace.id,
            name=req.name,
            description=req.description,
            credential_id=credential.id,
            embedding_model=req.embedding_model,
            chunk_size=req.chunk_size,
            chunk_overlap=req.chunk_overlap,
            created_by_user_id=user_id,
        )
        # Embed a test sentence now, so a wrong model fails here and not on every upload.
        try:
            embedder = await self.services.embedder(self.db, kb)
            vectors = await embed_all(embedder, kb.embedding_model, ["connection test"], "query")
        except ProviderError as exc:
            raise to_app_error(exc) from exc
        except IndexingError as exc:
            raise UnprocessableError(str(exc), code="embedding_unavailable") from exc
        kb.dimensions = len(vectors[0])
        self.db.add(kb)
        audit.record(
            self.db,
            actor,
            "knowledge_base.created",
            workspace_id=workspace.id,
            target_type="knowledge_base",
            target_id=kb.id,
            details={"name": kb.name, "model": kb.embedding_model},
        )
        await self.db.commit()
        await self.db.refresh(kb)
        return kb

    async def update_base(
        self, workspace: Workspace, kb_id: uuid.UUID, req: KnowledgeBaseUpdate, actor: Actor
    ) -> KnowledgeBase:
        kb = await self.get_base(workspace, kb_id)
        changed = []
        if req.name is not None and req.name != kb.name:
            if await self._name_taken(workspace, req.name, exclude=kb.id):
                raise ConflictError("A knowledge base with this name exists", code="name_taken")
            kb.name = req.name
            changed.append("name")
        if req.description is not None and req.description != kb.description:
            kb.description = req.description
            changed.append("description")
        if changed:
            audit.record(
                self.db,
                actor,
                "knowledge_base.updated",
                workspace_id=workspace.id,
                target_type="knowledge_base",
                target_id=kb.id,
                details={"changes": changed},
            )
            await self.db.commit()
            await self.db.refresh(kb)
        return kb

    async def delete_base(self, workspace: Workspace, kb_id: uuid.UUID, actor: Actor) -> None:
        """Also detaches the base from agent drafts."""
        kb = await self.get_base(workspace, kb_id)
        agents = await self.db.execute(select(Agent).where(Agent.workspace_id == workspace.id))
        for agent in agents.scalars():
            knowledge = dict(agent.draft_config.get("knowledge") or {})
            ids = knowledge.get("base_ids") or []
            if str(kb.id) in ids:
                knowledge["base_ids"] = [i for i in ids if i != str(kb.id)]
                agent.draft_config = {**agent.draft_config, "knowledge": knowledge}
        audit.record(
            self.db,
            actor,
            "knowledge_base.deleted",
            workspace_id=workspace.id,
            target_type="knowledge_base",
            target_id=kb.id,
            details={"name": kb.name},
        )
        await self.db.delete(kb)
        await self.db.commit()

    # --- Documents -----------------------------------------------------------

    async def list_documents(self, kb: KnowledgeBase) -> list[KnowledgeDocument]:
        result = await self.db.execute(
            select(KnowledgeDocument)
            .where(KnowledgeDocument.knowledge_base_id == kb.id)
            .order_by(KnowledgeDocument.created_at.desc())
        )
        return list(result.scalars())

    async def get_document(self, kb: KnowledgeBase, document_id: uuid.UUID) -> KnowledgeDocument:
        document = await self.db.scalar(
            select(KnowledgeDocument).where(
                KnowledgeDocument.id == document_id,
                KnowledgeDocument.knowledge_base_id == kb.id,
            )
        )
        if document is None:
            raise NotFoundError("Document not found")
        return document

    async def _add(
        self,
        kb: KnowledgeBase,
        *,
        title: str,
        source: str,
        source_ref: str | None,
        content_type: str | None,
        size_bytes: int,
        text: str,
        user_id: uuid.UUID | None,
        actor: Actor,
        tags: list[str] | None = None,
        refresh_hours: int | None = None,
        pending_file: bytes | None = None,
    ) -> KnowledgeDocument:
        count = await self.db.scalar(
            select(func.count()).where(KnowledgeDocument.knowledge_base_id == kb.id)
        )
        if (count or 0) >= MAX_DOCUMENTS:
            raise UnprocessableError("This knowledge base has too many documents", code="limit")
        # Files waiting for OCR are recognised by their bytes until the text exists.
        digest = hashlib.sha256(
            pending_file if pending_file is not None else text.encode()
        ).hexdigest()
        if await self.db.scalar(
            select(KnowledgeDocument.id).where(
                KnowledgeDocument.knowledge_base_id == kb.id,
                KnowledgeDocument.content_hash == digest,
            )
        ):
            raise ConflictError("This content is already in the knowledge base", code="duplicate")
        document = KnowledgeDocument(
            id=uuid.uuid4(),
            knowledge_base_id=kb.id,
            workspace_id=kb.workspace_id,
            title=title[:300],
            source=source,
            source_ref=source_ref[:2000] if source_ref else None,
            content_type=content_type[:120] if content_type else None,
            size_bytes=size_bytes,
            content_hash=digest,
            text=text,
            status="pending",
            created_by_user_id=user_id,
            tags=tags or [],
            refresh_hours=refresh_hours,
            next_refresh_at=(
                datetime.now(UTC) + timedelta(hours=refresh_hours) if refresh_hours else None
            ),
            pending_file=pending_file,
        )
        self.db.add(document)
        audit.record(
            self.db,
            actor,
            "knowledge_document.added",
            workspace_id=kb.workspace_id,
            target_type="knowledge_document",
            target_id=document.id,
            details={"knowledge_base_id": str(kb.id), "source": source, "title": document.title},
        )
        await self.db.commit()
        await self.db.refresh(document)
        if self.worker is not None:
            self.worker.wake()
        return document

    async def add_text(
        self, kb: KnowledgeBase, req: TextDocumentCreate, user_id: uuid.UUID | None, actor: Actor
    ) -> KnowledgeDocument:
        return await self._add(
            kb,
            title=req.title,
            source="text",
            source_ref=None,
            content_type="text/plain",
            size_bytes=len(req.text.encode()),
            text=req.text,
            user_id=user_id,
            actor=actor,
            tags=req.tags,
        )

    async def add_upload(
        self,
        kb: KnowledgeBase,
        data: bytes,
        filename: str,
        content_type: str | None,
        user_id: uuid.UUID | None,
        actor: Actor,
    ) -> KnowledgeDocument:
        try:
            extracted = extract_text(data, filename, content_type)
        except OcrNeededError as exc:
            ocr = self.services.ocr
            if ocr is None or not ocr.available:
                raise UnprocessableError(
                    str(exc) + ". Reading it needs OCR, which is not installed on this server "
                    "(Tesseract; the Docker image includes it).",
                    code="ocr_unavailable",
                ) from exc
            # The worker reads the text with OCR (it can take a while), then indexes it.
            return await self._add(
                kb,
                title=filename,
                source="upload",
                source_ref=filename,
                content_type=content_type,
                size_bytes=len(data),
                text="",
                user_id=user_id,
                actor=actor,
                pending_file=data,
            )
        except ExtractionError as exc:
            raise UnprocessableError(str(exc), code="unreadable_file") from exc
        return await self._add(
            kb,
            title=extracted.title or filename,
            source="upload",
            source_ref=filename,
            content_type=content_type,
            size_bytes=len(data),
            text=extracted.text,
            user_id=user_id,
            actor=actor,
        )

    async def add_url(
        self, kb: KnowledgeBase, req: UrlDocumentCreate, user_id: uuid.UUID | None, actor: Actor
    ) -> KnowledgeDocument:
        """Fetches a web page through the tool egress policy (pinned connections,
        each redirect re-checked) and indexes its text."""
        try:
            page = await fetch_page(self.tools.transport, req.url)
        except FetchError as exc:
            if exc.upstream:
                raise BadGatewayError(exc.message, code=exc.code) from exc
            raise UnprocessableError(exc.message, code=exc.code) from exc
        document = await self._add(
            kb,
            title=req.title or page.extracted.title or req.url,
            source="url",
            source_ref=req.url,
            content_type=page.content_type,
            size_bytes=page.size_bytes,
            text=page.extracted.text,
            user_id=user_id,
            actor=actor,
            tags=req.tags,
            refresh_hours=req.refresh_hours,
        )
        return document

    async def update_document(
        self, kb: KnowledgeBase, document_id: uuid.UUID, req: DocumentUpdate, actor: Actor
    ) -> KnowledgeDocument:
        document = await self.get_document(kb, document_id)
        changes = req.model_dump(exclude_none=True)
        if req.title is not None:
            document.title = req.title
        if req.tags is not None:
            document.tags = req.tags
        if req.refresh_hours is not None:
            if document.source != "url":
                raise UnprocessableError(
                    "Only web pages can be imported again", code="not_a_web_page"
                )
            document.refresh_hours = req.refresh_hours or None
            document.next_refresh_at = (
                datetime.now(UTC) + timedelta(hours=req.refresh_hours)
                if req.refresh_hours
                else None
            )
        audit.record(
            self.db,
            actor,
            "knowledge_document.updated",
            workspace_id=kb.workspace_id,
            target_type="knowledge_document",
            target_id=document.id,
            details={"changes": sorted(changes)},
        )
        await self.db.commit()
        await self.db.refresh(document)
        return document

    async def delete_document(
        self, kb: KnowledgeBase, document_id: uuid.UUID, actor: Actor
    ) -> None:
        document = await self.get_document(kb, document_id)
        audit.record(
            self.db,
            actor,
            "knowledge_document.deleted",
            workspace_id=kb.workspace_id,
            target_type="knowledge_document",
            target_id=document.id,
            details={"knowledge_base_id": str(kb.id), "title": document.title},
        )
        await self.db.delete(document)
        await self.db.commit()

    async def reindex(self, kb: KnowledgeBase, document_id: uuid.UUID | None, actor: Actor) -> int:
        """Queues documents again (one, or the whole base). Returns how many."""
        query = update(KnowledgeDocument).where(KnowledgeDocument.knowledge_base_id == kb.id)
        if document_id is not None:
            await self.get_document(kb, document_id)
            query = query.where(KnowledgeDocument.id == document_id)
        result = await self.db.execute(
            query.values(status="pending", attempts=0, error=None).returning(KnowledgeDocument.id)
        )
        count = len(result.all())
        audit.record(
            self.db,
            actor,
            "knowledge_base.reindexed",
            workspace_id=kb.workspace_id,
            target_type="knowledge_base",
            target_id=kb.id,
            details={"documents": count},
        )
        await self.db.commit()
        if self.worker is not None:
            self.worker.wake()
        return count

    async def search(
        self, kb: KnowledgeBase, query: str, top_k: int, tags: list[str] | None = None
    ) -> SearchResult:
        try:
            return await search(self.services, self.db, [kb], query, top_k, tags=tags)
        except ProviderError as exc:
            raise to_app_error(exc) from exc
        except IndexingError as exc:
            raise UnprocessableError(str(exc), code="embedding_unavailable") from exc

    async def chunk_count(self, kb: KnowledgeBase) -> int:
        return int(
            await self.db.scalar(
                select(func.count()).where(KnowledgeChunk.knowledge_base_id == kb.id)
            )
            or 0
        )
