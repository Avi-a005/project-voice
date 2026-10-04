"""Turns uploaded files and web pages into plain text with Markdown-style headings."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import PurePosixPath

MAX_TEXT_CHARS = 2_000_000
TEXT_TYPES = {".txt", ".md", ".markdown", ".csv", ".json", ".log"}
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
SUPPORTED = {".pdf", ".docx", ".html", ".htm", *TEXT_TYPES, *IMAGE_TYPES}


class ExtractionError(ValueError):
    """The file could not be turned into text; the message is safe to show."""


class OcrNeededError(ExtractionError):
    """A scanned PDF (no text layer) or an image: text needs OCR."""

    def __init__(self, message: str, kind: str) -> None:
        super().__init__(message)
        self.kind = kind  # pdf | image


@dataclass(frozen=True, slots=True)
class Extracted:
    text: str
    title: str | None = None


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _pdf(data: bytes) -> Extracted:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ExtractionError("The PDF is password protected")
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
    except PdfReadError as exc:
        raise ExtractionError("The PDF could not be read") from exc
    text = "\n\n".join(p for p in pages if p)
    if not text.strip():
        raise OcrNeededError("The PDF has no text layer (a scan)", "pdf")
    title = reader.metadata.title if reader.metadata and reader.metadata.title else None
    return Extracted(text, title)


def _docx(data: bytes) -> Extracted:
    import docx
    from docx.opc.exceptions import PackageNotFoundError

    try:
        document = docx.Document(io.BytesIO(data))
    except (PackageNotFoundError, KeyError, ValueError) as exc:
        raise ExtractionError("The Word document could not be read") from exc
    lines: list[str] = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        style = (paragraph.style.name or "") if paragraph.style is not None else ""
        level = re.match(r"Heading (\d)", style)
        lines.append(("#" * int(level.group(1)) + " " + text) if level else text)
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                lines.append(" | ".join(cells))
    title = document.core_properties.title or None
    return Extracted("\n\n".join(lines), title)


class _HtmlText(HTMLParser):
    SKIP = frozenset(
        {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "template"}
    )
    BLOCK = frozenset(
        {"p", "div", "li", "tr", "br", "section", "article", "table", "ul", "ol", "dd", "dt"}
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0
        self.title: str | None = None
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in ("h1", "h2", "h3", "h4"):
            self.parts.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in ("h1", "h2", "h3", "h4", "p", "li", "tr"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title = (self.title or "") + data.strip()
        elif not self.skip:
            self.parts.append(data)


def html_to_text(html: str) -> Extracted:
    parser = _HtmlText()
    parser.feed(html)
    text = re.sub(r"[ \t]+", " ", "".join(parser.parts))
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return Extracted(text.strip(), parser.title or None)


def extract_text(data: bytes, filename: str, content_type: str | None = None) -> Extracted:
    suffix = PurePosixPath(filename.lower()).suffix
    kind = (content_type or "").split(";")[0].strip().lower()
    if suffix == ".pdf" or kind == "application/pdf":
        result = _pdf(data)
    elif suffix == ".docx":
        result = _docx(data)
    elif suffix in (".html", ".htm") or kind == "text/html":
        result = html_to_text(_decode(data))
    elif suffix in TEXT_TYPES or kind.startswith("text/") or kind == "application/json":
        result = Extracted(_decode(data))
    elif suffix in IMAGE_TYPES or kind.startswith("image/"):
        raise OcrNeededError("Images need OCR", "image")
    else:
        raise ExtractionError(
            "Unsupported file type. Use PDF, Word (.docx), HTML, Markdown, text, CSV, JSON "
            "or an image."
        )
    text = result.text.replace("\x00", "").strip()
    if not text:
        raise ExtractionError("No text found in the file")
    if len(text) > MAX_TEXT_CHARS:
        raise ExtractionError("The document is too long (more than 2 million characters)")
    return Extracted(text, result.title)
