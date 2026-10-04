"""Workflow interpreter, shared by text conversations and voice calls.

The conversation is always in one Step node (or has ended). The model sees the
step instructions and one "transition function" per exit; calling one with the
details it collected moves the conversation on. Decision and Tool nodes run
immediately, without the model, until the next Step or an End node.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from app.agents.prompt import PLACEHOLDER
from app.providers.interfaces import ToolSpec
from app.tools.executor import argument_error
from app.tools.runtime import ToolRuntime
from app.workflows.graph import (
    Condition,
    DecisionNode,
    Edge,
    EndNode,
    KnowledgeNode,
    StepNode,
    ToolNode,
    Workflow,
)
from app.workflows.validation import MAX_AUTO_HOPS

MAX_TRACE = 200
TRANSITION_PREFIX = "step__"
# Knowledge lookup used by Knowledge nodes: (query, top_k) -> passages text.
KnowledgeLookup = Callable[[str, int], Awaitable[str]]
_SLUG = re.compile(r"[^a-z0-9]+")


@dataclass
class WorkflowState:
    node_id: str
    variables: dict[str, Any] = field(default_factory=dict)
    trace: list[dict[str, Any]] = field(default_factory=list)
    ended: bool = False

    def dump(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "variables": self.variables,
            "trace": self.trace[-MAX_TRACE:],
            "ended": self.ended,
        }

    @classmethod
    def load(cls, data: Mapping[str, Any]) -> WorkflowState:
        return cls(
            node_id=str(data.get("node_id", "")),
            variables=dict(data.get("variables") or {}),
            trace=list(data.get("trace") or []),
            ended=bool(data.get("ended", False)),
        )


@dataclass(frozen=True, slots=True)
class Transition:
    function: str
    edge: Edge


@dataclass(frozen=True, slots=True)
class StepResult:
    ok: bool
    message: str  # what the model reads as the function result
    entered: list[dict[str, Any]]
    ended: bool = False
    closing: str | None = None


def fill(text: str, variables: Mapping[str, Any]) -> str:
    def replace(match: re.Match[str]) -> str:
        value = variables.get(match.group(1))
        return "" if value is None else str(value)

    return PLACEHOLDER.sub(replace, text)


def render_argument(template: str, variables: Mapping[str, Any]) -> Any:
    """A value that is exactly one placeholder keeps the variable type."""
    match = PLACEHOLDER.fullmatch(template.strip())
    if match:
        return variables.get(match.group(1))
    return fill(template, variables)


def matches(condition: Condition, variables: Mapping[str, Any]) -> bool:
    value = variables.get(condition.variable)
    text = "" if value is None else str(value).strip().lower()
    expected = condition.value.strip().lower()
    if condition.operator == "exists":
        return text != ""
    if condition.operator == "not_exists":
        return text == ""
    if condition.operator == "equals":
        return text == expected
    if condition.operator == "not_equals":
        return text != expected
    if condition.operator == "contains":
        return expected in text
    try:
        number, limit = float(text), float(expected)
    except ValueError:
        return False
    return number > limit if condition.operator == "greater_than" else number < limit


def _json_type(kind: str) -> str:
    return {"number": "number", "boolean": "boolean"}.get(kind, "string")


class WorkflowEngine:
    def __init__(
        self,
        workflow: Workflow,
        *,
        base_prompt: str,
        runtime: ToolRuntime | None,
        variables: Mapping[str, Any] | None = None,
        knowledge: KnowledgeLookup | None = None,
    ) -> None:
        self.workflow = workflow
        self.base_prompt = base_prompt
        self.runtime = runtime
        self.knowledge = knowledge
        self.initial_variables = dict(variables or {})

    # --- State --------------------------------------------------------------

    def new_state(self) -> WorkflowState:
        start = self.workflow.start()
        return WorkflowState(
            node_id=start.id if start else "", variables=dict(self.initial_variables)
        )

    async def begin(self, state: WorkflowState) -> list[dict[str, Any]]:
        """Leaves Start: runs automatic nodes until the first Step (or End)."""
        exits = self.workflow.outgoing(state.node_id)
        if not exits:
            state.ended = True
            return []
        entered, _ended, _closing = await self._advance(state, exits[0].target)
        return entered

    def step(self, state: WorkflowState) -> StepNode | None:
        node = self.workflow.node(state.node_id)
        return node if isinstance(node, StepNode) and not state.ended else None

    def _record(self, state: WorkflowState, event: dict[str, Any]) -> None:
        state.trace.append({"at": round(time.time(), 3), **event})
        if len(state.trace) > MAX_TRACE:
            del state.trace[: len(state.trace) - MAX_TRACE]

    # --- What the model sees ---------------------------------------------------

    def transitions(self, state: WorkflowState) -> list[Transition]:
        step = self.step(state)
        if step is None:
            return []
        taken: set[str] = set(self.runtime.tools) if self.runtime else set()
        result: list[Transition] = []
        for edge in self.workflow.outgoing(step.id):
            base = _SLUG.sub("_", edge.label.lower()).strip("_")[:40] or "next"
            name = TRANSITION_PREFIX + base
            suffix = 2
            while name in taken:
                name = TRANSITION_PREFIX + base + "_" + str(suffix)
                suffix += 1
            taken.add(name)
            result.append(Transition(name, edge))
        return result

    def _transition_schema(self, step: StepNode) -> dict[str, Any]:
        properties = {
            f.name: {"type": _json_type(f.type), "description": f.description or f.name}
            for f in step.extract
        }
        required = [f.name for f in step.extract if f.required]
        schema: dict[str, Any] = {"type": "object", "properties": properties}
        if required:
            schema["required"] = required
        return schema

    def tool_specs(self, state: WorkflowState) -> tuple[ToolSpec, ...]:
        step = self.step(state)
        if step is None:
            return ()
        schema = self._transition_schema(step)
        specs = [
            ToolSpec(t.function, "Call when: " + t.edge.label, schema)
            for t in self.transitions(state)
        ]
        if self.runtime:
            allowed = set(step.tools)
            specs += [
                s for s in self.runtime.specs if self.runtime.tools[s.name].tool_id in allowed
            ]
        return tuple(specs)

    def allows_tool(self, state: WorkflowState, name: str) -> bool:
        return any(spec.name == name for spec in self.tool_specs(state))

    def is_transition(self, state: WorkflowState, name: str) -> bool:
        return any(t.function == name for t in self.transitions(state))

    def system_prompt(self, state: WorkflowState) -> str:
        step = self.step(state)
        if step is None:
            return self.base_prompt
        known = [
            "- " + k + ": " + str(v)
            for k, v in state.variables.items()
            if k not in self.initial_variables and v not in (None, "")
        ]
        exits = ["- " + t.function + ": " + t.edge.label for t in self.transitions(state)]
        needed = [f.name for f in step.extract if f.required]
        finishing = (
            "## Finishing this step\n"
            "As soon as one of these situations applies, call its function right away, in the "
            "same reply, passing the details you collected. Do not handle the request yourself "
            "in this step. If something required is missing, ask for it first. Never mention "
            "steps or functions to the caller.\n" + "\n".join(exits)
        )
        if needed:
            finishing += "\nRequired before moving on: " + ", ".join(needed) + "."
        parts = [
            self.base_prompt,
            "## Current step: "
            + (step.name or "Step")
            + "\n"
            + fill(step.instructions, state.variables),
            "## Details collected so far\n" + ("\n".join(known) if known else "None yet."),
            finishing,
        ]
        return "\n\n".join(parts)

    # --- Moving on -------------------------------------------------------------

    async def transition(
        self, state: WorkflowState, function: str, arguments: Mapping[str, Any]
    ) -> StepResult:
        step = self.step(state)
        chosen = next((t for t in self.transitions(state) if t.function == function), None)
        if step is None or chosen is None:
            return StepResult(False, "That step exit is not available now.", [])
        problem = argument_error(self._transition_schema(step), arguments)
        if problem is not None:
            return StepResult(
                False,
                "Not done yet: "
                + problem
                + ". Ask the caller for what is missing, then call "
                + function
                + " again.",
                [],
            )
        for detail in step.extract:
            if detail.name in arguments:
                state.variables[detail.name] = arguments[detail.name]
        self._record(
            state,
            {
                "event": "exit",
                "node_id": step.id,
                "edge_id": chosen.edge.id,
                "label": chosen.edge.label,
            },
        )
        entered, ended, closing = await self._advance(state, chosen.edge.target)
        if ended:
            return StepResult(True, "The conversation is complete.", entered, True, closing)
        return StepResult(
            True,
            "Moved to the next step. Continue the conversation following the new instructions.",
            entered,
        )

    async def _advance(
        self, state: WorkflowState, target: str
    ) -> tuple[list[dict[str, Any]], bool, str | None]:
        entered: list[dict[str, Any]] = []
        for _ in range(MAX_AUTO_HOPS + 1):
            node = self.workflow.node(target)
            if node is None:
                state.ended = True
                self._record(state, {"event": "error", "message": "missing node " + target})
                return entered, True, None
            info = {"node_id": node.id, "name": node.name or node.type, "type": node.type}
            entered.append(info)
            self._record(state, {"event": "enter", **info})
            state.node_id = node.id
            if isinstance(node, StepNode):
                return entered, False, None
            if isinstance(node, EndNode):
                state.ended = True
                closing = fill(node.message, state.variables).strip() or None
                return entered, True, closing
            if isinstance(node, DecisionNode):
                edge = self._decide(node, state)
                if edge is None:
                    state.ended = True
                    return entered, True, None
                target = edge.target
                continue
            if isinstance(node, KnowledgeNode):
                query = fill(node.query, state.variables).strip()
                passages = (
                    await self.knowledge(query, node.top_k) if self.knowledge and query else ""
                )
                state.variables[node.result_variable] = passages
                self._record(
                    state,
                    {
                        "event": "knowledge",
                        "node_id": node.id,
                        "query": query[:200],
                        "found": bool(passages),
                    },
                )
                exits = self.workflow.outgoing(node.id)
                if not exits:
                    state.ended = True
                    return entered, True, None
                target = exits[0].target
                continue
            if isinstance(node, ToolNode):
                target_edge = await self._run_tool(node, state)
                if target_edge is None:
                    state.ended = True
                    return entered, True, None
                target = target_edge.target
                continue
            state.ended = True
            return entered, True, None
        state.ended = True
        self._record(state, {"event": "error", "message": "too many automatic steps"})
        return entered, True, None

    def _decide(self, node: DecisionNode, state: WorkflowState) -> Edge | None:
        exits = self.workflow.outgoing(node.id)
        chosen = next(
            (e for e in exits if e.condition is not None and matches(e.condition, state.variables)),
            None,
        ) or next((e for e in exits if e.condition is None), None)
        self._record(
            state,
            {
                "event": "decision",
                "node_id": node.id,
                "edge_id": chosen.id if chosen else None,
                "matched": chosen.condition.model_dump()
                if chosen and chosen.condition
                else "otherwise",
            },
        )
        return chosen

    async def _run_tool(self, node: ToolNode, state: WorkflowState) -> Edge | None:
        arguments = {k: render_argument(v, state.variables) for k, v in node.arguments.items()}
        if self.runtime is None or node.function not in self.runtime.tools:
            ok, content, status, duration = False, "The tool is not available.", "not_found", 0
        else:
            result = await self.runtime.execute(node.function, arguments)
            ok = result.outcome.ok
            content, status, duration = (
                result.outcome.content,
                result.outcome.status.value,
                result.duration_ms,
            )
        try:
            state.variables[node.result_variable] = json.loads(content)
        except ValueError:
            state.variables[node.result_variable] = content
        self._record(
            state,
            {
                "event": "tool",
                "node_id": node.id,
                "function": node.function,
                "status": status,
                "duration_ms": duration,
            },
        )
        exits = self.workflow.outgoing(node.id)
        wanted = "success" if ok else "error"
        return (
            next((e for e in exits if e.outcome == wanted), None)
            or next((e for e in exits if e.outcome is None), None)
            or next((e for e in exits if e.outcome == "success"), None)
        )
