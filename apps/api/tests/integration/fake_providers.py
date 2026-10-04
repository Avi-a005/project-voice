"""A fake upstream for provider calls in integration tests.

Behaves like the real APIs for the endpoints the platform calls: any key
containing "bad" is rejected with 401, like a real provider would.
"""

from __future__ import annotations

import json

import httpx

from app.core.egress import EgressPolicy
from app.providers.http import ProviderHttp, allow_all, make_guard


def _authorized(request: httpx.Request) -> bool:
    values = [
        request.headers.get(h, "")
        for h in ("authorization", "x-api-key", "xi-api-key", "x-goog-api-key")
    ]
    return not any("bad" in v for v in values)


# Chat requests received by the fake upstream (for assertions).
CHAT_REQUESTS: list[dict[str, object]] = []


def _chat_stream(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    CHAT_REQUESTS.append(body)
    model = body["model"]
    if model == "fail-model":
        return httpx.Response(400, json={"error": {"message": "model failed to load"}})
    if model == "thinking-model":
        pieces = ["<think>private", " reasoning</think>", "\n\nSure, ", "I can help."]
    elif str(body["messages"][0].get("content", "")).startswith("You check the progress"):
        # Workflow step check: "EXIT <name> <json>" in the caller text picks that exit.
        transcript = str(body["messages"][-1]["content"])
        marker = transcript.rfind("EXIT ")
        answer: dict[str, object] = {"exit": "none", "details": {}}
        if marker != -1:
            _, name, details = transcript[marker:].split(" ", 2)
            answer = {"exit": name, "details": json.loads(details.splitlines()[0])}
        return _sse_response([{"choices": [{"delta": {"content": json.dumps(answer)}}]}])
    else:
        last_message = body["messages"][-1]
        last = last_message.get("content") or ""
        if last_message["role"] == "tool":
            pieces = ["Tool said: ", last]
        elif body.get("tools") and last.startswith("TOOL "):
            # "TOOL <name> <json arguments>" makes the fake model call that tool.
            _, name, arguments = last.split(" ", 2)
            call = {"index": 0, "id": "call_1", "function": {"name": name, "arguments": arguments}}
            chunks = [
                {"choices": [{"delta": {"content": "Let me check. "}}]},
                {"choices": [{"delta": {"tool_calls": [call]}}]},
                {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
            ]
            return _sse_response(chunks)
        else:
            pieces = ["You said: ", last]
    chunks = [{"choices": [{"delta": {"content": p}}]} for p in pieces]
    chunks.append({"choices": [{"delta": {}, "finish_reason": "stop"}]})
    chunks.append({"choices": [], "usage": {"prompt_tokens": 42, "completion_tokens": 7}})
    lines = "".join("data: " + json.dumps(c) + "\n\n" for c in chunks)
    lines += "data: [DONE]\n\n"
    return httpx.Response(
        200, content=lines.encode(), headers={"content-type": "text/event-stream"}
    )


def _sse_response(chunks: list[dict[str, object]]) -> httpx.Response:
    lines = "".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx.Response(
        200, content=lines.encode(), headers={"content-type": "text/event-stream"}
    )


# Embedding requests received (for assertions).
EMBED_REQUESTS: list[dict[str, object]] = []


def fake_vector(text: str, dims: int) -> list[float]:
    """Deterministic bag-of-words vector: texts sharing words are similar."""
    import hashlib
    import math
    import re

    vector = [0.0] * dims
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        vector[int(hashlib.sha256(word.encode()).hexdigest(), 16) % dims] += 1.0
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


def _embeddings(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    EMBED_REQUESTS.append(body)
    model = str(body["model"])
    if model.startswith("fail"):
        return httpx.Response(500, json={"error": {"message": "embedding model crashed"}})
    dims = int(model.rsplit("-", 1)[-1]) if model.rsplit("-", 1)[-1].isdigit() else 64
    inputs = body["input"] if isinstance(body["input"], list) else [body["input"]]
    data = [
        {"index": i, "embedding": fake_vector(str(text), dims)} for i, text in enumerate(inputs)
    ]
    return httpx.Response(200, json={"data": data})


def handler(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/embeddings") and request.method == "POST":
        if not _authorized(request):
            return httpx.Response(401, json={"error": {"message": "Invalid API key"}})
        return _embeddings(request)
    if request.url.path.endswith("/chat/completions") and request.method == "POST":
        if not _authorized(request):
            return httpx.Response(401, json={"error": {"message": "Invalid API key"}})
        return _chat_stream(request)
    if not _authorized(request):
        return httpx.Response(401, json={"error": {"message": "Invalid API key"}})
    host, path = request.url.host, request.url.path
    if path.endswith("/models"):
        return httpx.Response(200, json={"data": [{"id": "model-b"}, {"id": "model-a"}]})
    if host == "api.elevenlabs.io" and path == "/v2/voices":
        voices = [{"voice_id": "v1", "name": "Aria", "labels": {"language": "en"}}]
        return httpx.Response(200, json={"voices": voices, "has_more": False})
    if host == "api.elevenlabs.io" and path.startswith("/v1/text-to-speech/"):
        if "missing" in path:
            return httpx.Response(400, json={"detail": {"message": "voice_not_found"}})
        return httpx.Response(200, content=b"ID3-fake-mp3-audio")
    if host == "api.deepgram.com" and path == "/v1/projects":
        return httpx.Response(200, json={"projects": []})
    return httpx.Response(404, json={"error": "not found"})


def fake_http(*, real_guard: bool = False) -> ProviderHttp:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    guard = make_guard(EgressPolicy(allow_private=False)) if real_guard else allow_all
    return ProviderHttp(client, guard)
