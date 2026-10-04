from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class WorkspaceBudget(Base):
    """Monthly usage limits of a workspace (calendar month, UTC).

    Limits are optional and independent: cost (from provider prices),
    conversations started, and phone minutes. Admins are emailed (and a
    webhook event is sent) when usage crosses each alert percentage. With
    `hard_limit`, new conversations and calls are refused once a limit is reached.
    """

    __tablename__ = "workspace_budgets"

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    monthly_cost_limit: Mapped[float | None] = mapped_column(Float)
    monthly_conversation_limit: Mapped[int | None] = mapped_column(Integer)
    monthly_call_minutes_limit: Mapped[int | None] = mapped_column(Integer)
    alert_percents: Mapped[list[int]] = mapped_column(
        JSONB, default=lambda: [80, 100], server_default=text("'[80, 100]'::jsonb"), nullable=False
    )
    hard_limit: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    # Alerts already sent for `alerted_period` ("2026-10"), so each is sent once a month.
    alerted_period: Mapped[str | None] = mapped_column(String(7))
    alerted_percents: Mapped[list[int]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
