"""Cost of individual conversations (and so of phone calls), from current prices."""

from __future__ import annotations

import uuid
from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ProviderCredential, UsageEvent
from app.usage.pricing import Quantities, cost


async def conversation_costs(
    db: AsyncSession, workspace_id: uuid.UUID, conversation_ids: list[uuid.UUID]
) -> dict[uuid.UUID, float | None]:
    """USD per conversation, counting priced usage only. None: nothing priced was used."""
    if not conversation_ids:
        return {}
    rows = await db.execute(
        select(
            UsageEvent.conversation_id,
            UsageEvent.credential_id,
            UsageEvent.kind,
            func.sum(UsageEvent.input_tokens),
            func.sum(UsageEvent.output_tokens),
            func.sum(UsageEvent.characters),
            func.sum(UsageEvent.seconds),
        )
        .where(
            UsageEvent.workspace_id == workspace_id,
            UsageEvent.conversation_id.in_(conversation_ids),
        )
        .group_by(UsageEvent.conversation_id, UsageEvent.credential_id, UsageEvent.kind)
    )
    prices = {
        c.id: dict(c.prices or {})
        for c in await db.scalars(
            select(ProviderCredential).where(ProviderCredential.workspace_id == workspace_id)
        )
    }
    totals: dict[uuid.UUID, float | None] = defaultdict(lambda: None)
    for conversation_id, credential_id, kind, tin, tout, chars, secs in rows:
        q = Quantities(int(tin or 0), int(tout or 0), int(chars or 0), float(secs or 0))
        amount = cost(kind, q, prices.get(credential_id, {})) if credential_id else None
        if amount is not None and conversation_id is not None:
            totals[conversation_id] = (totals[conversation_id] or 0.0) + amount
    return {cid: (round(v, 6) if v is not None else None) for cid, v in totals.items()}
