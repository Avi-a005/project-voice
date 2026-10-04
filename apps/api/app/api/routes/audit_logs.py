from __future__ import annotations

import base64
import binascii
import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import AdminCtx, DbDep
from app.core.errors import BadRequestError
from app.repositories.audit import AuditRepository
from app.schemas.audit import AuditLogOut
from app.schemas.common import Page

router = APIRouter(prefix="/audit-logs", tags=["audit"])


def _encode_cursor(created_at: datetime, entry_id: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(f"{created_at.isoformat()}|{entry_id}".encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        ts, _, entry_id = raw.partition("|")
        return datetime.fromisoformat(ts), uuid.UUID(entry_id)
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise BadRequestError("Invalid cursor", code="invalid_cursor") from exc


@router.get("", summary="List audit log entries (newest first)")
async def list_audit_logs(
    ctx: AdminCtx,
    db: DbDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> Page[AuditLogOut]:
    before = _decode_cursor(cursor) if cursor else None
    rows = await AuditRepository(db).list_for_workspace(ctx.workspace.id, limit + 1, before)
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = _encode_cursor(rows[-1].created_at, rows[-1].id) if has_more and rows else None
    return Page[AuditLogOut](
        items=[AuditLogOut.model_validate(r) for r in rows], next_cursor=next_cursor
    )
