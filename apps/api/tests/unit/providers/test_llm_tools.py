"""Tool calling in the LLM adapters: request format, streamed calls, history replay."""

from app.providers.interfaces import ChatMessage, ChatRequest, ToolCall, ToolSpec
from app.providers.llm.anthropic import AnthropicLLM
from app.providers.llm.google import GoogleLLM
from app.providers.llm.openai import OpenAIChatLLM
from tests.unit.providers.helpers import collect, make_http, sse

SPEC = ToolSpec(
    "lookup_order",
    "Look up an order",
    {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]},
)
CALL = ToolCall("call_1", "lookup_order", {"order_id": "A1"})
HISTORY = [
    ChatMessage("system", "Be brief."),
    ChatMessage("user", "Where is order A1?"),
    ChatMessage("assistant", "One moment.", tool_calls=(CALL,)),
    ChatMessage("tool", '{"status":"shipped"}', tool_call_id="call_1", name="lookup_order"),
]


def calls(events: list[object]) -> list[ToolCall]:
    return [e for e in events if isinstance(e, ToolCall)]


async def test_openai_tool_calls_stream_in_fragments() -> None:
    http, rec = make_http(
        lambda r: sse(
            (None, {"choices": [{"delta": {"content": "One moment."}}]}),
            (
                None,
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_9",
                                        "function": {"name": "lookup_order", "arguments": ""},
                                    }
                                ]
                            }
                        }
                    ]
                },
            ),
            (
                None,
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [{"index": 0, "function": {"arguments": '{"order_'}}]
                            }
                        }
                    ]
                },
            ),
            (
                None,
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [{"index": 0, "function": {"arguments": 'id":"A1"}'}}]
                            }
                        }
                    ]
                },
            ),
            (None, {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}),
            (None, "[DONE]"),
        )
    )
    request = ChatRequest(model="m", messages=HISTORY, tools=(SPEC,))
    events = await collect(OpenAIChatLLM(http, "sk").stream_chat(request))
    assert calls(events) == [ToolCall("call_9", "lookup_order", {"order_id": "A1"})]
    body = rec.last_json()
    assert body["tools"][0]["function"]["name"] == "lookup_order"
    assistant, tool = body["messages"][2], body["messages"][3]
    assert assistant["tool_calls"][0]["function"] == {
        "name": "lookup_order",
        "arguments": '{"order_id": "A1"}',
    }
    assert tool == {"role": "tool", "tool_call_id": "call_1", "content": '{"status":"shipped"}'}


async def test_openai_invalid_arguments_are_kept_raw() -> None:
    http, _ = make_http(
        lambda r: sse(
            (
                None,
                {
                    "choices": [
                        {
                            "delta": {
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "c",
                                        "function": {"name": "lookup_order", "arguments": "{oops"},
                                    }
                                ]
                            }
                        }
                    ]
                },
            ),
            (None, "[DONE]"),
        )
    )
    request = ChatRequest(model="m", messages=HISTORY[:2], tools=(SPEC,))
    [call] = calls(await collect(OpenAIChatLLM(http, "sk").stream_chat(request)))
    assert call.arguments == {}
    assert call.raw_arguments == "{oops"


async def test_anthropic_tool_use_blocks() -> None:
    http, rec = make_http(
        lambda r: sse(
            ("message_start", {"message": {"usage": {"input_tokens": 9}}}),
            ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}),
            (
                "content_block_delta",
                {"index": 0, "delta": {"type": "text_delta", "text": "Checking."}},
            ),
            ("content_block_stop", {"index": 0}),
            (
                "content_block_start",
                {
                    "index": 1,
                    "content_block": {"type": "tool_use", "id": "toolu_1", "name": "lookup_order"},
                },
            ),
            (
                "content_block_delta",
                {"index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"order_id":'}},
            ),
            (
                "content_block_delta",
                {"index": 1, "delta": {"type": "input_json_delta", "partial_json": '"A1"}'}},
            ),
            ("content_block_stop", {"index": 1}),
            (
                "message_delta",
                {"delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 5}},
            ),
            ("message_stop", {}),
        )
    )
    request = ChatRequest(model="claude-x", messages=HISTORY + HISTORY[3:], tools=(SPEC,))
    events = await collect(AnthropicLLM(http, "key").stream_chat(request))
    assert calls(events) == [ToolCall("toolu_1", "lookup_order", {"order_id": "A1"})]
    body = rec.last_json()
    assert body["tools"][0]["input_schema"]["required"] == ["order_id"]
    assistant, results = body["messages"][1], body["messages"][2]
    assert assistant["content"][1] == {
        "type": "tool_use",
        "id": "call_1",
        "name": "lookup_order",
        "input": {"order_id": "A1"},
    }
    # Consecutive tool results are merged into one user message.
    assert results["role"] == "user"
    assert len(results["content"]) == 2
    assert results["content"][0]["type"] == "tool_result"


async def test_gemini_function_calls_keep_thought_signatures() -> None:
    chunk = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "functionCall": {"name": "lookup_order", "args": {"order_id": "A1"}},
                            "thoughtSignature": "sig-123",
                        }
                    ]
                },
                "finishReason": "STOP",
            }
        ]
    }
    http, rec = make_http(lambda r: sse((None, chunk)))
    request = ChatRequest(model="gemini-x", messages=HISTORY[:2], tools=(SPEC,))
    [call] = calls(await collect(GoogleLLM(http, "key").stream_chat(request)))
    assert call.name == "lookup_order"
    assert call.arguments == {"order_id": "A1"}
    assert call.provider_data == {"thoughtSignature": "sig-123"}
    assert rec.last_json()["tools"][0]["functionDeclarations"][0]["parametersJsonSchema"]

    replay = ChatRequest(
        model="gemini-x",
        messages=[
            *HISTORY[:2],
            ChatMessage("assistant", "", tool_calls=(call,)),
            ChatMessage("tool", "shipped", tool_call_id=call.id, name="lookup_order"),
        ],
    )
    await collect(GoogleLLM(http, "key").stream_chat(replay))
    contents = rec.last_json()["contents"]
    assert contents[1]["parts"][0]["thoughtSignature"] == "sig-123"
    assert contents[2]["parts"][0]["functionResponse"] == {
        "name": "lookup_order",
        "response": {"result": "shipped"},
    }
