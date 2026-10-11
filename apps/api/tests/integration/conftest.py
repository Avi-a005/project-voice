"""Integration fixtures: a real app wired to real Postgres and Redis.

Requires `pnpm deps:up` locally (CI provides service containers). The test
database is rebuilt from Alembic migrations once per session, and every table
is truncated between tests.
"""

from __future__ import annotations

import asyncio
import os
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from asgi_lifespan import LifespanManager
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.main import create_app

TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL", "postgresql+asyncpg://pv:pv@127.0.0.1:5432/pv_test"
)
TEST_REDIS_URL = os.getenv("TEST_REDIS_URL", "redis://127.0.0.1:6379/15")
ORIGIN = "http://localhost:3000"
API_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TABLES = ", ".join(
    [
        "audit_logs",
        "workspace_budgets",
        "workspace_invitations",
        "webhook_deliveries",
        "webhook_endpoints",
        "usage_events",
        "phone_calls",
        "campaign_contacts",
        "campaigns",
        "phone_numbers",
        "tool_executions",
        "knowledge_chunks",
        "knowledge_documents",
        "knowledge_bases",
        "tools",
        "conversation_messages",
        "conversations",
        "agent_versions",
        "agents",
        "provider_credentials",
        "api_keys",
        "auth_sessions",
        "workspace_members",
        "workspaces",
        "users",
    ]
)


def _run_in_thread(fn: Callable[[], None]) -> None:
    """Alembic's env.py calls asyncio.run(); keep it off the test event loop."""
    error: list[BaseException] = []

    def target() -> None:
        try:
            fn()
        except BaseException as exc:
            error.append(exc)

    thread = threading.Thread(target=target)
    thread.start()
    thread.join()
    if error:
        raise error[0]


def _reset_schema_and_migrate() -> None:
    async def reset() -> None:
        engine = create_async_engine(TEST_DATABASE_URL)
        try:
            async with engine.begin() as conn:
                await conn.execute(text("DROP SCHEMA public CASCADE"))
                await conn.execute(text("CREATE SCHEMA public"))
        finally:
            await engine.dispose()

    asyncio.run(reset())
    cfg = Config(os.path.join(API_DIR, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(API_DIR, "migrations"))
    cfg.attributes["database_url"] = TEST_DATABASE_URL
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session")
def migrated_db() -> None:
    try:
        _run_in_thread(_reset_schema_and_migrate)
    except OSError as exc:
        pytest.exit(f"Postgres unreachable at {TEST_DATABASE_URL} ({exc}). Run `pnpm deps:up`.", 2)


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "env": "test",
        "database_url": TEST_DATABASE_URL,
        "redis_url": TEST_REDIS_URL,
        "secret_key": "t" * 48,
        "allowed_origins": [ORIGIN],
        "trusted_hosts": ["test"],
        "cookie_secure": False,
        "log_level": "WARNING",
        "knowledge_worker": False,  # tests drive app.state.knowledge_worker.drain()
        "campaign_worker": False,  # tests drive app.state.campaign_dialer.tick()
        "webhook_worker": False,  # tests drive app.state.webhook_worker.drain()
        "budget_worker": False,  # tests drive app.state.budget_monitor.tick()
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture(scope="session")
async def app(migrated_db: None) -> AsyncIterator[FastAPI]:
    application = create_app(make_settings())
    async with LifespanManager(application):
        yield application


@pytest.fixture(autouse=True)
async def _clean_state(app: FastAPI) -> None:
    async with app.state.engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {TABLES} CASCADE"))
    await app.state.redis.flushdb()


ClientFactory = Callable[..., httpx.AsyncClient]


@pytest.fixture
async def make_client(app: FastAPI) -> AsyncIterator[ClientFactory]:
    clients: list[httpx.AsyncClient] = []

    def factory(application: FastAPI | None = None, **headers: str) -> httpx.AsyncClient:
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application or app),
            base_url="http://test",
            headers={"origin": ORIGIN, **headers},
        )
        clients.append(client)
        return client

    yield factory
    for client in clients:
        await client.aclose()


@pytest.fixture
async def client(make_client: ClientFactory) -> httpx.AsyncClient:
    return make_client()


RegisterFn = Callable[..., Awaitable[dict[str, Any]]]


@pytest.fixture
def register() -> RegisterFn:
    """Registers a user on `client`; returns the /me payload plus `workspace_id`."""

    async def _register(
        client: httpx.AsyncClient, email: str = "ada@example.com", name: str = "Ada"
    ) -> dict[str, Any]:
        response = await client.post(
            "/v1/auth/register",
            json={"email": email, "password": "a-very-long-password", "display_name": name},
        )
        assert response.status_code == 201, response.text
        body: dict[str, Any] = response.json()
        body["workspace_id"] = body["workspaces"][0]["id"]
        client.headers["x-workspace-id"] = body["workspace_id"]
        return body

    return _register


# Shared fixture for webhook tests. Imported last: the module uses make_settings above.
from tests.integration.webhook_receiver import receiver  # noqa: E402, F401
