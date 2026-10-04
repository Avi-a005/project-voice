"""Monthly limits (budget) and usage export."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response
from sqlalchemy import func, select

from app.api.deps import AdminCtx, DbDep, ViewerCtx
from app.core.errors import UnprocessableError
from app.models import Agent, ProviderCredential, UsageEvent
from app.models.budget import WorkspaceBudget
from app.schemas.analytics import BudgetLimitOut, BudgetOut, BudgetUpdate
from app.services import audit
from app.usage.budget import BudgetGuard, limit_uses, month_usage
from app.usage.pricing import Quantities, cost

router = APIRouter(prefix="/usage", tags=["analytics"])


async def _budget_out(db: DbDep, workspace_id: uuid.UUID) -> BudgetOut:
    budget = await db.get(WorkspaceBudget, workspace_id) or WorkspaceBudget(
        workspace_id=workspace_id, alert_percents=[80, 100], hard_limit=False
    )
    usage = await month_usage(db, workspace_id)
    uses = limit_uses(budget, usage)
    return BudgetOut(
        monthly_cost_limit=budget.monthly_cost_limit,
        monthly_conversation_limit=budget.monthly_conversation_limit,
        monthly_call_minutes_limit=budget.monthly_call_minutes_limit,
        alert_percents=list(budget.alert_percents),
        hard_limit=budget.hard_limit,
        period=usage.period,
        period_start=usage.period_start,
        cost=round(usage.cost, 6),
        unpriced=usage.unpriced,
        conversations=usage.conversations,
        call_minutes=round(usage.call_minutes, 1),
        limits=[
            BudgetLimitOut(
                limit=u.name, used=round(u.used, 4), max=u.limit, percent=round(u.percent, 1)
            )
            for u in uses
        ],
        blocked=budget.hard_limit and any(u.used >= u.limit for u in uses),
    )


@router.get("/budget", summary="Monthly limits and this month's usage against them")
async def get_budget(ctx: ViewerCtx, db: DbDep) -> BudgetOut:
    return await _budget_out(db, ctx.workspace.id)


@router.put("/budget", summary="Set monthly limits, alert percentages and the hard limit")
async def update_budget(
    body: BudgetUpdate, request: Request, ctx: AdminCtx, db: DbDep
) -> BudgetOut:
    budget = await db.get(WorkspaceBudget, ctx.workspace.id)
    if budget is None:
        budget = WorkspaceBudget(workspace_id=ctx.workspace.id, alerted_percents=[])
        db.add(budget)
    budget.monthly_cost_limit = body.monthly_cost_limit
    budget.monthly_conversation_limit = body.monthly_conversation_limit
    budget.monthly_call_minutes_limit = body.monthly_call_minutes_limit
    budget.alert_percents = sorted(set(body.alert_percents))
    budget.hard_limit = body.hard_limit
    audit.record(
        db,
        ctx.actor,
        "usage.budget_updated",
        workspace_id=ctx.workspace.id,
        details=body.model_dump(),
    )
    await db.commit()
    await BudgetGuard(request.app.state.redis).forget(ctx.workspace.id)
    return await _budget_out(db, ctx.workspace.id)


CSV_COLUMNS = [
    "date",
    "agent_id",
    "agent",
    "provider",
    "kind",
    "model",
    "credential",
    "input_tokens",
    "output_tokens",
    "characters",
    "seconds",
    "requests",
    "estimated",
    "cost_usd",
]


@router.get(
    "/export",
    summary="Usage per day, agent and provider as CSV (cost from current prices)",
    response_class=Response,
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
async def export_usage(
    ctx: ViewerCtx,
    db: DbDep,
    days: Annotated[int, Query(ge=1, le=366)] = 30,
    timezone: Annotated[str, Query(max_length=64)] = "UTC",
) -> Response:
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise UnprocessableError("Unknown time zone: " + timezone, code="invalid_timezone") from exc
    since = datetime.now(UTC) - timedelta(days=days)
    day = func.date(func.timezone(timezone, UsageEvent.created_at))
    rows = await db.execute(
        select(
            day,
            UsageEvent.agent_id,
            UsageEvent.provider,
            UsageEvent.kind,
            UsageEvent.model,
            UsageEvent.credential_id,
            func.sum(UsageEvent.input_tokens),
            func.sum(UsageEvent.output_tokens),
            func.sum(UsageEvent.characters),
            func.sum(UsageEvent.seconds),
            func.sum(UsageEvent.requests),
            func.bool_or(UsageEvent.estimated),
        )
        .where(UsageEvent.workspace_id == ctx.workspace.id, UsageEvent.created_at >= since)
        .group_by(
            day,
            UsageEvent.agent_id,
            UsageEvent.provider,
            UsageEvent.kind,
            UsageEvent.model,
            UsageEvent.credential_id,
        )
        .order_by(day, UsageEvent.provider, UsageEvent.kind)
    )
    credentials = {
        c.id: c
        for c in await db.scalars(
            select(ProviderCredential).where(ProviderCredential.workspace_id == ctx.workspace.id)
        )
    }
    agents = {
        a.id: a.name
        for a in await db.scalars(select(Agent).where(Agent.workspace_id == ctx.workspace.id))
    }
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_COLUMNS)
    for bucket, agent_id, provider, kind, model, cred_id, tin, tout, chars, secs, reqs, est in rows:
        q = Quantities(int(tin or 0), int(tout or 0), int(chars or 0), float(secs or 0))
        credential = credentials.get(cred_id) if cred_id else None
        amount = cost(kind, q, dict(credential.prices or {})) if credential else None
        writer.writerow(
            [
                bucket.isoformat(),
                agent_id or "",
                _safe(agents.get(agent_id, "")) if agent_id else "",
                provider,
                kind,
                _safe(model or ""),
                _safe(credential.label) if credential else "",
                q.input_tokens,
                q.output_tokens,
                q.characters,
                round(q.seconds, 2),
                int(reqs or 0),
                "yes" if est else "no",
                "" if amount is None else f"{amount:.6f}",
            ]
        )
    filename = f"usage-{ctx.workspace.slug}-{datetime.now(UTC):%Y%m%d}.csv"
    return Response(
        out.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"content-disposition": f'attachment; filename="{filename}"'},
    )


def _safe(value: str) -> str:
    """Prevents spreadsheet formula injection from names chosen by users."""
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value
