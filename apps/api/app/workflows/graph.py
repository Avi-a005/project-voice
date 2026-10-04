"""Workflow graph schema.

Structural limits are enforced when the agent configuration is saved, so a
half-finished graph can still be saved as a draft. Semantic problems (missing
exits, unknown tools, loops without a conversation step) are reported by
`app.workflows.validation` and block publishing and starting conversations.
"""

from __future__ import annotations

import re
import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

NODE_ID = r"^[A-Za-z0-9_-]{1,40}$"
VARIABLE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Position(_Strict):
    x: float = 0
    y: float = 0


class ExtractField(_Strict):
    """A detail the agent collects in a step; it becomes a workflow variable."""

    name: str = Field(pattern=VARIABLE.pattern)
    type: Literal["string", "number", "boolean"] = "string"
    description: str = Field(default="", max_length=300)
    required: bool = True


class _Node(_Strict):
    id: str = Field(pattern=NODE_ID)
    name: str = Field(default="", max_length=80)
    position: Position = Field(default_factory=Position)


class StartNode(_Node):
    type: Literal["start"] = "start"


class StepNode(_Node):
    """A conversation step: the agent talks with the caller until a transition fits."""

    type: Literal["step"] = "step"
    instructions: str = Field(default="", max_length=4000)
    extract: list[ExtractField] = Field(default_factory=list, max_length=10)
    # Agent tools (ids) the model may call while in this step.
    tools: list[uuid.UUID] = Field(default_factory=list, max_length=20)


class DecisionNode(_Node):
    """Routes on variables without speaking; the first matching edge wins."""

    type: Literal["decision"] = "decision"


class ToolNode(_Node):
    """Calls one tool function without asking the model, stores the result."""

    type: Literal["tool"] = "tool"
    tool_id: uuid.UUID | None = None
    function: str = Field(default="", max_length=64)
    # Argument values may use {{variable}} placeholders.
    arguments: dict[str, str] = Field(default_factory=dict, max_length=20)
    result_variable: str = Field(default="tool_result", pattern=VARIABLE.pattern)


class KnowledgeNode(_Node):
    """Searches the agent knowledge bases without asking the model and stores the
    passages in a variable for later steps."""

    type: Literal["knowledge"] = "knowledge"
    # What to look up; may use {{variable}} placeholders.
    query: str = Field(default="", max_length=500)
    top_k: int = Field(default=3, ge=1, le=10)
    result_variable: str = Field(default="knowledge", pattern=VARIABLE.pattern)


class EndNode(_Node):
    """Says the closing line (optional) and ends the conversation."""

    type: Literal["end"] = "end"
    message: str = Field(default="", max_length=1000)


Node = Annotated[
    StartNode | StepNode | DecisionNode | ToolNode | KnowledgeNode | EndNode,
    Field(discriminator="type"),
]

Operator = Literal[
    "equals", "not_equals", "contains", "exists", "not_exists", "greater_than", "less_than"
]


class Condition(_Strict):
    variable: str = Field(pattern=VARIABLE.pattern)
    operator: Operator = "equals"
    value: str = Field(default="", max_length=200)


class Edge(_Strict):
    id: str = Field(pattern=NODE_ID)
    source: str = Field(pattern=NODE_ID)
    target: str = Field(pattern=NODE_ID)
    # Step exits: when to take this edge, in plain words (the model reads it).
    label: str = Field(default="", max_length=200)
    # Decision exits: the rule; None means "otherwise".
    condition: Condition | None = None
    # Tool exits: which outcome; None means "always".
    outcome: Literal["success", "error"] | None = None


class Workflow(_Strict):
    enabled: bool = False
    # Ask the model, before each reply, whether the caller satisfied a step exit
    # (reliable with small models; one extra short call per turn).
    check_steps: bool = True
    nodes: list[Node] = Field(default_factory=list, max_length=60)
    edges: list[Edge] = Field(default_factory=list, max_length=150)

    def node(
        self, node_id: str
    ) -> StartNode | StepNode | DecisionNode | ToolNode | KnowledgeNode | EndNode | None:
        return next((n for n in self.nodes if n.id == node_id), None)

    def outgoing(self, node_id: str) -> list[Edge]:
        return [e for e in self.edges if e.source == node_id]

    def start(self) -> StartNode | None:
        return next((n for n in self.nodes if isinstance(n, StartNode)), None)
