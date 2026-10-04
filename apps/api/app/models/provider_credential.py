from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, LargeBinary, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamps, UUIDPrimaryKey


class ProviderCredential(UUIDPrimaryKey, Timestamps, Base):
    """A workspace's credential for an external provider.

    Secret fields are stored only as an envelope-encrypted blob (see
    app.core.crypto); `config` holds non-secret settings such as a base URL.
    """

    __tablename__ = "provider_credentials"
    __table_args__ = (UniqueConstraint("workspace_id", "label"),)

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workspaces.id", ondelete="CASCADE"), index=True, nullable=False
    )
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    # Prices for cost reports, in USD (see app.usage.pricing.PRICE_FIELDS).
    prices: Mapped[dict[str, float]] = mapped_column(
        JSONB, default=dict, server_default="{}", nullable=False
    )
    # Last 4 characters of the primary secret, for recognition in the UI.
    secret_hint: Mapped[str | None] = mapped_column(String(8))
    key_id: Mapped[str] = mapped_column(String(32), nullable=False)
    wrapped_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean)
    last_test_message: Mapped[str | None] = mapped_column(String(500))
