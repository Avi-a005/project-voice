from app.workflows.graph import Workflow
from app.workflows.validation import has_errors, validate_workflow
from tests.unit.workflows.helpers import TOOL_ID, order_workflow


def check(workflow: Workflow, tools: bool = True) -> list[str]:
    issues = validate_workflow(
        workflow,
        agent_tools={TOOL_ID} if tools else set(),
        tool_functions={TOOL_ID: {"lookup_order"}} if tools else {},
        agent_variables=set(),
    )
    return [i.level + ": " + i.message for i in issues]


def test_valid_workflow_has_no_issues() -> None:
    assert check(order_workflow()) == []


def test_missing_tools_and_structure_are_errors() -> None:
    issues = check(order_workflow(), tools=False)
    assert "error: Step Ask for the order uses a tool the agent does not have" in issues
    assert "error: Tool node Look up needs a tool the agent has" in issues

    workflow = order_workflow()
    workflow.edges = [e for e in workflow.edges if e.id not in ("e1", "e5")]
    messages = check(workflow)
    assert "error: Step Ask for the order needs at least one exit" in messages
    assert "error: Decision Shipped? needs exactly one 'otherwise' exit" in messages
    assert any("cannot be reached" in m for m in messages)


def test_loops_without_a_step_are_rejected() -> None:
    workflow = order_workflow()
    data = workflow.model_dump(mode="json")
    data["edges"] = [e for e in data["edges"] if e["id"] != "e3"]
    data["edges"].append({"id": "loop", "source": "lookup", "target": "check", "outcome": "error"})
    data["edges"] = [e for e in data["edges"] if e["id"] != "e5"]
    data["edges"].append({"id": "back", "source": "check", "target": "lookup"})
    issues = check(Workflow.model_validate(data))
    assert "error: Automatic nodes form a loop without a conversation step" in issues
    assert has_errors(
        validate_workflow(
            Workflow.model_validate(data),
            agent_tools={TOOL_ID},
            tool_functions={TOOL_ID: {"lookup_order"}},
            agent_variables=set(),
        )
    )


def test_unlabelled_exits_and_end_exits() -> None:
    data = order_workflow().model_dump(mode="json")
    data["edges"][1]["label"] = ""
    data["edges"].append({"id": "bad", "source": "happy", "target": "ask"})
    issues = check(Workflow.model_validate(data))
    assert "error: Describe when to leave Ask for the order by this exit" in issues
    assert "error: End nodes cannot have exits" in issues
