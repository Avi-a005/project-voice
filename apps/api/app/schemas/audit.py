from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from app.schemas.common import ApiModel


class AuditLogOut(ApiModel):
    id: uuid.UUID
    actor_type: str
    actor_id: uuid.UUID | None
    action: str
    target_type: str | None
    target_id: str | None
    ip_address: str | None
    details: dict[str, Any]
    created_at: datetime
