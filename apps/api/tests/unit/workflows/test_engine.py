from typing import Any

from app.workflows.engine import WorkflowEngine, WorkflowState, matches, render_argument
from app.workflows.graph import Condition
from tests.unit.workflows.helpers import FakeRuntime, order_workflow


def engine(runtime: FakeRuntime) -> WorkflowEngine:
    return WorkflowEngine(
        order_workflow(),
        base_prompt="BASE",
        runtime=runtime,  # type: ignore[arg-type]
        variables={"business_name": "Glow"},
    )


async def started(e: WorkflowEngine) -> WorkflowState:
    state = e.new_state()
    entered = await e.begin(state)
    assert [n["node_id"] for n in entered] == ["ask"]
    return state


async def test_step_prompt_and_functions() -> None:
    e = engine(FakeRuntime())
    state = await started(e)
    prompt = e.system_prompt(state)
    assert prompt.startswith("BASE")
    assert "## Current step: Ask for the order" in prompt
    assert "step__caller_gave_the_order_number: caller gave the order number" in prompt
    specs = {s.name: s for s in e.tool_specs(state)}
    assert set(specs) == {"step__caller_gave_the_order_number", "lookup_order"}
    assert specs["step__caller_gave_the_order_number"].parameters["required"] == ["order_id"]
    assert e.allows_tool(state, "lookup_order")
    assert not e.allows_tool(state, "delete_everything")


async def test_missing_details_keep_the_step() -> None:
    e = engine(FakeRuntime())
    state = await started(e)
    result = await e.transition(state, "step__caller_gave_the_order_number", {})
    assert not result.ok
    assert "order_id" in result.message
    assert state.node_id == "ask"


async def test_exit_runs_tool_and_decision_to_the_end() -> None:
    runtime = FakeRuntime()
    e = engine(runtime)
    state = await started(e)
    result = await e.transition(state, "step__caller_gave_the_order_number", {"order_id": "A1"})
    assert result.ok
    assert result.ended
    assert result.closing == "Order A1 has shipped. Bye!"
    assert [n["node_id"] for n in result.entered] == ["lookup", "check", "happy"]
    assert runtime.calls == [("lookup_order", {"order_id": "A1"})]
    assert state.variables["order"] == {"status": "shipped"}
    events = [t["event"] for t in state.trace]
    assert events == ["enter", "exit", "enter", "tool", "enter", "decision", "enter"]
    assert e.tool_specs(state) == ()


async def test_tool_error_follows_the_error_exit() -> None:
    e = engine(FakeRuntime())
    state = await started(e)
    result = await e.transition(state, "step__caller_gave_the_order_number", {"order_id": "Z9"})
    assert result.ok
    assert not result.ended
    assert state.node_id == "ask"
    assert state.variables["order"] == "not found"


async def test_state_round_trips() -> None:
    e = engine(FakeRuntime())
    state = await started(e)
    copy = WorkflowState.load(state.dump())
    assert copy.node_id == "ask"
    assert copy.variables == {"business_name": "Glow"}


def test_conditions_and_argument_templates() -> None:
    values: dict[str, Any] = {"n": 5, "name": "Ava Smith", "empty": ""}
    assert matches(Condition(variable="n", operator="greater_than", value="3"), values)
    assert not matches(Condition(variable="n", operator="less_than", value="3"), values)
    assert matches(Condition(variable="name", operator="contains", value="smith"), values)
    assert matches(Condition(variable="empty", operator="not_exists"), values)
    assert not matches(Condition(variable="name", operator="greater_than", value="1"), values)
    assert render_argument("{{n}}", values) == 5
    assert render_argument("id-{{n}}", values) == "id-5"
