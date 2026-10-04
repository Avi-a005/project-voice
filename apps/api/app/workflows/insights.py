"""How conversations moved through an agent's workflow (the execution inspector).

Each conversation keeps its own trace (enter, exit, decision, tool, knowledge,
error events). This adds them up over recent conversations: how often each step
was reached, which exits were taken, where conversations ended or stopped.
"""

from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Conversation

MAX_CONVERSATIONS = 2000


@dataclass(slots=True)
class NodeStats:
    reached: int = 0  # conversations that entered the step (once each)
    entries: int = 0  # every entry, including returning to a step
    stopped_here: int = 0  # conversations still (or last) at this step, not ended
    ended_here: int = 0  # conversations that finished at this End step
    errors: int = 0
    tool_failures: int = 0


@dataclass(slots=True)
class Insights:
    conversations: int = 0
    ended: int = 0
    nodes: dict[str, NodeStats] = field(default_factory=dict)
    edges: Counter[str] = field(default_factory=Counter)
    errors: Counter[str] = field(default_factory=Counter)

    def node(self, node_id: str) -> NodeStats:
        return self.nodes.setdefault(node_id, NodeStats())


def add_trace(insights: Insights, state: dict[str, Any]) -> None:
    insights.conversations += 1
    seen: set[str] = set()
    for event in state.get("trace") or []:
        kind = event.get("event")
        node_id = str(event.get("node_id") or "")
        if kind == "enter" and node_id:
            stats = insights.node(node_id)
            stats.entries += 1
            if node_id not in seen:
                stats.reached += 1
                seen.add(node_id)
        elif kind in ("exit", "decision") and event.get("edge_id"):
            insights.edges[str(event["edge_id"])] += 1
        elif kind == "tool" and node_id and event.get("status") not in (None, "ok"):
            insights.node(node_id).tool_failures += 1
        elif kind == "error":
            insights.errors[str(event.get("message") or "error")[:200]] += 1
            if node_id:
                insights.node(node_id).errors += 1
    last = str(state.get("node_id") or "")
    if not last:
        return
    if state.get("ended"):
        insights.ended += 1
        insights.node(last).ended_here += 1
    else:
        insights.node(last).stopped_here += 1


async def workflow_insights(
    db: AsyncSession, agent_id: uuid.UUID, days: int, version: int | None = None
) -> Insights:
    since = datetime.now(UTC) - timedelta(days=days)
    query = (
        select(Conversation.workflow_state)
        .where(
            Conversation.agent_id == agent_id,
            Conversation.created_at >= since,
            Conversation.workflow_state.is_not(None),
        )
        .order_by(Conversation.created_at.desc())
        .limit(MAX_CONVERSATIONS)
    )
    if version is not None:
        query = query.where(Conversation.agent_version == version)
    insights = Insights()
    for state in await db.scalars(query):
        if isinstance(state, dict):
            add_trace(insights, state)
    return insights
