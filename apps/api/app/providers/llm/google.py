"""Google Gemini API (generateContent, streaming over SSE)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

from app.providers.errors import ProviderError, ProviderErrorKind
from app.providers.http import ProviderHttp, iter_sse, parse_json_event
from app.providers.interfaces import (
    ChatEvent,
    ChatMessage,
    ChatRequest,
    Finish,
    LLMProvider,
    ModelInfo,
    TextDelta,
    ToolCall,
    Usage,
)

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
_MAX_MODEL_PAGES = 5


def model_path(model: str) -> str:
    return "models/" + quote(model.removeprefix("models/"), safe="-._")


def gemini_contents(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    """Function calls go back as `functionCall` parts (with their thought
    signature, which Gemini requires); results as `functionResponse` parts,
    merged into one user turn."""
    contents: list[dict[str, Any]] = []
    for message in messages:
        if message.role == "system":
            continue
        if message.role == "tool":
            part = {
                "functionResponse": {
                    "name": message.name or "",
                    "response": {"result": message.content},
                }
            }
            if message.tool_call_id and not message.tool_call_id.startswith("gemini_"):
                part["functionResponse"]["id"] = message.tool_call_id
            previous = contents[-1] if contents else None
            if (
                previous is not None
                and previous["role"] == "user"
                and all("functionResponse" in p for p in previous["parts"])
            ):
                previous["parts"].append(part)
            else:
                contents.append({"role": "user", "parts": [part]})
            continue
        role = "model" if message.role == "assistant" else "user"
        parts: list[dict[str, Any]] = []
        if message.content:
            parts.append({"text": message.content})
        for call in message.tool_calls:
            function_call: dict[str, Any] = {"name": call.name, "args": dict(call.arguments)}
            if not call.id.startswith("gemini_"):
                function_call["id"] = call.id
            tool_part: dict[str, Any] = {"functionCall": function_call}
            signature = (call.provider_data or {}).get("thoughtSignature")
            if signature:
                tool_part["thoughtSignature"] = signature
            parts.append(tool_part)
        contents.append({"role": role, "parts": parts or [{"text": ""}]})
    return contents


class GoogleLLM(LLMProvider):
    def __init__(self, http: ProviderHttp, api_key: str) -> None:
        self.http = http
        # Header auth keeps the key out of URLs (and therefore out of proxy logs).
        self.headers = {"x-goog-api-key": api_key}

    async def stream_chat(self, request: ChatRequest) -> AsyncIterator[ChatEvent]:
        system = "\n\n".join(m.content for m in request.messages if m.role == "system")
        generation: dict[str, Any] = {"maxOutputTokens": request.max_tokens}
        if request.temperature is not None:
            generation["temperature"] = request.temperature
        body: dict[str, Any] = {
            "contents": gemini_contents(request.messages),
            "generationConfig": generation,
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if request.tools:
            # parametersJsonSchema accepts standard JSON Schema (unlike `parameters`).
            body["tools"] = [
                {
                    "functionDeclarations": [
                        {
                            "name": t.name,
                            "description": t.description,
                            "parametersJsonSchema": dict(t.parameters),
                        }
                        for t in request.tools
                    ]
                }
            ]

        url = f"{GEMINI_BASE_URL}/{model_path(request.model)}:streamGenerateContent"
        usage: dict[str, Any] = {}
        finish: str | None = None
        calls = 0
        async with self.http.stream(
            "POST", url, params={"alt": "sse"}, json=body, headers=self.headers
        ) as response:
            async for _event, data in iter_sse(response):
                chunk = parse_json_event(data)
                if isinstance(chunk.get("error"), dict):
                    message = str(chunk["error"].get("message", "error"))
                    raise ProviderError(ProviderErrorKind.UNAVAILABLE, message)
                for candidate in chunk.get("candidates") or []:
                    for part in (candidate.get("content") or {}).get("parts") or []:
                        if part.get("text") and not part.get("thought"):
                            yield TextDelta(part["text"])
                        call = part.get("functionCall")
                        if isinstance(call, dict) and call.get("name"):
                            calls += 1
                            args = call.get("args")
                            signature = part.get("thoughtSignature")
                            yield ToolCall(
                                str(call.get("id") or "gemini_" + str(calls)),
                                str(call["name"]),
                                args if isinstance(args, dict) else {},
                                provider_data={"thoughtSignature": signature}
                                if signature
                                else None,
                            )
                    finish = candidate.get("finishReason") or finish
                usage = chunk.get("usageMetadata") or usage
        yield Usage(usage.get("promptTokenCount"), usage.get("candidatesTokenCount"))
        yield Finish(finish)

    async def list_models(self) -> list[ModelInfo]:
        models: list[ModelInfo] = []
        params: dict[str, str | int] = {"pageSize": 1000}
        for _ in range(_MAX_MODEL_PAGES):
            body = await self.http.json(
                "GET", f"{GEMINI_BASE_URL}/models", headers=self.headers, params=params
            )
            data = body.get("models") if isinstance(body, dict) else None
            if not isinstance(data, list):
                raise ProviderError(ProviderErrorKind.PROTOCOL, "Unexpected models response")
            for m in data:
                if "generateContent" in (m.get("supportedGenerationMethods") or []):
                    name = str(m["name"]).removeprefix("models/")
                    models.append(ModelInfo(name, m.get("displayName")))
            token = body.get("nextPageToken")
            if not token:
                break
            params["pageToken"] = token
        return models
