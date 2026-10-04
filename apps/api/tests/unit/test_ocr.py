"""Real OCR with Tesseract (skipped where Tesseract is not installed; the Docker image has it)."""

import io
import shutil

import pytest
from PIL import Image, ImageDraw, ImageFont

from app.knowledge.ocr import Ocr, OcrError

needs_tesseract = pytest.mark.skipif(
    shutil.which("tesseract") is None, reason="Tesseract is not installed"
)


def _picture(text: str) -> Image.Image:
    image = Image.new("RGB", (900, 160), "white")
    ImageDraw.Draw(image).text((30, 50), text, fill="black", font=ImageFont.load_default(size=48))
    return image


@needs_tesseract
async def test_image_and_scanned_pdf() -> None:
    ocr = Ocr(None, "eng", 5)
    buffer = io.BytesIO()
    _picture("Warranty lasts 24 months").save(buffer, "PNG")
    assert "Warranty" in await ocr.image(buffer.getvalue())

    pdf = io.BytesIO()
    _picture("Opening hours 9 to 5").save(pdf, "PDF")
    assert "Opening" in await ocr.pdf(pdf.getvalue())


async def test_missing_engine_and_page_limit() -> None:
    missing = Ocr("definitely-not-tesseract", "eng", 5)
    assert missing.available is False
    with pytest.raises(OcrError, match="not available"):
        await missing._tesseract(b"")
    pdf = io.BytesIO()
    pages = [_picture(str(i)) for i in range(3)]
    pages[0].save(pdf, "PDF", save_all=True, append_images=pages[1:])
    limited = Ocr(None, "eng", 2)
    with pytest.raises(OcrError, match="at most 2"):
        await limited.pdf(pdf.getvalue())
