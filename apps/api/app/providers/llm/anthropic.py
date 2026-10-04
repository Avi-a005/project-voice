"""Anthropic Messages API (streaming)."""

from __future__ import annotations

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
    TextDelta,
    ToolCall,
    Usage,
    parse_arguments,
)

ANTHROPIC_BASE_URL = "https://api.anthropic.com/v1"
ANTHROPIC_VERSION = "2023-06-01"
_MAX_MODEL_PAGES = 5
_RETRYABLE = ("overloaded_error", "rate_limit_error")
# Current Claude generations reject sampling parameters (temperature) with a 400;
# older models (Haiku 4.5, the 4.6 family and earlier) still accept them.
_NO_SAMPLING_PREFIXES = (
    "claude-opus-5",
    "claude-sonnet-5",
    "claude-fable",
    "claude-mythos",
    "claude-opus-4-7",
    "claude-opus-4-8",
)


def accepts_temperature(model: str) -> bool:
    return not model.startswith(_NO_SAMPLING_PREFIXES)


def anthropic_messages(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    """Assistant tool calls become `tool_use` blocks; tool results become
    `tool_result` blocks, merged into one user message per assistant turn."""
    out: list[dict[str, Any]] = []
    for message in messages:
        if message.role == "system":
            continue
        if message.role == "tool":
            block = {
                "type": "tool_result",
                "tool_use_id": message.tool_call_id,
                "content": message.content,
            }
            previous = out[-1] if out else None
            if (
                previous is not None
                and previous["role"] == "user"
                and isinstance(previous["content"], list)
                and all(b.get("type") == "tool_result" for b in previous["content"])
            ):
                previous["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
            continue
        if message.role == "assistant" and message.tool_calls:
            blocks: list[dict[str, Any]] = []
            if message.content:
                blocks.append({"type": "text", "text": message.content})
            blocks += [
                {"type": "tool_use", "id": c.id, "name": c.name, "input": dict(c.arguments)}
                for c in message.tool_calls
            ]
            out.append({"role": "assistant", "content": blocks})
            continue
        out.append({"role": message.role, "content": message.content})
    return out


class AnthropicLLM(LLMProvider):
    def __init__(self, http: ProviderHttp, api_key: str) -> None:
        self.http = http
        self.headers = {"x-api-key": api_key, "anthropic-version": ANTHROPIC_VERSION}

    async def stream_chat(self, request: ChatRequest) -> AsyncIterator[ChatEvent]:
        system = "\n\n".join(m.content for m in request.messages if m.role == "system")
        body: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens,
            "messages": anthropic_messages(request.messages),
            "stream": True,
        }
        if request.tools:
            body["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": dict(t.parameters)}
                for t in request.tools
            ]
        if system:
            body["system"] = system
        if request.temperature is not None and accepts_temperature(request.model):
            body["temperature"] = request.temperature

        input_tokens: int | None = None
        output_tokens: int | None = None
        stop_reason: str | None = None
        tool_blocks: dict[int, dict[str, str]] = {}
        async with self.http.stream(
            "POST", f"{ANTHROPIC_BASE_URL}/messages", json=body, headers=self.headers
        ) as response:
            async for event, data in iter_sse(response):
                payload = parse_json_event(data)
                kind = event or payload.get("type")
                if kind == "message_start":
                    usage = (payload.get("message") or {}).get("usage") or {}
                    input_tokens = usage.get("input_tokens")
                elif kind == "content_block_start":
                    block = payload.get("content_block") or {}
                    if block.get("type") == "tool_use":
                        tool_blocks[payload.get("index", 0)] = {
                            "id": str(block.get("id", "")),
                            "name": str(block.get("name", "")),
                            "json": "",
                        }
                elif kind == "content_block_delta":
                    delta = payload.get("delta") or {}
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        yield TextDelta(delta["text"])
                    elif delta.get("type") == "input_json_delta":
                        pending = tool_blocks.get(payload.get("index", 0))
                        if pending is not None:
                            pending["json"] += delta.get("partial_json") or ""
                elif kind == "content_block_stop":
                    done = tool_blocks.pop(payload.get("index", 0), None)
                    if done is not None:
                        arguments, raw = parse_arguments(done["json"])
                        yield ToolCall(done["id"], done["name"], arguments, raw)
                elif kind == "message_delta":
                    stop_reason = (payload.get("delta") or {}).get("stop_reason") or stop_reason
                    output_tokens = (payload.get("usage") or {}).get("output_tokens", output_tokens)
                elif kind == "error":
                    error = payload.get("error") or {}
                    error_kind = (
                        ProviderErrorKind.RATE_LIMITED
                        if error.get("type") in _RETRYABLE
                        else ProviderErrorKind.UNAVAILABLE
                    )
                    raise ProviderError(error_kind, str(error.get("message", "stream error")))
                elif kind == "message_stop":
                    break
        yield Usage(input_tokens, output_tokens)
        yield Finish(stop_reason)

    async def list_models(self) -> list[ModelInfo]:
        models: list[ModelInfo] = []
        params: dict[str, str | int] = {"limit": 100}
        for _ in range(_MAX_MODEL_PAGES):
            body = await self.http.json(
                "GET", f"{ANTHROPIC_BASE_URL}/models", headers=self.headers, params=params
            )
            data = body.get("data") if isinstance(body, dict) else None
            if not isinstance(data, list):
                raise ProviderError(ProviderErrorKind.PROTOCOL, "Unexpected models response")
            models.extend(ModelInfo(str(m["id"]), m.get("display_name")) for m in data if "id" in m)
            if not body.get("has_more") or not body.get("last_id"):
                break
            params["after_id"] = body["last_id"]
        return models
