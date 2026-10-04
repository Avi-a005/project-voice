"""Knowledge bases end to end: create, add documents, index, search, isolation."""

import io
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import docx
import httpx
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select

from app.models import KnowledgeBase, KnowledgeChunk
from app.tools.runtime import ToolServices
from tests.integration import fake_providers
from tests.integration.conftest import ClientFactory, RegisterFn

HANDBOOK = """# Opening hours

We are open Monday to Friday from 9 am to 6 pm, and on Saturday from 10 am to 2 pm.
We are closed on Sundays and public holidays.

# Prices

A standard haircut costs 25 dollars. Colouring starts at 60 dollars.
Gift cards use the code ZX-4471 at checkout.

# Cancellations

Please cancel at least 24 hours in advance, otherwise a 10 dollar fee applies.
"""

PAGE = (
    "<html><head><title>Parking FAQ</title></head><body><nav>menu</nav><h1>Parking</h1>"
    "<p>Free parking is available behind the salon for up to two hours.</p>"
    "<script>x()</script></body></html>"
)


def web(request: httpx.Request) -> httpx.Response:
    if request.headers["host"] == "docs.example.com" and request.url.path == "/faq":
        return httpx.Response(200, text=PAGE, headers={"content-type": "text/html; charset=utf-8"})
    return httpx.Response(404, text="missing")


async def resolver(host: str, port: int) -> list[str]:
    return ["10.0.0.9"] if host == "intranet.example.com" else ["93.184.216.34"]


@pytest.fixture(autouse=True)
async def upstreams(app: FastAPI) -> AsyncIterator[None]:
    original_http, original_tools = app.state.provider_http, app.state.tools
    original_knowledge_http = app.state.knowledge.http
    fake = fake_providers.fake_http()
    app.state.provider_http = fake
    app.state.knowledge.http = fake
    app.state.tools = ToolServices.create(
        app.state.settings,
        app.state.sessionmaker,
        app.state.keyring,
        app.state.rate_limiter,
        app.state.redis,
        inner=httpx.MockTransport(web),
        resolver=resolver,
        stdio_servers={},
    )
    fake_providers.EMBED_REQUESTS.clear()
    yield
    await app.state.tools.aclose()
    await fake.aclose()
    app.state.provider_http, app.state.tools = original_http, original_tools
    app.state.knowledge.http = original_knowledge_http


async def credential(client: AsyncClient) -> str:
    response = await client.post(
        "/v1/credentials",
        json={
            "provider": "openai_compatible",
            "label": "Local",
            "values": {"base_url": "http://llm.internal:11434/v1"},
        },
    )
    return str(response.json()["id"])


async def create_base(client: AsyncClient, model: str = "fake-embed", **extra: Any) -> Any:
    response = await client.post(
        "/v1/knowledge-bases",
        json={
            "name": extra.pop("name", "Salon handbook"),
            "credential_id": await credential(client)
            if "credential_id" not in extra
            else extra.pop("credential_id"),
            "embedding_model": model,
            "chunk_size": 400,
            "chunk_overlap": 50,
        }
        | extra,
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_text_document_is_indexed_and_searchable(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    kb = await create_base(client)
    assert kb["dimensions"] == 64
    base_url = "/v1/knowledge-bases/" + kb["id"]

    added = await client.post(
        base_url + "/documents/text", json={"title": "Handbook", "text": HANDBOOK}
    )
    assert added.status_code == 201, added.text
    assert added.json()["status"] == "pending"
    duplicate = await client.post(
        base_url + "/documents/text", json={"title": "Again", "text": HANDBOOK}
    )
    assert duplicate.status_code == 409

    assert await app.state.knowledge_worker.drain() == 1
    documents = (await client.get(base_url + "/documents")).json()
    assert documents[0]["status"] == "ready"
    assert documents[0]["chunk_count"] >= 3
    stats = (await client.get(base_url)).json()
    assert stats["ready"] == 1
    assert stats["chunks"] == documents[0]["chunk_count"]

    found = (
        await client.post(base_url + "/search", json={"query": "when are you open on saturday"})
    ).json()
    assert found["hits"][0]["heading"] == "Opening hours"
    assert found["hits"][0]["title"] == "Handbook"
    code = (await client.post(base_url + "/search", json={"query": "ZX-4471"})).json()
    assert code["hits"][0]["heading"] == "Prices"  # keyword match on an exact code

    detail = (await client.get(base_url + "/documents/" + documents[0]["id"])).json()
    assert detail["text_preview"].startswith("# Opening hours")


async def test_uploads_and_limits(app: FastAPI, client: AsyncClient, register: RegisterFn) -> None:
    await register(client)
    kb = await create_base(client)
    url = "/v1/knowledge-bases/" + kb["id"] + "/documents/upload"

    word = docx.Document()
    word.add_heading("Refund policy", level=1)
    word.add_paragraph("Refunds are issued within 14 days to the original card.")
    buffer = io.BytesIO()
    word.save(buffer)
    files = {"file": ("policy.docx", buffer.getvalue(), "application/octet-stream")}
    uploaded = await client.post(url, files=files)
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["title"] == "policy.docx"

    note = {"file": ("notes.md", b"# Staff\n\nAva works on Tuesdays.", "text/markdown")}
    assert (await client.post(url, files=note)).status_code == 201
    binary = {"file": ("setup.exe", b"MZ\x90\x00", "application/octet-stream")}
    rejected = await client.post(url, files=binary)
    assert rejected.status_code == 422
    assert rejected.json()["code"] == "unreadable_file"
    huge = {"file": ("big.txt", b"x" * (11 * 1024 * 1024), "text/plain")}
    assert (await client.post(url, files=huge)).status_code == 413

    await app.state.knowledge_worker.drain()
    found = (
        await client.post(
            "/v1/knowledge-bases/" + kb["id"] + "/search",
            json={"query": "how long do refunds take"},
        )
    ).json()
    assert found["hits"][0]["heading"] == "Refund policy"


async def test_web_pages_go_through_the_egress_policy(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    kb = await create_base(client)
    url = "/v1/knowledge-bases/" + kb["id"] + "/documents/url"
    added = await client.post(url, json={"url": "https://docs.example.com/faq"})
    assert added.status_code == 201, added.text
    assert added.json()["title"] == "Parking FAQ"
    blocked = await client.post(url, json={"url": "https://intranet.example.com/secret"})
    assert blocked.status_code == 422
    assert blocked.json()["code"] == "egress_blocked"
    missing = await client.post(url, json={"url": "https://docs.example.com/nope"})
    assert missing.status_code == 502

    await app.state.knowledge_worker.drain()
    detail = (
        await client.get("/v1/knowledge-bases/" + kb["id"] + "/documents/" + added.json()["id"])
    ).json()
    assert "Free parking" in detail["text_preview"]
    assert "menu" not in detail["text_preview"]  # navigation is dropped


async def test_failures_retry_then_fail(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    kb = await create_base(client)
    # Switch the model to one that fails (simulates a provider outage after creation).
    async with app.state.sessionmaker() as db:
        row = await db.get(KnowledgeBase, uuid.UUID(kb["id"]))
        assert row is not None
        row.embedding_model = "fail-embed"
        await db.commit()
    base_url = "/v1/knowledge-bases/" + kb["id"]
    await client.post(base_url + "/documents/text", json={"title": "T", "text": "Some text here."})
    assert await app.state.knowledge_worker.drain() == 3  # three attempts
    document = (await client.get(base_url + "/documents")).json()[0]
    assert document["status"] == "failed"
    assert "crashed" in document["error"]


async def test_bad_models_and_providers_are_rejected(
    client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    cred = await credential(client)
    failing = await client.post(
        "/v1/knowledge-bases",
        json={"name": "KB", "credential_id": cred, "embedding_model": "fail-embed"},
    )
    assert failing.status_code == 502
    deepgram = (
        await client.post(
            "/v1/credentials",
            json={"provider": "deepgram", "label": "DG", "values": {"api_key": "dg-key-123456789"}},
        )
    ).json()
    wrong_kind = await client.post(
        "/v1/knowledge-bases",
        json={"name": "KB", "credential_id": deepgram["id"], "embedding_model": "x"},
    )
    assert wrong_kind.status_code == 422


async def test_deletion_isolation_and_768_dimension_index(
    app: FastAPI, client: AsyncClient, register: RegisterFn, make_client: ClientFactory
) -> None:
    await register(client)
    kb = await create_base(client, model="fake-768")
    assert kb["dimensions"] == 768
    base_url = "/v1/knowledge-bases/" + kb["id"]
    doc = (
        await client.post(base_url + "/documents/text", json={"title": "H", "text": HANDBOOK})
    ).json()
    await app.state.knowledge_worker.drain()
    hits = (await client.post(base_url + "/search", json={"query": "cancel fee"})).json()["hits"]
    assert hits[0]["heading"] == "Cancellations"

    other = make_client()
    await register(other, email="eve@example.com", name="Eve")
    assert (await other.get(base_url)).status_code == 404
    assert (await other.post(base_url + "/search", json={"query": "x"})).status_code == 404

    assert (await client.delete(base_url + "/documents/" + doc["id"])).status_code == 204
    async with app.state.sessionmaker() as db:
        left = await db.scalar(select(func.count()).select_from(KnowledgeChunk))
    assert left == 0
    assert (await client.delete(base_url)).status_code == 204
    assert (await client.get(base_url)).status_code == 404


def parse_sse(body: str) -> list[tuple[str, Any]]:
    events = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return [(k, d) for k, d in events if k != "user"]


async def ready_base_and_agent(
    app: FastAPI, client: AsyncClient, knowledge: dict[str, Any], workflow: Any = None
) -> tuple[Any, Any]:
    kb = await create_base(client)
    await client.post(
        "/v1/knowledge-bases/" + kb["id"] + "/documents/text",
        json={"title": "Handbook", "text": HANDBOOK},
    )
    await app.state.knowledge_worker.drain()
    agent = (await client.post("/v1/agents", json={"name": "Ava", "template": "support"})).json()
    config = agent["config"] | {
        "llm": {"credential_id": kb["credential_id"], "model": "llama3.1:8b", "max_tokens": 120},
        "knowledge": {"base_ids": [kb["id"]]} | knowledge,
    }
    if workflow is not None:
        config["workflow"] = workflow
    response = await client.patch("/v1/agents/" + agent["id"], json={"config": config})
    assert response.status_code == 200, response.text
    return kb, response.json()


async def chat(client: AsyncClient, agent: Any, text: str) -> tuple[Any, list[tuple[str, Any]]]:
    conversation = (
        await client.post("/v1/agents/" + agent["id"] + "/conversations", json={})
    ).json()
    response = await client.post(
        "/v1/conversations/" + conversation["id"] + "/messages", json={"content": text}
    )
    assert response.status_code == 200, response.text
    return conversation, parse_sse(response.text)


def last_system() -> str:
    request = [r for r in fake_providers.CHAT_REQUESTS if r["max_tokens"] != 1][-1]
    return str(request["messages"][0]["content"])


async def test_always_mode_adds_passages_before_the_reply(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    fake_providers.CHAT_REQUESTS.clear()
    _kb, agent = await ready_base_and_agent(app, client, {"mode": "always", "top_k": 2})
    conversation, events = await chat(client, agent, "are you open on saturday")
    assert events[0][0] == "sources"
    assert events[0][1]["sources"][0]["heading"] == "Opening hours"
    request = [r for r in fake_providers.CHAT_REQUESTS if r["max_tokens"] != 1][-1]
    question = str(request["messages"][-1]["content"])
    assert question.startswith("are you open on saturday")
    assert "[Reference information for your answer]" in question
    assert "Saturday from 10 am to 2 pm" in question
    # The system prompt stays unchanged, so the model server can reuse its cache.
    assert "Reference information" not in last_system()
    metrics = events[-1][1]["message"]["metrics"]
    assert metrics["retrieval_ms"] >= 0
    assert metrics["sources"][0]["title"] == "Handbook"
    traces = (await client.get("/v1/tool-executions?conversation_id=" + conversation["id"])).json()
    assert [t["function_name"] for t in traces] == ["search_knowledge"]


async def test_tool_mode_lets_the_model_search(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    fake_providers.CHAT_REQUESTS.clear()
    _kb, agent = await ready_base_and_agent(app, client, {"mode": "tool"})
    _conversation, events = await chat(
        client, agent, 'TOOL search_knowledge {"query": "cancellation fee"}'
    )
    kinds = [k for k, _ in events]
    assert kinds[:4] == ["delta", "tool_call", "tool_result", "sources"]
    reply = events[-1][1]["message"]["content"]
    assert "Cancellations" in reply  # the fake model echoes the tool result
    first_request = next(r for r in fake_providers.CHAT_REQUESTS if r["max_tokens"] != 1)
    assert "search_knowledge" in [t["function"]["name"] for t in first_request["tools"]]
    assert "Reference information" not in json.dumps(first_request["messages"])


async def test_workflow_knowledge_node_feeds_the_next_step(
    app: FastAPI, client: AsyncClient, register: RegisterFn
) -> None:
    await register(client)
    fake_providers.CHAT_REQUESTS.clear()
    workflow = {
        "enabled": True,
        "check_steps": False,
        "nodes": [
            {"id": "start", "type": "start"},
            {"id": "look", "type": "knowledge", "name": "Hours", "query": "opening hours saturday"},
            {
                "id": "talk",
                "type": "step",
                "name": "Answer",
                "instructions": "Use these facts: {{knowledge}}",
            },
            {"id": "end", "type": "end"},
        ],
        "edges": [
            {"id": "e0", "source": "start", "target": "look"},
            {"id": "e1", "source": "look", "target": "talk"},
            {"id": "e2", "source": "talk", "target": "end", "label": "caller is done"},
        ],
    }
    _kb, agent = await ready_base_and_agent(app, client, {"mode": "tool"}, workflow)
    _conversation, _events = await chat(client, agent, "hello")
    system = last_system()
    assert "## Current step: Answer" in system
    assert "Saturday from 10 am" in system


async def test_agent_references_and_cleanup(
    app: FastAPI, client: AsyncClient, register: RegisterFn, make_client: ClientFactory
) -> None:
    await register(client)
    kb, agent = await ready_base_and_agent(app, client, {"mode": "always"})
    other = make_client()
    await register(other, email="eve@example.com", name="Eve")
    foreign = (await other.post("/v1/agents", json={"name": "Spy"})).json()
    config = foreign["config"] | {"knowledge": {"base_ids": [kb["id"]]}}
    rejected = await other.patch("/v1/agents/" + foreign["id"], json={"config": config})
    assert rejected.status_code == 422
    assert rejected.json()["code"] == "knowledge_base_not_found"

    broken = {
        "enabled": True,
        "nodes": [
            {"id": "start", "type": "start"},
            {"id": "look", "type": "knowledge", "query": ""},
        ],
        "edges": [{"id": "e0", "source": "start", "target": "look"}],
    }
    issues = (
        await client.post(
            "/v1/agents/" + agent["id"] + "/workflow/validate", json={"workflow": broken}
        )
    ).json()
    messages = [i["message"] for i in issues if i["level"] == "error"]
    assert any("needs a query" in m for m in messages)

    assert (await client.delete("/v1/knowledge-bases/" + kb["id"])).status_code == 204
    refreshed = (await client.get("/v1/agents/" + agent["id"])).json()
    assert refreshed["config"]["knowledge"]["base_ids"] == []
