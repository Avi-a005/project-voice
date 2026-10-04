"""Hybrid retrieval: vector similarity plus full-text keywords, fused by rank.

Vector search finds passages with the same meaning; keyword search catches exact
names, codes and numbers that embeddings blur. The two rankings are merged with
reciprocal rank fusion (RRF). Bases with a common embedding size use their HNSW
index; other sizes are searched exactly.
"""

from __future__ import annotations

import time
import uuid
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.knowledge.indexing import KnowledgeServices, embed_all
from app.models import KnowledgeBase, KnowledgeChunk, KnowledgeDocument
from app.models.knowledge import HNSW_DIMENSIONS

RRF_K = 60
CANDIDATES = 4  # candidates per search kind = top_k * CANDIDATES
MIN_SIMILARITY = 0.25  # vector-only hits below this are dropped
MAX_TERMS = 12
TS_CONFIG = chr(39) + "simple" + chr(39)
# Words are split on whitespace only; Postgres then tokenizes each one exactly as it
# tokenized the documents (so codes such as ZX-4471 still match).
COMMON = frozenset(
    [
        "the",
        "and",
        "are",
        "you",
        "your",
        "for",
        "with",
        "this",
        "that",
        "what",
        "when",
        "where",
        "how",
        "who",
        "can",
        "our",
        "from",
        "have",
        "has",
        "was",
        "were",
        "will",
        "would",
        "about",
        "into",
        "does",
        "did",
        "not",
        "but",
    ]
)


def query_terms(query: str) -> list[str]:
    terms: list[str] = []
    for raw in query.lower().split():
        word = raw.strip(".,;:!?()[]{}\"'")
        if not word or word in COMMON:
            continue
        if len(word) < 3 and not any(ch.isdigit() for ch in word):
            continue
        if word not in terms:
            terms.append(word)
    return terms[:MAX_TERMS]


@dataclass(frozen=True, slots=True)
class Hit:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    knowledge_base_id: uuid.UUID
    title: str
    heading: str | None
    content: str
    score: float
    similarity: float | None


@dataclass(frozen=True, slots=True)
class SearchResult:
    hits: list[Hit]
    embed_ms: int
    search_ms: int


# Only chunks of documents with at least one of the tags (when tags are given).
TAG_FILTER = (
    "AND (CAST(:tags AS text[]) IS NULL OR document_id IN ("
    "SELECT id FROM knowledge_documents WHERE jsonb_exists_any(tags, CAST(:tags AS text[])))) "
)


def _vector_sql(dimensions: int) -> str:
    if dimensions in HNSW_DIMENSIONS:
        column = "(embedding::vector(" + str(dimensions) + "))"
        query = "CAST(:q AS vector(" + str(dimensions) + "))"
    else:
        column, query = "embedding", "CAST(:q AS vector)"
    return (
        "SELECT id, 1 - (" + column + " <=> " + query + ") AS similarity "
        "FROM knowledge_chunks WHERE knowledge_base_id = ANY(:ids) AND dimensions = :dims "
        + TAG_FILTER
        + "ORDER BY "
        + column
        + " <=> "
        + query
        + " LIMIT :n"
    )


def _keyword_sql(terms: int) -> str:
    tsquery = " || ".join(
        "plainto_tsquery(" + TS_CONFIG + ", :t" + str(i) + ")" for i in range(terms)
    )
    document = "to_tsvector(" + TS_CONFIG + ", content)"
    return (
        "SELECT id, ts_rank(" + document + ", (" + tsquery + ")) AS rank "
        "FROM knowledge_chunks WHERE knowledge_base_id = ANY(:ids) "
        + TAG_FILTER
        + "AND "
        + document
        + " @@ ("
        + tsquery
        + ") ORDER BY rank DESC LIMIT :n"
    )


async def search(
    services: KnowledgeServices,
    db: AsyncSession,
    bases: list[KnowledgeBase],
    query: str,
    top_k: int = 4,
    tags: list[str] | None = None,
) -> SearchResult:
    query = query.strip()[:1000]
    if not query or not bases:
        return SearchResult([], 0, 0)
    n = max(1, top_k) * CANDIDATES
    ranked: dict[uuid.UUID, float] = defaultdict(float)
    similarity: dict[uuid.UUID, float] = {}
    keyword_hits: set[uuid.UUID] = set()
    embed_ms = 0
    started = time.perf_counter()

    groups: dict[tuple[object, str, int], list[KnowledgeBase]] = defaultdict(list)
    for kb in bases:
        if kb.dimensions is not None:
            groups[(kb.credential_id, kb.embedding_model, kb.dimensions)].append(kb)
    for (_cred, model, dimensions), group in groups.items():
        embed_started = time.perf_counter()
        embedder = await services.embedder(db, group[0], source="search")
        vector = (await embed_all(embedder, model, [query], "query"))[0]
        embed_ms += round((time.perf_counter() - embed_started) * 1000)
        if len(vector) != dimensions:
            continue
        literal = "[" + ",".join(repr(float(x)) for x in vector) + "]"
        rows = await db.execute(
            text(_vector_sql(dimensions)),
            {
                "q": literal,
                "ids": [kb.id for kb in group],
                "dims": dimensions,
                "n": n,
                "tags": tags or None,
            },
        )
        for rank, (chunk_id, sim) in enumerate(rows.all()):
            ranked[chunk_id] += 1 / (RRF_K + rank + 1)
            similarity[chunk_id] = float(sim)

    terms = query_terms(query)
    if terms:
        params: dict[str, object] = {"ids": [kb.id for kb in bases], "n": n, "tags": tags or None}
        params.update({"t" + str(i): term for i, term in enumerate(terms)})
        rows = await db.execute(text(_keyword_sql(len(terms))), params)
        for rank, (chunk_id, _score) in enumerate(rows.all()):
            ranked[chunk_id] += 1 / (RRF_K + rank + 1)
            keyword_hits.add(chunk_id)

    chosen = [
        chunk_id
        for chunk_id, _ in sorted(ranked.items(), key=lambda item: item[1], reverse=True)
        if chunk_id in keyword_hits or similarity.get(chunk_id, 0.0) >= MIN_SIMILARITY
    ][:top_k]
    hits: list[Hit] = []
    if chosen:
        rows = await db.execute(
            select(KnowledgeChunk, KnowledgeDocument.title)
            .join(KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id)
            .where(KnowledgeChunk.id.in_(chosen))
        )
        by_id = {chunk.id: (chunk, title) for chunk, title in rows.all()}
        for chunk_id in chosen:
            if chunk_id in by_id:
                chunk, title = by_id[chunk_id]
                hits.append(
                    Hit(
                        chunk_id=chunk.id,
                        document_id=chunk.document_id,
                        knowledge_base_id=chunk.knowledge_base_id,
                        title=title,
                        heading=chunk.heading,
                        content=chunk.content,
                        score=round(ranked[chunk_id], 5),
                        similarity=round(similarity[chunk_id], 4)
                        if chunk_id in similarity
                        else None,
                    )
                )
    total_ms = round((time.perf_counter() - started) * 1000)
    return SearchResult(hits, embed_ms, max(0, total_ms - embed_ms))


def format_hits(hits: list[Hit], max_chars: int = 3500) -> str:
    """Numbered passages for the model, within a size budget."""
    parts: list[str] = []
    used = 0
    for i, hit in enumerate(hits, 1):
        source = hit.title + (" > " + hit.heading if hit.heading else "")
        block = "[" + str(i) + "] " + source + "\n" + hit.content
        if used + len(block) > max_chars:
            block = block[: max(0, max_chars - used)]
        if not block:
            break
        parts.append(block)
        used += len(block)
    return "\n\n".join(parts)
