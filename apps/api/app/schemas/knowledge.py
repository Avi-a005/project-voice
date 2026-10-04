from __future__ import annotations

import re
import uuid
from datetime import datetime

from pydantic import Field, field_validator, model_validator

from app.schemas.common import ApiModel, RequestModel

TAG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
MAX_TAGS = 20


def clean_tags(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    tags = sorted({t.strip().lower() for t in value if t.strip()})
    bad = [t for t in tags if not TAG.match(t)]
    if bad:
        raise ValueError("Tags use letters, digits, - and _ (up to 32): " + ", ".join(bad))
    if len(tags) > MAX_TAGS:
        raise ValueError(f"At most {MAX_TAGS} tags")
    return tags


class KnowledgeBaseCreate(RequestModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=500)
    # A provider credential that supports embeddings, and the model to use.
    credential_id: uuid.UUID
    embedding_model: str = Field(min_length=1, max_length=200)
    chunk_size: int = Field(default=1200, ge=300, le=4000)
    chunk_overlap: int = Field(default=150, ge=0, le=1000)

    @model_validator(mode="after")
    def _overlap_smaller(self) -> KnowledgeBaseCreate:
        if self.chunk_overlap >= self.chunk_size // 2:
            raise ValueError("chunk_overlap must be less than half of chunk_size")
        return self


class KnowledgeBaseUpdate(RequestModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=500)


class KnowledgeBaseOut(ApiModel):
    id: uuid.UUID
    name: str
    description: str
    credential_id: uuid.UUID | None
    embedding_model: str
    dimensions: int | None
    chunk_size: int
    chunk_overlap: int
    documents: int = 0
    ready: int = 0
    pending: int = 0
    failed: int = 0
    chunks: int = 0
    created_at: datetime
    updated_at: datetime


class DocumentOut(ApiModel):
    id: uuid.UUID
    knowledge_base_id: uuid.UUID
    title: str
    source: str
    source_ref: str | None
    content_type: str | None
    size_bytes: int
    status: str
    error: str | None
    chunk_count: int
    created_at: datetime
    updated_at: datetime
    indexed_at: datetime | None
    tags: list[str] = Field(default_factory=list)
    refresh_hours: int | None = None
    next_refresh_at: datetime | None = None
    last_checked_at: datetime | None = None


class DocumentDetail(DocumentOut):
    # The first part of the extracted text (to check what was indexed).
    text_preview: str
    text_length: int


class TextDocumentCreate(RequestModel):
    title: str = Field(min_length=1, max_length=300)
    text: str = Field(min_length=1, max_length=2_000_000)
    tags: list[str] = Field(default_factory=list)

    _tags = field_validator("tags")(clean_tags)


class UrlDocumentCreate(RequestModel):
    url: str = Field(min_length=8, max_length=2000)
    title: str | None = Field(default=None, max_length=300)
    tags: list[str] = Field(default_factory=list)
    refresh_hours: int | None = Field(
        default=None, ge=1, le=24 * 30, description="Import the page again every N hours"
    )

    _tags = field_validator("tags")(clean_tags)


class DocumentUpdate(RequestModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    tags: list[str] | None = None
    # Web pages only; 0 stops scheduled re-imports.
    refresh_hours: int | None = Field(default=None, ge=0, le=24 * 30)

    _tags = field_validator("tags")(clean_tags)


class SearchRequest(RequestModel):
    query: str = Field(min_length=1, max_length=1000)
    top_k: int = Field(default=4, ge=1, le=20)
    tags: list[str] = Field(default_factory=list, description="Only documents with these tags")

    _tags = field_validator("tags")(clean_tags)


class SearchHitOut(ApiModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    heading: str | None
    content: str
    score: float
    similarity: float | None


class SearchOut(ApiModel):
    hits: list[SearchHitOut]
    embed_ms: int
    search_ms: int
