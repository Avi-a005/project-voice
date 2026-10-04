"""Semantic checks for a workflow graph.

Errors block publishing and starting conversations; warnings are advice shown in
the editor. The same function backs the editor (live), publishing and runtime.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from app.agents.config import BUILTIN_VARIABLES
from app.workflows.graph import (
    DecisionNode,
    EndNode,
    KnowledgeNode,
    StartNode,
    StepNode,
    ToolNode,
    Workflow,
)

MAX_AUTO_HOPS = 20  # decision/tool nodes passed in a row before a step must follow


@dataclass(frozen=True, slots=True)
class Issue:
    level: Literal["error", "warning"]
    message: str
    node_id: str | None = None
    edge_id: str | None = None


def declared_variables(workflow: Workflow, agent_variables: set[str]) -> set[str]:
    names = set(agent_variables) | set(BUILTIN_VARIABLES)
    for node in workflow.nodes:
        if isinstance(node, StepNode):
            names |= {f.name for f in node.extract}
        elif isinstance(node, (ToolNode, KnowledgeNode)):
            names.add(node.result_variable)
    return names


def _auto_cycle(workflow: Workflow) -> str | None:
    """A loop made only of decision/tool nodes would never wait for the caller."""
    auto = {n.id for n in workflow.nodes if isinstance(n, (DecisionNode, ToolNode, KnowledgeNode))}
    graph = {a: [e.target for e in workflow.outgoing(a) if e.target in auto] for a in auto}
    state: dict[str, int] = {}

    def visit(node: str) -> str | None:
        state[node] = 1
        for nxt in graph[node]:
            if state.get(nxt) == 1:
                return nxt
            if nxt not in state:
                found = visit(nxt)
                if found:
                    return found
        state[node] = 2
        return None

    for node in auto:
        if node not in state:
            found = visit(node)
            if found:
                return found
    return None


def validate_workflow(
    workflow: Workflow,
    *,
    agent_tools: set[uuid.UUID],
    tool_functions: Mapping[uuid.UUID, set[str]],
    agent_variables: set[str],
    has_knowledge: bool = False,
) -> list[Issue]:
    issues: list[Issue] = []

    def error(message: str, node: str | None = None, edge: str | None = None) -> None:
        issues.append(Issue("error", message, node, edge))

    def warning(message: str, node: str | None = None, edge: str | None = None) -> None:
        issues.append(Issue("warning", message, node, edge))

    ids = [n.id for n in workflow.nodes]
    if len(ids) != len(set(ids)):
        error("Node ids must be unique")
    edge_ids = [e.id for e in workflow.edges]
    if len(edge_ids) != len(set(edge_ids)):
        error("Edge ids must be unique")
    starts = [n for n in workflow.nodes if isinstance(n, StartNode)]
    if len(starts) != 1:
        error("A workflow needs exactly one Start node")
    if not any(isinstance(n, EndNode) for n in workflow.nodes):
        warning("Add an End node so conversations can finish")
    known = set(ids)
    for edge in workflow.edges:
        if edge.source not in known or edge.target not in known:
            error("Connection points to a missing node", edge=edge.id)
            continue
        target = workflow.node(edge.target)
        if isinstance(target, StartNode):
            error("Nothing can lead back to Start", edge=edge.id)
    variables = declared_variables(workflow, agent_variables)

    for node in workflow.nodes:
        exits = [e for e in workflow.outgoing(node.id) if e.target in known]
        label = node.name or node.type
        if isinstance(node, StartNode):
            if len(exits) != 1:
                error("Start must connect to exactly one node", node.id)
        elif isinstance(node, StepNode):
            if not node.instructions:
                error("Step " + label + " needs instructions", node.id)
            if not exits:
                error("Step " + label + " needs at least one exit", node.id)
            labels = [e.label.lower() for e in exits]
            for edge in exits:
                if not edge.label:
                    error("Describe when to leave " + label + " by this exit", edge=edge.id)
            if len(set(labels)) != len(labels):
                error("Exits of " + label + " need different descriptions", node.id)
            names = [f.name for f in node.extract]
            if len(names) != len(set(names)):
                error("Details collected in " + label + " need unique names", node.id)
            for tool_id in node.tools:
                if tool_id not in agent_tools:
                    error("Step " + label + " uses a tool the agent does not have", node.id)
        elif isinstance(node, DecisionNode):
            defaults = [e for e in exits if e.condition is None]
            if len(defaults) != 1:
                error("Decision " + label + " needs exactly one 'otherwise' exit", node.id)
            for edge in exits:
                if edge.condition and edge.condition.variable not in variables:
                    warning(
                        "Decision "
                        + label
                        + " checks an unknown variable "
                        + edge.condition.variable,
                        edge=edge.id,
                    )
        elif isinstance(node, ToolNode):
            if node.tool_id is None or node.tool_id not in agent_tools:
                error("Tool node " + label + " needs a tool the agent has", node.id)
            elif node.function not in tool_functions.get(node.tool_id, set()):
                error("Tool node " + label + " needs a valid function", node.id)
            outcomes = [e.outcome for e in exits]
            if not exits or ("success" not in outcomes and None not in outcomes):
                error("Tool node " + label + " needs a success exit", node.id)
        elif isinstance(node, KnowledgeNode):
            if not has_knowledge:
                error("Knowledge node " + label + " needs knowledge bases on the agent", node.id)
            if not node.query:
                error("Knowledge node " + label + " needs a query", node.id)
            if len(exits) != 1:
                error("Knowledge node " + label + " needs exactly one exit", node.id)
        elif isinstance(node, EndNode) and exits:
            error("End nodes cannot have exits", node.id)

    cycle = _auto_cycle(workflow)
    if cycle:
        error("Automatic nodes form a loop without a conversation step", cycle)

    start = starts[0] if len(starts) == 1 else None
    if start is not None:
        reached = {start.id}
        frontier = [start.id]
        while frontier:
            current = frontier.pop()
            for edge in workflow.outgoing(current):
                if edge.target not in reached and edge.target in known:
                    reached.add(edge.target)
                    frontier.append(edge.target)
        for node in workflow.nodes:
            if node.id not in reached:
                warning((node.name or node.type) + " cannot be reached from Start", node.id)
    return issues


def has_errors(issues: list[Issue]) -> bool:
    return any(i.level == "error" for i in issues)
