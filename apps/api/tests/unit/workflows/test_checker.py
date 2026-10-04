from collections.abc import AsyncIterator
from typing import Any

from app.providers.interfaces import ChatEvent, ChatRequest, LLMProvider, ModelInfo, TextDelta
from app.workflows.checker import _clean, _parse, check_step
from app.workflows.engine import WorkflowEngine
from tests.unit.workflows.helpers import FakeRuntime, order_workflow


class ScriptedLLM(LLMProvider):
    def __init__(self, answer: str) -> None:
        self.answer = answer
        self.requests: list[ChatRequest] = []

    async def stream_chat(self, request: ChatRequest) -> AsyncIterator[ChatEvent]:
        self.requests.append(request)
        yield TextDelta(self.answer)

    async def list_models(self) -> list[ModelInfo]:
        return []


async def started() -> tuple[WorkflowEngine, Any]:
    engine = WorkflowEngine(order_workflow(), base_prompt="B", runtime=FakeRuntime())  # type: ignore[arg-type]
    state = engine.new_state()
    await engine.begin(state)
    return engine, state


def test_parse_and_clean() -> None:
    assert _parse('Sure: {"exit": "x", "details": {}} done') == {"exit": "x", "details": {}}
    assert _parse("no json here") is None
    assert _clean({"a": "None", "b": " ", "c": "Ava", "d": 3, "e": None}) == {"c": "Ava", "d": 3}


async def test_check_picks_a_valid_exit_and_details() -> None:
    engine, state = await started()
    llm = ScriptedLLM(
        '{"exit": "step__caller_gave_the_order_number", "details": {"order_id": "A1"}}'
    )
    result = await check_step(llm, "m", engine, state, [("user", "Order A1 please")])
    assert result.function == "step__caller_gave_the_order_number"
    assert result.details == {"order_id": "A1"}
    prompt = llm.requests[0].messages[0].content
    assert "step__caller_gave_the_order_number: caller gave the order number" in prompt
    assert "order_id (string, required)" in prompt
    assert llm.requests[0].messages[1].content == "Caller: Order A1 please"


async def test_unknown_exit_or_garbage_means_no_exit() -> None:
    engine, state = await started()
    for answer in (
        '{"exit": "delete_everything", "details": {}}',
        "I think so",
        '{"exit": "none"}',
    ):
        result = await check_step(ScriptedLLM(answer), "m", engine, state, [("user", "hi")])
        assert result.function is None
