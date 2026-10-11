"""Monthly budgets: how much a workspace used this month, alerts, and hard limits."""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from opentelemetry.instrumentation.utils import suppress_instrumentation
from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.errors import ForbiddenError
from app.core.logging import get_logger
from app.mail import Mailer, MailError, templates
from app.models import Conversation, ProviderCredential, UsageEvent, Workspace
from app.models.budget import WorkspaceBudget
from app.usage.pricing import Quantities, cost
from app.webhooks.delivery import admin_emails
from app.webhooks.events import emit

log = get_logger(__name__)
GUARD_CACHE_SECONDS = 60
MONITOR_SECONDS = 300


def month_start(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def period_key(now: datetime) -> str:
    return now.astimezone(UTC).strftime("%Y-%m")


@dataclass(slots=True)
class MonthUsage:
    period: str
    period_start: datetime
    cost: float = 0.0
    unpriced: list[str] = field(default_factory=list)
    conversations: int = 0
    call_minutes: float = 0.0


@dataclass(frozen=True, slots=True)
class LimitUse:
    name: str  # cost | conversations | call_minutes
    used: float
    limit: float

    @property
    def percent(self) -> float:
        return 100.0 * self.used / self.limit if self.limit else 0.0

    def describe(self) -> tuple[str, str]:
        if self.name == "cost":
            return f"${self.used:,.2f}", f"${self.limit:,.2f}"
        if self.name == "call_minutes":
            return f"{self.used:,.0f} call minutes", f"{self.limit:,.0f}"
        return f"{self.used:,.0f} conversations", f"{self.limit:,.0f}"


async def month_usage(
    db: AsyncSession, workspace_id: uuid.UUID, now: datetime | None = None
) -> MonthUsage:
    now = now or datetime.now(UTC)
    start = month_start(now)
    result = MonthUsage(period_key(now), start)
    rows = await db.execute(
        select(
            UsageEvent.credential_id,
            UsageEvent.provider,
            UsageEvent.kind,
            func.sum(UsageEvent.input_tokens),
            func.sum(UsageEvent.output_tokens),
            func.sum(UsageEvent.characters),
            func.sum(UsageEvent.seconds),
        )
        .where(UsageEvent.workspace_id == workspace_id, UsageEvent.created_at >= start)
        .group_by(UsageEvent.credential_id, UsageEvent.provider, UsageEvent.kind)
    )
    prices = {
        c.id: dict(c.prices or {})
        for c in await db.scalars(
            select(ProviderCredential).where(ProviderCredential.workspace_id == workspace_id)
        )
    }
    unpriced: set[str] = set()
    for credential_id, provider, kind, tin, tout, chars, secs in rows:
        q = Quantities(int(tin or 0), int(tout or 0), int(chars or 0), float(secs or 0))
        amount = cost(kind, q, prices.get(credential_id, {})) if credential_id else None
        if amount is None:
            unpriced.add(f"{provider} {kind}")
        else:
            result.cost += amount
        if kind == "telephony":
            result.call_minutes += q.seconds / 60
    result.unpriced = sorted(unpriced)
    result.conversations = int(
        await db.scalar(
            select(func.count())
            .select_from(Conversation)
            .where(Conversation.workspace_id == workspace_id, Conversation.created_at >= start)
        )
        or 0
    )
    return result


def limit_uses(budget: WorkspaceBudget, usage: MonthUsage) -> list[LimitUse]:
    uses = []
    if budget.monthly_cost_limit is not None:
        uses.append(LimitUse("cost", usage.cost, budget.monthly_cost_limit))
    if budget.monthly_conversation_limit is not None:
        uses.append(
            LimitUse("conversations", usage.conversations, budget.monthly_conversation_limit)
        )
    if budget.monthly_call_minutes_limit is not None:
        uses.append(LimitUse("call_minutes", usage.call_minutes, budget.monthly_call_minutes_limit))
    return uses


class BudgetGuard:
    """Refuses new conversations and calls when a hard limit is reached.

    The answer is cached for a minute per workspace, so starting a conversation
    stays cheap; a limit can therefore be passed by up to a minute of activity.
    """

    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    @staticmethod
    def _key(workspace_id: uuid.UUID) -> str:
        return f"budget-guard:{workspace_id}"

    async def forget(self, workspace_id: uuid.UUID) -> None:
        await self.redis.delete(self._key(workspace_id))

    async def check(self, db: AsyncSession, workspace_id: uuid.UUID) -> None:
        cached = await self.redis.get(self._key(workspace_id))
        if cached is None:
            message = await self._evaluate(db, workspace_id)
            await self.redis.set(
                self._key(workspace_id), json.dumps(message), ex=GUARD_CACHE_SECONDS
            )
        else:
            message = json.loads(cached)
        if message:
            raise ForbiddenError(message, code="usage_limit_reached")

    @staticmethod
    async def _evaluate(db: AsyncSession, workspace_id: uuid.UUID) -> str | None:
        budget = await db.get(WorkspaceBudget, workspace_id)
        if budget is None or not budget.hard_limit:
            return None
        reached = [
            u for u in limit_uses(budget, await month_usage(db, workspace_id)) if u.used >= u.limit
        ]
        if not reached:
            return None
        used, limit = reached[0].describe()
        return (
            f"This workspace reached its monthly limit ({used} of {limit}). An admin can raise "
            "it in Analytics > Monthly limits."
        )


class BudgetMonitor:
    """Sends each alert (email to admins + `usage.threshold_reached` webhook) once a month.

    Runs in every API process; budget rows are locked with SKIP LOCKED, so two
    processes never alert for the same workspace at once.
    """

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        mailer: Mailer | None,
        base_url: str,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.mailer = mailer
        self.base_url = base_url

    async def run_forever(self) -> None:
        while True:
            try:
                with suppress_instrumentation():
                    await self.tick()
            except Exception:
                log.exception("budget_monitor_error")
            await asyncio.sleep(MONITOR_SECONDS)

    async def tick(self, now: datetime | None = None) -> int:
        """Checks every workspace with a budget; returns the number of alerts sent."""
        now = now or datetime.now(UTC)
        sent = 0
        async with self.sessionmaker() as db:
            budgets = list(
                await db.scalars(
                    select(WorkspaceBudget)
                    .where(func.jsonb_array_length(WorkspaceBudget.alert_percents) > 0)
                    .with_for_update(skip_locked=True)
                )
            )
            mails: list[tuple[uuid.UUID, int, list[LimitUse], bool]] = []
            for budget in budgets:
                uses = limit_uses(budget, await month_usage(db, budget.workspace_id, now))
                if not uses:
                    continue
                period = period_key(now)
                if budget.alerted_period != period:
                    budget.alerted_period, budget.alerted_percents = period, []
                top = max(u.percent for u in uses)
                due = [
                    p
                    for p in sorted(budget.alert_percents)
                    if p <= top and p not in budget.alerted_percents
                ]
                if not due:
                    continue
                percent = due[-1]  # one alert for the highest threshold crossed
                budget.alerted_percents = sorted({*budget.alerted_percents, *due})
                await emit(
                    db,
                    budget.workspace_id,
                    "usage.threshold_reached",
                    {
                        "period": period,
                        "percent": percent,
                        "hard_limit": budget.hard_limit,
                        "limits": [_use_data(u) for u in uses],
                    },
                )
                mails.append((budget.workspace_id, percent, uses, budget.hard_limit))
            await db.commit()
            for workspace_id, percent, uses, hard_limit in mails:
                await self._email(db, workspace_id, percent, uses, hard_limit)
                sent += 1
        return sent

    async def _email(
        self,
        db: AsyncSession,
        workspace_id: uuid.UUID,
        percent: int,
        uses: list[LimitUse],
        hard_limit: bool,
    ) -> None:
        if self.mailer is None:
            return
        workspace = await db.get(Workspace, workspace_id)
        if workspace is None:
            return
        worst = max(uses, key=lambda u: u.percent)
        used, limit = worst.describe()
        for email in await admin_emails(db, workspace_id):
            with contextlib.suppress(MailError):
                await self.mailer.send(
                    templates.budget_alert(
                        email,
                        workspace.name,
                        percent,
                        used,
                        limit,
                        hard_limit,
                        self.base_url + "/analytics",
                    )
                )


def _use_data(use: LimitUse) -> dict[str, Any]:
    return {
        "limit": use.name,
        "used": round(use.used, 4),
        "max": use.limit,
        "percent": round(use.percent, 1),
    }
