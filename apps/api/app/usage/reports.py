"""Workspace analytics: activity, latency, calls, tools, usage and cost.

Everything is computed from the system of record (conversations, messages,
phone calls, tool traces and usage events), so reports always match what
happened and need no separate pipeline. Days are bucketed in the viewer's
time zone.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Float, Select, case, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.models import (
    Agent,
    Conversation,
    ConversationMessage,
    PhoneCall,
    ProviderCredential,
    ToolExecution,
    UsageEvent,
)
from app.usage.pricing import CURRENCY, Quantities, cost


@dataclass(frozen=True, slots=True)
class Window:
    start: datetime
    end: datetime
    timezone: str

    @classmethod
    def last_days(cls, days: int, timezone: str, now: datetime | None = None) -> Window:
        zone = ZoneInfo(timezone)
        local_now = (now or datetime.now(UTC)).astimezone(zone)
        first = (local_now - timedelta(days=days - 1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        return cls(first.astimezone(UTC), local_now.astimezone(UTC), timezone)

    def days(self) -> list[date]:
        zone = ZoneInfo(self.timezone)
        first = self.start.astimezone(zone).date()
        last = self.end.astimezone(zone).date()
        return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def _num(column: Any, key: str) -> ColumnElement[Any]:
    return cast(column[key].astext, Float)


def _pct(expr: ColumnElement[Any], q: float) -> Any:
    return func.percentile_cont(q).within_group(expr)


def _round(value: Any) -> int | None:
    return None if value is None else round(float(value))


@dataclass
class _Cost:
    total: float = 0.0
    unpriced: set[str] = field(default_factory=set)


class AnalyticsReport:
    def __init__(
        self, db: AsyncSession, workspace_id: uuid.UUID, window: Window, agent_id: uuid.UUID | None
    ) -> None:
        self.db = db
        self.workspace_id = workspace_id
        self.window = window
        self.agent_id = agent_id

    def _day(self, column: Any) -> ColumnElement[Any]:
        return func.date(func.timezone(self.window.timezone, column))

    def _conversations(self) -> list[ColumnElement[bool]]:
        clauses = [
            Conversation.workspace_id == self.workspace_id,
            Conversation.created_at >= self.window.start,
            Conversation.created_at <= self.window.end,
        ]
        if self.agent_id is not None:
            clauses.append(Conversation.agent_id == self.agent_id)
        return clauses

    async def build(self) -> dict[str, Any]:
        usage, daily_cost, cost_total, agent_cost = await self._usage()
        activity = await self._activity(daily_cost)
        return {
            "window": {
                "start": self.window.start,
                "end": self.window.end,
                "timezone": self.window.timezone,
            },
            "currency": CURRENCY,
            "conversations": activity["totals"],
            "daily": activity["daily"],
            "voice": await self._voice(),
            "chat": await self._chat(),
            "calls": await self._calls(),
            "tools": await self._tools(),
            "usage": usage,
            "cost": {"total": cost_total.total, "unpriced": sorted(cost_total.unpriced)},
            "agents": await self._agents(agent_cost),
        }

    async def _activity(self, daily_cost: dict[date, _Cost]) -> dict[str, Any]:
        day = self._day(Conversation.created_at)
        rows = await self.db.execute(
            select(day, Conversation.channel, func.count())
            .where(*self._conversations())
            .group_by(day, Conversation.channel)
        )
        per_day: dict[date, dict[str, int]] = defaultdict(dict)
        totals: dict[str, int] = defaultdict(int)
        for bucket, channel, count in rows:
            per_day[bucket][channel] = int(count)
            totals[channel] += int(count)
        daily = []
        for bucket in self.window.days():
            spend = daily_cost.get(bucket)
            daily.append(
                {
                    "date": bucket.isoformat(),
                    "conversations": per_day.get(bucket, {}),
                    "cost": round(spend.total, 6) if spend else 0.0,
                }
            )
        return {
            "totals": {"total": sum(totals.values()), "by_channel": dict(totals)},
            "daily": daily,
        }

    def _replies(self, voice: bool) -> Select[Any]:
        metrics = ConversationMessage.metrics
        kind = metrics["kind"].astext
        return (
            select()
            .select_from(ConversationMessage)
            .join(Conversation, Conversation.id == ConversationMessage.conversation_id)
            .where(
                *self._conversations(),
                ConversationMessage.role == "assistant",
                kind == "voice" if voice else func.coalesce(kind, "") == "",
            )
        )

    async def _voice(self) -> dict[str, Any]:
        m = ConversationMessage.metrics
        v2v, llm, stt, tts = (
            _num(m, "voice_to_voice_ms"),
            _num(m, "llm_ms"),
            _num(m, "stt_ms"),
            _num(m, "tts_ms"),
        )
        interrupted = case((m["interrupted"].astext == "true", 1), else_=0)
        query = self._replies(True).add_columns(
            func.count(),
            _pct(v2v, 0.5),
            _pct(v2v, 0.95),
            _pct(llm, 0.5),
            _pct(stt, 0.5),
            _pct(tts, 0.5),
            func.sum(interrupted),
        )
        row = (await self.db.execute(query)).one()
        replies = int(row[0] or 0)
        return {
            "replies": replies,
            "voice_to_voice_p50_ms": _round(row[1]),
            "voice_to_voice_p95_ms": _round(row[2]),
            "llm_p50_ms": _round(row[3]),
            "stt_p50_ms": _round(row[4]),
            "tts_p50_ms": _round(row[5]),
            "interrupted_rate": (int(row[6] or 0) / replies) if replies else None,
        }

    async def _chat(self) -> dict[str, Any]:
        m = ConversationMessage.metrics
        ttft = _num(m, "ttft_ms")
        failed = case((m["error"].isnot(None), 1), else_=0)
        query = self._replies(False).add_columns(
            func.count(),
            _pct(ttft, 0.5),
            _pct(ttft, 0.95),
            func.sum(failed),
        )
        row = (await self.db.execute(query)).one()
        return {
            "replies": int(row[0] or 0),
            "first_word_p50_ms": _round(row[1]),
            "first_word_p95_ms": _round(row[2]),
            "errors": int(row[3] or 0),
        }

    async def _calls(self) -> dict[str, Any]:
        clauses = [
            PhoneCall.workspace_id == self.workspace_id,
            PhoneCall.created_at >= self.window.start,
            PhoneCall.created_at <= self.window.end,
        ]
        if self.agent_id is not None:
            clauses.append(PhoneCall.agent_id == self.agent_id)
        answered = case((PhoneCall.answered_at.isnot(None), 1), else_=0)
        row = (
            await self.db.execute(
                select(
                    func.count(),
                    func.sum(case((PhoneCall.direction == "inbound", 1), else_=0)),
                    func.sum(answered),
                    func.coalesce(func.sum(PhoneCall.duration_seconds), 0),
                    func.avg(PhoneCall.duration_seconds),
                ).where(*clauses)
            )
        ).one()
        statuses = await self.db.execute(
            select(PhoneCall.status, func.count()).where(*clauses).group_by(PhoneCall.status)
        )
        total = int(row[0] or 0)
        return {
            "total": total,
            "inbound": int(row[1] or 0),
            "outbound": total - int(row[1] or 0),
            "answered": int(row[2] or 0),
            "answer_rate": (int(row[2] or 0) / total) if total else None,
            "minutes": round(float(row[3] or 0) / 60, 2),
            "average_seconds": _round(row[4]),
            "by_status": {status: int(count) for status, count in statuses},
        }

    async def _tools(self) -> dict[str, Any]:
        clauses = [
            ToolExecution.workspace_id == self.workspace_id,
            ToolExecution.created_at >= self.window.start,
            ToolExecution.created_at <= self.window.end,
            ToolExecution.source != "test",
        ]
        if self.agent_id is not None:
            clauses.append(
                ToolExecution.conversation_id.in_(
                    select(Conversation.id).where(Conversation.agent_id == self.agent_id)
                )
            )
        failed = func.sum(case((ToolExecution.status != "ok", 1), else_=0))
        rows = await self.db.execute(
            select(
                ToolExecution.function_name,
                func.count(),
                failed,
                _pct(cast(ToolExecution.duration_ms, Float), 0.5),
                _pct(cast(ToolExecution.duration_ms, Float), 0.95),
            )
            .where(*clauses)
            .group_by(ToolExecution.function_name)
            .order_by(func.count().desc())
        )
        functions = [
            {
                "name": name,
                "calls": int(count),
                "errors": int(errors or 0),
                "p50_ms": _round(p50),
                "p95_ms": _round(p95),
            }
            for name, count, errors, p50, p95 in rows
        ]
        calls = sum(f["calls"] for f in functions)
        errors = sum(f["errors"] for f in functions)
        return {
            "calls": calls,
            "errors": errors,
            "error_rate": (errors / calls) if calls else None,
            "functions": functions[:10],
        }

    async def _usage(
        self,
    ) -> tuple[list[dict[str, Any]], dict[date, _Cost], _Cost, dict[uuid.UUID, _Cost]]:
        clauses = [
            UsageEvent.workspace_id == self.workspace_id,
            UsageEvent.created_at >= self.window.start,
            UsageEvent.created_at <= self.window.end,
        ]
        if self.agent_id is not None:
            clauses.append(UsageEvent.agent_id == self.agent_id)
        day = self._day(UsageEvent.created_at)
        rows = await self.db.execute(
            select(
                day,
                UsageEvent.agent_id,
                UsageEvent.credential_id,
                UsageEvent.provider,
                UsageEvent.kind,
                UsageEvent.model,
                func.sum(UsageEvent.input_tokens),
                func.sum(UsageEvent.output_tokens),
                func.sum(UsageEvent.characters),
                func.sum(UsageEvent.seconds),
                func.sum(UsageEvent.requests),
                func.bool_or(UsageEvent.estimated),
            )
            .where(*clauses)
            .group_by(
                day,
                UsageEvent.agent_id,
                UsageEvent.credential_id,
                UsageEvent.provider,
                UsageEvent.kind,
                UsageEvent.model,
            )
        )
        credentials = {
            c.id: c
            for c in await self.db.scalars(
                select(ProviderCredential).where(
                    ProviderCredential.workspace_id == self.workspace_id
                )
            )
        }
        lines: dict[tuple[Any, ...], dict[str, Any]] = {}
        daily: dict[date, _Cost] = defaultdict(_Cost)
        per_agent: dict[uuid.UUID, _Cost] = defaultdict(_Cost)
        total = _Cost()
        for (
            bucket,
            agent_id,
            credential_id,
            provider,
            kind,
            model,
            tin,
            tout,
            chars,
            secs,
            reqs,
            estimated,
        ) in rows:
            q = Quantities(int(tin or 0), int(tout or 0), int(chars or 0), float(secs or 0))
            credential = credentials.get(credential_id) if credential_id else None
            amount = cost(kind, q, dict(credential.prices or {})) if credential else None
            key = (credential_id, provider, kind, model)
            line = lines.setdefault(
                key,
                {
                    "kind": kind,
                    "provider": provider,
                    "model": model,
                    "credential_id": credential_id,
                    "credential_label": credential.label if credential else None,
                    "quantities": Quantities(),
                    "requests": 0,
                    "cost": None,
                    "estimated": False,
                },
            )
            line["quantities"].add(q)
            line["requests"] += int(reqs or 0)
            line["estimated"] = line["estimated"] or bool(estimated)
            label = provider + " " + kind
            for bucket_cost in (daily[bucket], total, per_agent[agent_id] if agent_id else None):
                if bucket_cost is None:
                    continue
                if amount is None:
                    bucket_cost.unpriced.add(label)
                else:
                    bucket_cost.total += amount
            if amount is not None:
                line["cost"] = (line["cost"] or 0.0) + amount
        usage = []
        for line in sorted(lines.values(), key=lambda x: (x["kind"], x["provider"])):
            q = line.pop("quantities")
            usage.append(
                {
                    **line,
                    "input_tokens": q.input_tokens,
                    "output_tokens": q.output_tokens,
                    "characters": q.characters,
                    "seconds": round(q.seconds, 1),
                    "cost": None if line["cost"] is None else round(line["cost"], 6),
                }
            )
        return usage, daily, total, per_agent

    async def _agents(self, agent_cost: dict[uuid.UUID, _Cost]) -> list[dict[str, Any]]:
        m = ConversationMessage.metrics
        v2v = _num(m, "voice_to_voice_ms")
        replies = (
            select(
                Conversation.agent_id.label("agent_id"),
                _pct(v2v, 0.5).label("v2v"),
            )
            .join(Conversation, Conversation.id == ConversationMessage.conversation_id)
            .where(
                *self._conversations(),
                ConversationMessage.role == "assistant",
                m["kind"].astext == "voice",
            )
            .group_by(Conversation.agent_id)
            .subquery()
        )
        counts = (
            select(Conversation.agent_id.label("agent_id"), func.count().label("conversations"))
            .where(*self._conversations())
            .group_by(Conversation.agent_id)
            .subquery()
        )
        rows = await self.db.execute(
            select(Agent.id, Agent.name, counts.c.conversations, replies.c.v2v)
            .join(counts, counts.c.agent_id == Agent.id)
            .outerjoin(replies, replies.c.agent_id == Agent.id)
            .where(Agent.workspace_id == self.workspace_id)
            .order_by(counts.c.conversations.desc())
        )
        result = []
        for agent_id, name, conversations, v2v_p50 in rows:
            spend = agent_cost.get(agent_id)
            result.append(
                {
                    "agent_id": agent_id,
                    "name": name,
                    "conversations": int(conversations or 0),
                    "voice_to_voice_p50_ms": _round(v2v_p50),
                    "cost": round(spend.total, 6) if spend else 0.0,
                    "cost_complete": not (spend and spend.unpriced),
                }
            )
        return result
