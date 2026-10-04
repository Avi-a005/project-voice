"""Background worker that indexes pending documents.

Documents are queued with status pending. Each API process runs a worker that
claims one document at a time with FOR UPDATE SKIP LOCKED, so several processes
share the work safely; a document stuck in processing (a crashed worker) is
picked up again after STALE_MINUTES. Provider errors are retried up to
MAX_ATTEMPTS times.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import uuid

from opentelemetry.instrumentation.utils import suppress_instrumentation
from sqlalchemy import text

from app.core.logging import get_logger
from app.knowledge.fetch import FetchError, fetch_page
from app.knowledge.indexing import MAX_ATTEMPTS, STALE_MINUTES, IndexingError, KnowledgeServices
from app.models import KnowledgeBase, KnowledgeDocument
from app.providers.errors import ProviderError
from app.webhooks.events import emit

log = get_logger(__name__)

CLAIM = text(
    "UPDATE knowledge_documents SET status = 'processing', attempts = attempts + 1, "
    "updated_at = now() WHERE id = ("
    " SELECT id FROM knowledge_documents"
    " WHERE status = 'pending'"
    " OR (status = 'processing' AND updated_at < now() - make_interval(mins => :stale))"
    " ORDER BY created_at LIMIT 1 FOR UPDATE SKIP LOCKED"
    ") RETURNING id, attempts"
)


REFRESH_CLAIM = text(
    "UPDATE knowledge_documents"
    " SET next_refresh_at = now() + make_interval(hours => refresh_hours),"
    " last_checked_at = now() WHERE id = ("
    " SELECT id FROM knowledge_documents"
    " WHERE source = 'url' AND refresh_hours IS NOT NULL AND next_refresh_at <= now()"
    " AND status IN ('ready', 'failed')"
    " ORDER BY next_refresh_at LIMIT 1 FOR UPDATE SKIP LOCKED"
    ") RETURNING id, source_ref, content_hash"
)


class KnowledgeWorker:
    def __init__(self, services: KnowledgeServices, poll_secs: float = 5.0) -> None:
        self.services = services
        self.poll_secs = poll_secs
        self._wake = asyncio.Event()

    def wake(self) -> None:
        self._wake.set()

    async def process_next(self) -> bool:
        """Indexes one claimed document. Returns False when nothing was pending."""
        async with self.services.sessionmaker() as db:
            row = (await db.execute(CLAIM, {"stale": STALE_MINUTES})).first()
            await db.commit()
        if row is None:
            return False
        document_id, attempts = uuid.UUID(str(row[0])), int(row[1])
        try:
            await self.services.index(document_id)
            log.info("knowledge_document_indexed", document_id=str(document_id))
        except ProviderError as exc:
            retry = attempts < MAX_ATTEMPTS
            await self._fail(document_id, exc.message, retry=retry)
            log.warning("knowledge_index_provider_error", error=exc.kind.value, retry=retry)
        except IndexingError as exc:
            await self._fail(document_id, str(exc), retry=False)
        except Exception:
            log.exception("knowledge_index_failed", document_id=str(document_id))
            await self._fail(
                document_id, "Indexing failed unexpectedly", retry=attempts < MAX_ATTEMPTS
            )
        return True

    async def _fail(self, document_id: uuid.UUID, message: str, *, retry: bool) -> None:
        async with self.services.sessionmaker() as db:
            document = await db.get(KnowledgeDocument, document_id)
            if document is not None:
                document.status = "pending" if retry else "failed"
                document.error = message[:500]
                if not retry:
                    kb = await db.get(KnowledgeBase, document.knowledge_base_id)
                    if kb is not None:
                        await emit(
                            db,
                            kb.workspace_id,
                            "knowledge.document.failed",
                            {
                                "knowledge_base_id": str(kb.id),
                                "document_id": str(document.id),
                                "title": document.title,
                                "error": document.error,
                            },
                        )
                await db.commit()

    async def refresh_next(self) -> bool:
        """Imports one web page that is due again. A changed page replaces the text
        and is re-indexed; an unchanged page only records the check."""
        async with self.services.sessionmaker() as db:
            row = (await db.execute(REFRESH_CLAIM)).first()
            await db.commit()
        if row is None:
            return False
        document_id, url, old_hash = uuid.UUID(str(row[0])), str(row[1]), str(row[2])
        transport = self.services.page_transport
        if transport is None:
            return True
        try:
            page = await fetch_page(transport, url)
        except FetchError as exc:
            async with self.services.sessionmaker() as db:
                document = await db.get(KnowledgeDocument, document_id)
                if document is not None:
                    document.error = ("Re-import failed: " + exc.message)[:500]
                    await db.commit()
            log.info("knowledge_refresh_failed", document_id=str(document_id), code=exc.code)
            return True
        digest = hashlib.sha256(page.extracted.text.encode()).hexdigest()
        async with self.services.sessionmaker() as db:
            document = await db.get(KnowledgeDocument, document_id)
            if document is None:
                return True
            document.error = None
            if digest != old_hash:
                document.text = page.extracted.text
                document.content_hash = digest
                document.size_bytes = page.size_bytes
                document.status = "pending"
                document.attempts = 0
            await db.commit()
        if digest != old_hash:
            log.info("knowledge_page_changed", document_id=str(document_id))
            self.wake()
        return True

    async def drain(self) -> int:
        """Processes everything pending (tests, manual runs). Returns the count."""
        count = 0
        while await self.process_next():
            count += 1
        return count

    async def run_forever(self) -> None:
        while True:
            try:
                # Background polling would add a trace every few seconds.
                with suppress_instrumentation():
                    busy = await self.process_next() or await self.refresh_next()
            except Exception:
                log.exception("knowledge_worker_error")
                busy = False
            if not busy:
                self._wake.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), self.poll_secs)
