"""Knowledge lookups during a conversation (text and voice).

`always` mode searches with the caller's last message before each reply and adds
the passages to the system prompt; `tool` mode offers a search_knowledge function
the model calls when it needs facts. Every lookup is traced like a tool call.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.config import KnowledgeSettings
from app.core.logging import get_logger
from app.knowledge.indexing import IndexingError, KnowledgeServices
from app.knowledge.search import Hit, format_hits, search
from app.models import KnowledgeBase, ToolExecution
from app.providers.errors import ProviderError
from app.providers.interfaces import ToolSpec

log = get_logger(__name__)
FUNCTION = "search_knowledge"
# Passages are attached to the latest caller message rather than the system prompt:
# everything before it then stays identical from turn to turn, so the model server
# can reuse its prompt cache (measured: first word about 1.9 s with passages in the
# system prompt on a local 4B model, because the whole history was re-read).
REFERENCE_MARKER = "\n\n[Reference information for your answer]\n"
REFERENCE_NOTE = (
    "Passages from the knowledge base. Use them only when relevant, say the facts in "
    "your own words, never invent details they do not contain, and if they do not "
    "answer the question say you do not know.\n\n"
)


def with_reference(text: str, block: str) -> str:
    """The caller message with the passages attached (previous ones removed)."""
    return strip_reference(text) + block


def strip_reference(text: str) -> str:
    index = text.find(REFERENCE_MARKER)
    return text if index == -1 else text[:index]


@dataclass(frozen=True, slots=True)
class Lookup:
    hits: list[Hit]
    text: str  # formatted passages (empty when nothing was found)
    duration_ms: int
    error: str | None = None

    @property
    def sources(self) -> list[dict[str, object]]:
        return [
            {
                "title": h.title,
                "heading": h.heading,
                "chunk_id": str(h.chunk_id),
                "similarity": h.similarity,
            }
            for h in self.hits
        ]


class KnowledgeRuntime:
    def __init__(
        self,
        services: KnowledgeServices,
        workspace_id: uuid.UUID,
        bases: list[KnowledgeBase],
        settings: KnowledgeSettings,
        *,
        source: str,
        conversation_id: uuid.UUID | None = None,
    ) -> None:
        self.services = services
        self.workspace_id = workspace_id
        self.bases = bases
        self.settings = settings
        self.source = source
        self.conversation_id = conversation_id

    @classmethod
    async def load(
        cls,
        services: KnowledgeServices,
        db: AsyncSession,
        workspace_id: uuid.UUID,
        settings: KnowledgeSettings,
        *,
        source: str,
        conversation_id: uuid.UUID | None = None,
    ) -> KnowledgeRuntime | None:
        if not settings.base_ids:
            return None
        result = await db.execute(
            select(KnowledgeBase).where(
                KnowledgeBase.workspace_id == workspace_id,
                KnowledgeBase.id.in_(settings.base_ids),
            )
        )
        bases = list(result.scalars())
        if not bases:
            return None
        return cls(
            services,
            workspace_id,
            bases,
            settings,
            source=source,
            conversation_id=conversation_id,
        )

    @property
    def always(self) -> bool:
        return self.settings.mode == "always"

    @property
    def spec(self) -> ToolSpec:
        names = ", ".join(
            kb.name + (" (" + kb.description + ")" if kb.description else "") for kb in self.bases
        )
        return ToolSpec(
            FUNCTION,
            "Search the knowledge base for facts before answering questions about: " + names,
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "What to look up, in a few words"}
                },
                "required": ["query"],
            },
        )

    async def passages(self, query: str, top_k: int) -> str:
        """Lookup for workflow Knowledge nodes: the formatted passages."""
        return (await self.lookup(query, top_k=top_k)).text

    async def lookup(self, query: str, *, trace: bool = True, top_k: int | None = None) -> Lookup:
        started = time.perf_counter()
        error: str | None = None
        hits: list[Hit] = []
        try:
            async with self.services.sessionmaker() as db:
                result = await search(
                    self.services,
                    db,
                    self.bases,
                    query,
                    top_k or self.settings.top_k,
                    tags=self.settings.tags or None,
                )
            hits = result.hits
        except ProviderError as exc:
            error = "provider_" + exc.kind.value
        except IndexingError as exc:
            error = str(exc)
        duration_ms = round((time.perf_counter() - started) * 1000)
        lookup = Lookup(hits, format_hits(hits), duration_ms, error)
        if trace:
            await self._trace(query, lookup)
        return lookup

    def reference_block(self, lookup: Lookup) -> str:
        return (REFERENCE_MARKER + REFERENCE_NOTE + lookup.text) if lookup.text else ""

    def tool_text(self, lookup: Lookup) -> str:
        if lookup.error:
            return "The knowledge base could not be searched right now."
        return lookup.text or "Nothing relevant was found in the knowledge base."

    async def _trace(self, query: str, lookup: Lookup) -> None:
        execution = ToolExecution(
            id=uuid.uuid4(),
            workspace_id=self.workspace_id,
            tool_id=None,
            conversation_id=self.conversation_id,
            function_name=FUNCTION,
            source=self.source,
            arguments={"query": query[:1000]},
            status="ok" if lookup.error is None else "unavailable",
            http_status=None,
            duration_ms=lookup.duration_ms,
            result=lookup.text[:4000] or "(no passages)",
            error=lookup.error,
        )
        try:
            async with self.services.sessionmaker() as db:
                db.add(execution)
                await db.commit()
        except Exception:
            log.warning("knowledge_trace_not_saved")


def last_user_text(turns: Iterable[tuple[str, str]]) -> str:
    """The latest run of caller text (consecutive user turns joined)."""
    collected: list[str] = []
    for role, text in reversed(list(turns)):
        if role != "user":
            if collected:
                break
            continue
        collected.insert(0, text)
    return " ".join(collected).strip()
