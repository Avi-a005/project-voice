from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuthSession, User


class SessionRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    def add(self, session: AuthSession) -> AuthSession:
        self.db.add(session)
        return session

    async def get_active_with_user(
        self, token_hash: str, now: datetime
    ) -> tuple[AuthSession, User] | None:
        result = await self.db.execute(
            select(AuthSession, User)
            .join(User, User.id == AuthSession.user_id)
            .where(
                AuthSession.token_hash == token_hash,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
                User.is_active.is_(True),
            )
        )
        row = result.one_or_none()
        return (row[0], row[1]) if row else None
