"""Knowledge: document tags (filtered search), scheduled re-imports, and OCR uploads."""

from __future__ import annotations

import io
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import text, update

from app.models import KnowledgeDocument
from tests.integration.conftest import RegisterFn
from tests.integration.test_knowledge import (  # noqa: F401 (upstreams is an autouse fixture)
    create_base,
    upstreams,
)

PAGES = {"v": "<html><title>Menu</title><body><p>Soup of the day: tomato.</p></body></html>"}


def changing_site(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, text=PAGES["v"], headers={"content-type": "text/html"})


class FakeOcr:
    available = True

    def __init__(self) -> None:
        self.calls: list[str] = []

    async def pdf(self, data: bytes) -> str:
        self.calls.append("pdf")
        return "Scanned invoice\n\nThe warranty lasts 24 months from purchase."

    async def image(self, data: bytes) -> str:
        self.calls.append("image")
        return "Whiteboard: team lunch on Friday."


@pytest.fixture
async def site(app: FastAPI) -> AsyncIterator[None]:
    original = app.state.knowledge.page_transport
    transport = app.state.tools.transport
    previous_inner = transport.inner
    transport.inner = httpx.MockTransport(changing_site)
    app.state.knowledge.page_transport = transport
    yield
    transport.inner = previous_inner
    app.state.knowledge.page_transport = original


@pytest.fixture
async def ocr(app: FastAPI) -> AsyncIterator[FakeOcr]:
    original = app.state.knowledge.ocr
    fake = FakeOcr()
    app.state.knowledge.ocr = fake
    yield fake
    app.state.knowledge.ocr = original


async def _search(client: AsyncClient, kb: str, query: str, **extra: Any) -> list[str]:
    response = await client.post(f"/v1/knowledge-bases/{kb}/search", json={"query": query, **extra})
    assert response.status_code == 200, response.text
    return [h["title"] for h in response.json()["hits"]]


async def test_tags_filter_searches(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    kb = (await create_base(client))["id"]
    base = f"/v1/knowledge-bases/{kb}/documents"
    bad = await client.post(
        base + "/text", json={"title": "x", "text": "y", "tags": ["no spaces allowed"]}
    )
    assert bad.status_code == 422
    sales = await client.post(
        base + "/text",
        json={"title": "Sales", "text": "The refund window is 30 days.", "tags": ["Sales"]},
    )
    assert sales.json()["tags"] == ["sales"]
    support = await client.post(
        base + "/text", json={"title": "Support", "text": "Refund requests go to support."}
    )
    await app.state.knowledge_worker.drain()

    assert set(await _search(client, kb, "refund")) == {"Sales", "Support"}
    assert await _search(client, kb, "refund", tags=["sales"]) == ["Sales"]

    tagged = await client.patch(
        f"{base}/{support.json()['id']}", json={"tags": ["support", "sales"], "title": "Help"}
    )
    assert tagged.json()["tags"] == ["sales", "support"]
    assert set(await _search(client, kb, "refund", tags=["sales"])) == {"Sales", "Help"}
    no_refresh = await client.patch(f"{base}/{support.json()['id']}", json={"refresh_hours": 24})
    assert no_refresh.json()["code"] == "not_a_web_page"


async def test_web_page_is_imported_again_when_due(
    app: FastAPI, client: AsyncClient, register: RegisterFn, site: None
) -> None:
    await register(client)
    kb = (await create_base(client))["id"]
    base = f"/v1/knowledge-bases/{kb}/documents"
    added = await client.post(
        base + "/url", json={"url": "https://cafe.example.com/menu", "refresh_hours": 24}
    )
    assert added.status_code == 201, added.text
    document = added.json()
    assert document["refresh_hours"] == 24
    assert document["next_refresh_at"] is not None
    worker = app.state.knowledge_worker
    await worker.drain()
    assert await worker.refresh_next() is False  # not due yet

    async def make_due() -> None:
        async with app.state.sessionmaker() as db:
            await db.execute(
                update(KnowledgeDocument).values(
                    next_refresh_at=text("now() - interval '1 minute'")
                )
            )
            await db.commit()

    await make_due()
    assert await worker.refresh_next() is True  # unchanged: nothing to re-index
    assert await worker.drain() == 0
    state = (await client.get(f"{base}/{document['id']}")).json()
    assert state["last_checked_at"] is not None
    assert state["status"] == "ready"

    PAGES["v"] = "<html><title>Menu</title><body><p>Soup of the day: pumpkin.</p></body></html>"
    try:
        await make_due()
        assert await worker.refresh_next() is True
        assert await worker.drain() == 1
        assert await _search(client, kb, "pumpkin soup") == ["Menu"]
        detail = (await client.get(f"{base}/{document['id']}")).json()
        assert "pumpkin" in detail["text_preview"]
    finally:
        PAGES["v"] = PAGES["v"].replace("pumpkin", "tomato")

    stopped = await client.patch(f"{base}/{document['id']}", json={"refresh_hours": 0})
    assert stopped.json()["refresh_hours"] is None
    assert stopped.json()["next_refresh_at"] is None


async def test_scanned_files_go_through_ocr(
    app: FastAPI, client: AsyncClient, register: RegisterFn, ocr: FakeOcr
) -> None:
    from pypdf import PdfWriter

    await register(client)
    kb = (await create_base(client))["id"]
    url = f"/v1/knowledge-bases/{kb}/documents/upload"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)  # no text layer, like a scan
    buffer = io.BytesIO()
    writer.write(buffer)
    scanned = await client.post(
        url, files={"file": ("invoice.pdf", buffer.getvalue(), "application/pdf")}
    )
    assert scanned.status_code == 201, scanned.text
    assert scanned.json()["status"] == "pending"
    photo = await client.post(url, files={"file": ("board.png", b"\x89PNG fake", "image/png")})
    assert photo.status_code == 201

    assert await app.state.knowledge_worker.drain() == 2
    assert sorted(ocr.calls) == ["image", "pdf"]
    assert await _search(client, kb, "how long is the warranty") == ["invoice.pdf"]
    async with app.state.sessionmaker() as db:
        left = await db.scalar(
            text("SELECT count(*) FROM knowledge_documents WHERE pending_file IS NOT NULL")
        )
    assert left == 0  # the original files are not kept after OCR

    ocr.available = False
    refused = await client.post(url, files={"file": ("other.png", b"\x89PNG 2", "image/png")})
    assert refused.status_code == 422
    assert refused.json()["code"] == "ocr_unavailable"
