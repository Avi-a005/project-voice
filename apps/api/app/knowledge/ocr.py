"""Text from scanned PDFs and images, with the Tesseract OCR engine (free, local).

Tesseract is a separate program: the Docker image installs it, and on other
machines it is used when found on PATH (or at OCR_TESSERACT_CMD). PDF pages are
rendered with PDFium, then each page image is passed to Tesseract.
"""

from __future__ import annotations

import asyncio
import io
import shutil

from app.core.logging import get_logger

log = get_logger(__name__)
RENDER_SCALE = 200 / 72  # 200 DPI: a good speed/accuracy balance for Tesseract
PAGE_TIMEOUT_SECONDS = 60
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}


class OcrError(Exception):
    """OCR could not produce text; the message is safe to show."""


class Ocr:
    def __init__(self, command: str | None, languages: str, max_pages: int) -> None:
        self.command = shutil.which(command or "tesseract")
        self.languages = languages
        self.max_pages = max_pages

    @property
    def available(self) -> bool:
        return self.command is not None

    async def _tesseract(self, png: bytes) -> str:
        if self.command is None:
            raise OcrError("OCR is not available: install Tesseract (tesseract-ocr)")
        process = await asyncio.create_subprocess_exec(
            self.command,
            "stdin",
            "stdout",
            "-l",
            self.languages,
            "--psm",
            "3",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(process.communicate(png), PAGE_TIMEOUT_SECONDS)
        except TimeoutError as exc:
            process.kill()
            raise OcrError("OCR took too long for one page") from exc
        if process.returncode != 0:
            log.warning("ocr_failed", error=err.decode(errors="replace")[:300])
            raise OcrError("OCR failed: " + err.decode(errors="replace").strip()[:200])
        return out.decode("utf-8", errors="replace").strip()

    async def image(self, data: bytes) -> str:
        from PIL import Image, UnidentifiedImageError

        try:
            with Image.open(io.BytesIO(data)) as image:
                buffer = io.BytesIO()
                image.convert("RGB").save(buffer, "PNG")
        except (UnidentifiedImageError, OSError) as exc:
            raise OcrError("The image could not be read") from exc
        return await self._tesseract(buffer.getvalue())

    async def pdf(self, data: bytes) -> str:
        import pypdfium2 as pdfium

        try:
            document = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as exc:
            raise OcrError("The PDF could not be read") from exc
        try:
            count = len(document)
            if count > self.max_pages:
                raise OcrError(
                    f"The scanned PDF has {count} pages; OCR reads at most {self.max_pages}"
                )
            pages: list[str] = []
            for index in range(count):
                bitmap = document[index].render(scale=RENDER_SCALE, grayscale=True)
                buffer = io.BytesIO()
                bitmap.to_pil().save(buffer, "PNG")
                text = await self._tesseract(buffer.getvalue())
                if text:
                    pages.append(text)
        finally:
            document.close()
        return "\n\n".join(pages)
