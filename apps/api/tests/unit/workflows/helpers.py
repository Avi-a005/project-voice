import uuid
from dataclasses import dataclass, field
from typing import Any

from app.providers.interfaces import ToolSpec
from app.tools.executor import ToolOutcome, ToolStatus
from app.workflows.graph import Workflow

TOOL_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")


@dataclass
class FakeBound:
    tool_id: uuid.UUID


@dataclass
class FakeResult:
    function: str
    outcome: ToolOutcome
    duration_ms: int = 12
    execution_id: None = None


@dataclass
class FakeRuntime:
    """Just enough of ToolRuntime for the engine: lookup_order answers from `orders`."""

    orders: dict[str, str] = field(default_factory=lambda: {"A1": '{"status":"shipped"}'})
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)

    @property
    def tools(self) -> dict[str, FakeBound]:
        return {"lookup_order": FakeBound(TOOL_ID)}

    @property
    def specs(self) -> tuple[ToolSpec, ...]:
        return (ToolSpec("lookup_order", "Look up an order", {"type": "object", "properties": {}}),)

    async def execute(
        self, function: str, arguments: dict[str, Any], raw: str | None = None
    ) -> FakeResult:
        self.calls.append((function, dict(arguments)))
        found = self.orders.get(str(arguments.get("order_id")))
        if found is None:
            return FakeResult(function, ToolOutcome(ToolStatus.ERROR, "not found", http_status=404))
        return FakeResult(function, ToolOutcome(ToolStatus.OK, found))


def order_workflow() -> Workflow:
    """start -> ask (order_id) -> lookup tool -> decision on status -> happy end / sad end;
    tool errors go back to ask."""
    return Workflow.model_validate(
        {
            "enabled": True,
            "nodes": [
                {"id": "start", "type": "start"},
                {
                    "id": "ask",
                    "type": "step",
                    "name": "Ask for the order",
                    "instructions": "Ask for the order number.",
                    "extract": [{"name": "order_id", "description": "Order number"}],
                    "tools": [str(TOOL_ID)],
                },
                {
                    "id": "lookup",
                    "type": "tool",
                    "name": "Look up",
                    "tool_id": str(TOOL_ID),
                    "function": "lookup_order",
                    "arguments": {"order_id": "{{order_id}}"},
                    "result_variable": "order",
                },
                {"id": "check", "type": "decision", "name": "Shipped?"},
                {
                    "id": "happy",
                    "type": "end",
                    "name": "Shipped",
                    "message": "Order {{order_id}} has shipped. Bye!",
                },
                {"id": "sad", "type": "end", "name": "Other", "message": "Someone will call you."},
            ],
            "edges": [
                {"id": "e0", "source": "start", "target": "ask"},
                {
                    "id": "e1",
                    "source": "ask",
                    "target": "lookup",
                    "label": "caller gave the order number",
                },
                {"id": "e2", "source": "lookup", "target": "check", "outcome": "success"},
                {"id": "e3", "source": "lookup", "target": "ask", "outcome": "error"},
                {
                    "id": "e4",
                    "source": "check",
                    "target": "happy",
                    "condition": {"variable": "order", "operator": "contains", "value": "shipped"},
                },
                {"id": "e5", "source": "check", "target": "sad"},
            ],
        }
    )
