from __future__ import annotations

import uuid
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Query

from app.api.deps import DbDep, ViewerCtx
from app.core.errors import UnprocessableError
from app.schemas.analytics import AnalyticsOut
from app.usage.reports import AnalyticsReport, Window

router = APIRouter(tags=["analytics"])


@router.get(
    "/analytics",
    summary="Activity, latency, calls, tools, usage and cost for the last N days",
)
async def get_analytics(
    ctx: ViewerCtx,
    db: DbDep,
    days: Annotated[int, Query(ge=1, le=366)] = 30,
    timezone: Annotated[str, Query(max_length=64)] = "UTC",
    agent_id: uuid.UUID | None = None,
) -> AnalyticsOut:
    try:
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise UnprocessableError("Unknown time zone: " + timezone, code="invalid_timezone") from exc
    report = AnalyticsReport(db, ctx.workspace.id, Window.last_days(days, timezone), agent_id)
    return AnalyticsOut.model_validate(await report.build())
