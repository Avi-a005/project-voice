"""Splits text into overlapping chunks that keep paragraphs and headings together.

Sizes are in characters (roughly 4 per token). Each chunk remembers the nearest
Markdown heading above it, which is embedded with the chunk and shown as the
source section.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
SENTENCE_END = re.compile(r"(?<=[.!?।])\s+")


@dataclass(frozen=True, slots=True)
class Chunk:
    ordinal: int
    content: str
    heading: str | None

    @property
    def for_embedding(self) -> str:
        return (self.heading + "\n\n" + self.content) if self.heading else self.content


def _pieces(block: str, size: int) -> list[str]:
    """A block longer than `size`: split by sentences, then hard-wrap on spaces."""
    if len(block) <= size:
        return [block]
    out: list[str] = []
    current = ""
    for sentence in SENTENCE_END.split(block):
        while len(sentence) > size:
            cut = sentence.rfind(" ", 0, size)
            cut = cut if cut > size // 2 else size
            out.append((current + " " + sentence[:cut]).strip() if current else sentence[:cut])
            current = ""
            sentence = sentence[cut:].strip()
        if current and len(current) + 1 + len(sentence) > size:
            out.append(current)
            current = sentence
        else:
            current = (current + " " + sentence).strip()
    if current:
        out.append(current)
    return out


def _tail(text: str, overlap: int) -> str:
    if overlap <= 0 or len(text) <= overlap:
        return ""
    start = text.find(" ", len(text) - overlap)
    return text[start + 1 :] if start != -1 else ""


def chunk_text(text: str, size: int = 1200, overlap: int = 150) -> list[Chunk]:
    size = max(200, size)
    overlap = max(0, min(overlap, size // 2))
    chunks: list[Chunk] = []
    heading: str | None = None
    current = ""
    current_heading: str | None = None

    def flush() -> None:
        nonlocal current
        content = current.strip()
        if content:
            chunks.append(Chunk(len(chunks), content, current_heading))
        current = ""

    for raw in re.split(r"\n\s*\n", text):
        block = raw.strip()
        if not block:
            continue
        match = HEADING.match(block.splitlines()[0])
        if match:
            flush()
            heading = match.group(2)[:300]
            rest = "\n".join(block.splitlines()[1:]).strip()
            current_heading = heading
            if not rest:
                continue
            block = rest
        for piece in _pieces(block, size):
            if current and len(current) + 2 + len(piece) > size:
                previous = current
                flush()
                current = _tail(previous, min(overlap, size - len(piece) - 2))
            current_heading = heading
            current = (current + "\n\n" + piece).strip() if current else piece
    flush()
    return chunks
