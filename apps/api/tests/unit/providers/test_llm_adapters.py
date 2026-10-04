import httpx
import pytest

from app.providers.errors import ProviderError, ProviderErrorKind
from app.providers.interfaces import ChatMessage, ChatRequest, Finish, TextDelta, Usage
from app.providers.llm.anthropic import AnthropicLLM
from app.providers.llm.google import GoogleLLM
from app.providers.llm.openai import OpenAIChatLLM
from tests.unit.providers.helpers import collect, make_http, sse

REQUEST = ChatRequest(
    model="test-model",
    messages=[
        ChatMessage("system", "Be brief."),
        ChatMessage("user", "Hi"),
        ChatMessage("assistant", "Hello."),
        ChatMessage("user", "Bye"),
    ],
    temperature=0.3,
    max_tokens=50,
)


async def test_openai_streams_text_usage_and_finish() -> None:
    http, rec = make_http(
        lambda r: sse(
            (None, {"choices": [{"delta": {"role": "assistant"}}]}),
            (None, {"choices": [{"delta": {"content": "Good"}}]}),
            (None, {"choices": [{"delta": {"content": "bye"}, "finish_reason": "stop"}]}),
            (None, {"choices": [], "usage": {"prompt_tokens": 12, "completion_tokens": 2}}),
            (None, "[DONE]"),
        )
    )
    events = await collect(OpenAIChatLLM(http, "sk-test").stream_chat(REQUEST))
    assert events == [TextDelta("Good"), TextDelta("bye"), Usage(12, 2), Finish("stop")]

    request = rec.last
    assert str(request.url) == "https://api.openai.com/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer sk-test"
    body = rec.last_json()
    assert body["stream"] is True
    assert body["max_completion_tokens"] == 50
    assert body["temperature"] == 0.3
    assert body["messages"][0] == {"role": "system", "content": "Be brief."}


async def test_openai_compatible_uses_base_url_and_legacy_max_tokens() -> None:
    http, rec = make_http(lambda r: sse((None, "[DONE]")))
    llm = OpenAIChatLLM(http, None, "http://ollama:11434/v1/", official=False)
    await collect(llm.stream_chat(REQUEST))
    assert str(rec.last.url) == "http://ollama:11434/v1/chat/completions"
    assert "authorization" not in rec.last.headers
    assert rec.last_json()["max_tokens"] == 50


async def test_openai_list_models_sorted() -> None:
    http, _ = make_http(lambda r: httpx.Response(200, json={"data": [{"id": "b"}, {"id": "a"}]}))
    models = await OpenAIChatLLM(http, "k").list_models()
    assert [m.id for m in models] == ["a", "b"]


async def test_openai_mid_stream_error() -> None:
    http, _ = make_http(lambda r: sse((None, {"error": {"message": "overloaded"}})))
    with pytest.raises(ProviderError, match="overloaded"):
        await collect(OpenAIChatLLM(http, "k").stream_chat(REQUEST))


async def test_anthropic_stream_and_request_shape() -> None:
    http, rec = make_http(
        lambda r: sse(
            ("message_start", {"type": "message_start", "message": {"usage": {"input_tokens": 9}}}),
            ("content_block_start", {"type": "content_block_start", "index": 0}),
            ("ping", {"type": "ping"}),
            (
                "content_block_delta",
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Bye"}},
            ),
            (
                "content_block_delta",
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "!"}},
            ),
            (
                "message_delta",
                {
                    "type": "message_delta",
                    "delta": {"stop_reason": "end_turn"},
                    "usage": {"output_tokens": 3},
                },
            ),
            ("message_stop", {"type": "message_stop"}),
        )
    )
    events = await collect(AnthropicLLM(http, "ant-key").stream_chat(REQUEST))
    assert events == [TextDelta("Bye"), TextDelta("!"), Usage(9, 3), Finish("end_turn")]
    assert str(rec.last.url) == "https://api.anthropic.com/v1/messages"
    assert rec.last.headers["x-api-key"] == "ant-key"
    assert rec.last.headers["anthropic-version"] == "2023-06-01"
    body = rec.last_json()
    assert body["system"] == "Be brief."
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    assert body["max_tokens"] == 50


async def test_anthropic_stream_error_event() -> None:
    http, _ = make_http(
        lambda r: sse(
            (
                "error",
                {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}},
            )
        )
    )
    with pytest.raises(ProviderError) as info:
        await collect(AnthropicLLM(http, "k").stream_chat(REQUEST))
    assert info.value.kind is ProviderErrorKind.RATE_LIMITED


async def test_anthropic_list_models_paginates() -> None:
    pages = {
        None: {"data": [{"id": "m1", "display_name": "M1"}], "has_more": True, "last_id": "m1"},
        "m1": {"data": [{"id": "m2", "display_name": "M2"}], "has_more": False, "last_id": "m2"},
    }
    http, rec = make_http(lambda r: httpx.Response(200, json=pages[r.url.params.get("after_id")]))
    models = await AnthropicLLM(http, "k").list_models()
    assert [(m.id, m.name) for m in models] == [("m1", "M1"), ("m2", "M2")]
    assert len(rec.requests) == 2


async def test_google_stream_and_request_shape() -> None:
    http, rec = make_http(
        lambda r: sse(
            (
                None,
                {"candidates": [{"content": {"parts": [{"text": "thinking", "thought": True}]}}]},
            ),
            (
                None,
                {"candidates": [{"content": {"role": "model", "parts": [{"text": "Goodbye"}]}}]},
            ),
            (
                None,
                {
                    "candidates": [{"content": {"parts": [{"text": "."}]}, "finishReason": "STOP"}],
                    "usageMetadata": {"promptTokenCount": 7, "candidatesTokenCount": 2},
                },
            ),
        )
    )
    events = await collect(GoogleLLM(http, "g-key").stream_chat(REQUEST))
    assert events == [TextDelta("Goodbye"), TextDelta("."), Usage(7, 2), Finish("STOP")]
    url = rec.last.url
    assert url.path == "/v1beta/models/test-model:streamGenerateContent"
    assert url.params["alt"] == "sse"
    assert "key" not in url.params  # key travels in a header, not the URL
    assert rec.last.headers["x-goog-api-key"] == "g-key"
    body = rec.last_json()
    assert body["systemInstruction"] == {"parts": [{"text": "Be brief."}]}
    assert [c["role"] for c in body["contents"]] == ["user", "model", "user"]
    assert body["generationConfig"] == {"maxOutputTokens": 50, "temperature": 0.3}


async def test_google_list_models_filters_generation_capable() -> None:
    body = {
        "models": [
            {
                "name": "models/gemini-x",
                "displayName": "Gemini X",
                "supportedGenerationMethods": ["generateContent"],
            },
            {"name": "models/embed-1", "supportedGenerationMethods": ["embedContent"]},
        ]
    }
    http, _ = make_http(lambda r: httpx.Response(200, json=body))
    models = await GoogleLLM(http, "k").list_models()
    assert [(m.id, m.name) for m in models] == [("gemini-x", "Gemini X")]


async def test_openai_compatible_hides_inline_and_field_reasoning() -> None:
    from app.providers.interfaces import Reasoning

    http, _ = make_http(
        lambda r: sse(
            (None, {"choices": [{"delta": {"reasoning": "let me think"}}]}),
            (None, {"choices": [{"delta": {"content": "<think>private"}}]}),
            (None, {"choices": [{"delta": {"content": " plan</think>\n\nHello"}}]}),
            (None, {"choices": [{"delta": {"content": " there."}, "finish_reason": "stop"}]}),
            (None, "[DONE]"),
        )
    )
    llm = OpenAIChatLLM(http, None, "http://ollama:11434/v1", official=False)
    events = await collect(llm.stream_chat(REQUEST))
    text = "".join(e.text for e in events if isinstance(e, TextDelta))
    assert text == "Hello there."
    reasoning = [e for e in events if isinstance(e, Reasoning)]
    assert reasoning == [Reasoning(len("let me think") + len("private plan"))]
    assert events[-1] == Finish("stop")


@pytest.mark.parametrize(
    ("model", "sent"),
    [
        ("claude-haiku-4-5", True),
        ("claude-sonnet-4-6", True),
        ("claude-sonnet-5-5", False),
        ("claude-opus-5-5", False),
        ("claude-fable-5-1", False),
    ],
)
async def test_anthropic_omits_temperature_for_models_that_reject_it(
    model: str, sent: bool
) -> None:
    http, rec = make_http(lambda r: sse(("message_stop", {"type": "message_stop"})))
    request = ChatRequest(model=model, messages=[ChatMessage("user", "Hi")], temperature=0.5)
    await collect(AnthropicLLM(http, "k").stream_chat(request))
    assert ("temperature" in rec.last_json()) is sent
