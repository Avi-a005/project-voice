"""OpenAI Chat Completions, also used for OpenAI-compatible servers
(vLLM, Ollama, LM Studio, llama.cpp server, OpenRouter, ...)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from app.providers.errors import ProviderError, ProviderErrorKind
from app.providers.http import ProviderHttp, iter_sse, parse_json_event
from app.providers.interfaces import (
    ChatEvent,
    ChatMessage,
    ChatRequest,
    Finish,
    LLMProvider,
    ModelInfo,
    Reasoning,
    TextDelta,
    ToolCall,
    Usage,
    parse_arguments,
)
from app.providers.llm.think_filter import ThinkFilter

OPENAI_BASE_URL = "https://api.openai.com/v1"


def bearer(api_key: str | None) -> dict[str, str]:
    return {"authorization": f"Bearer {api_key}"} if api_key else {}


def openai_message(message: ChatMessage) -> dict[str, Any]:
    if message.role == "tool":
        return {"role": "tool", "tool_call_id": message.tool_call_id, "content": message.content}
    out: dict[str, Any] = {"role": message.role, "content": message.content}
    if message.tool_calls:
        out["content"] = message.content or None
        out["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(dict(call.arguments))},
            }
            for call in message.tool_calls
        ]
    return out


class _ToolCallBuffer:
    """Tool calls stream as fragments keyed by index; the id and name arrive
    first and the JSON arguments in pieces."""

    def __init__(self) -> None:
        self.calls: dict[int, dict[str, str]] = {}

    def feed(self, fragments: list[dict[str, Any]]) -> None:
        for position, fragment in enumerate(fragments):
            index = fragment.get("index", position)
            call = self.calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
            call["id"] = fragment.get("id") or call["id"]
            function = fragment.get("function") or {}
            call["name"] += function.get("name") or ""
            arguments = function.get("arguments")
            if isinstance(arguments, dict):  # some servers send a parsed object
                call["arguments"] = json.dumps(arguments)
            elif arguments:
                call["arguments"] += arguments

    def build(self) -> list[ToolCall]:
        built = []
        for index in sorted(self.calls):
            call = self.calls[index]
            if not call["name"]:
                continue
            arguments, raw = parse_arguments(call["arguments"])
            built.append(ToolCall(call["id"] or "call_" + str(index), call["name"], arguments, raw))
        return built


class OpenAIChatLLM(LLMProvider):
    def __init__(
        self,
        http: ProviderHttp,
        api_key: str | None,
        base_url: str = OPENAI_BASE_URL,
        *,
        official: bool = True,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.http = http
        self.base_url = base_url.rstrip("/")
        self.headers = {**bearer(api_key), **(extra_headers or {})}
        # OpenAI renamed max_tokens; most compatible servers still expect the old name.
        self._max_tokens_field = "max_completion_tokens" if official else "max_tokens"

    async def stream_chat(self, request: ChatRequest) -> AsyncIterator[ChatEvent]:
        body: dict[str, Any] = {
            "model": request.model,
            "messages": [openai_message(m) for m in request.messages],
            "stream": True,
            "stream_options": {"include_usage": True},
            self._max_tokens_field: request.max_tokens,
        }
        if request.temperature is not None:
            body["temperature"] = request.temperature
        if request.tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": dict(t.parameters),
                    },
                }
                for t in request.tools
            ]

        finish: str | None = None
        think = ThinkFilter()
        tool_calls = _ToolCallBuffer()
        async with self.http.stream(
            "POST", f"{self.base_url}/chat/completions", json=body, headers=self.headers
        ) as response:
            async for _event, data in iter_sse(response):
                if data.strip() == "[DONE]":
                    break
                chunk = parse_json_event(data)
                if isinstance(chunk.get("error"), dict):
                    message = str(chunk["error"].get("message", "error"))
                    raise ProviderError(ProviderErrorKind.UNAVAILABLE, message)
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    # Separate reasoning fields (Ollama "reasoning", vLLM/DeepSeek
                    # "reasoning_content") are never part of the answer.
                    think.reasoning_chars += len(
                        delta.get("reasoning") or delta.get("reasoning_content") or ""
                    )
                    visible = think.feed(delta.get("content") or "")
                    if visible:
                        yield TextDelta(visible)
                    if delta.get("tool_calls"):
                        tool_calls.feed(delta["tool_calls"])
                    if choice.get("finish_reason"):
                        finish = choice["finish_reason"]
                usage = chunk.get("usage")
                if usage:
                    yield Usage(usage.get("prompt_tokens"), usage.get("completion_tokens"))
        rest = think.flush()
        if rest:
            yield TextDelta(rest)
        if think.reasoning_chars:
            yield Reasoning(think.reasoning_chars)
        for call in tool_calls.build():
            yield call
        yield Finish(finish)

    async def list_models(self) -> list[ModelInfo]:
        body = await self.http.json("GET", f"{self.base_url}/models", headers=self.headers)
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, list):
            raise ProviderError(ProviderErrorKind.PROTOCOL, "Unexpected models response")
        models = [ModelInfo(str(m["id"])) for m in data if isinstance(m, dict) and "id" in m]
        return sorted(models, key=lambda m: m.id)
