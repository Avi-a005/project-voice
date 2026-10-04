"""The ORM models and the Alembic migration history must not drift apart."""

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi import FastAPI
from sqlalchemy.engine import Connection

from app.db.base import Base, include_object


async def test_models_match_migrations(app: FastAPI) -> None:
    def diff(connection: Connection) -> list[object]:
        context = MigrationContext.configure(
            connection, opts={"compare_type": True, "include_object": include_object}
        )
        return list(compare_metadata(context, Base.metadata))

    async with app.state.engine.connect() as conn:
        changes = await conn.run_sync(diff)
    assert changes == []
