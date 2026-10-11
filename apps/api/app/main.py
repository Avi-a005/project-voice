from __future__ import annotations

import asyncio
import contextlib
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.routes import (
    account,
    agents,
    analytics,
    api_keys,
    audit_logs,
    auth,
    conversations,
    credentials,
    health,
    invitations,
    knowledge,
    members,
    phone,
    providers,
    sso,
    telephony,
    tools,
    usage,
    voice,
    webhooks,
    workspaces,
)
from app.core.brand import API_TITLE
from app.core.config import Settings
from app.core.egress import EgressPolicy
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging, get_logger
from app.core.middleware import BodySizeLimitMiddleware, RequestContextMiddleware
from app.core.ratelimit import RateLimiter
from app.core.telemetry import setup_telemetry
from app.db.session import create_engine, create_sessionmaker
from app.knowledge.indexing import KnowledgeServices
from app.knowledge.ocr import Ocr
from app.knowledge.worker import KnowledgeWorker
from app.mail import create_mailer
from app.providers.http import ProviderHttp
from app.services.sso import OidcClient
from app.storage import RecordingStore
from app.telephony.campaigns import CampaignDialer
from app.tools.runtime import ToolServices
from app.usage.budget import BudgetMonitor
from app.webhooks.delivery import WebhookServices, WebhookWorker

API_VERSION = "0.1.0"
UPLOAD_PATH = re.compile(r"^/v1/knowledge-bases/[^/]+/documents/upload$")
log = get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    configure_logging(settings.log_level, settings.log_json)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(
            settings.database_url, settings.db_pool_size, settings.db_max_overflow
        )
        if instrument_engine is not None:
            instrument_engine(engine)
        redis = Redis.from_url(settings.redis_url, decode_responses=True)
        app.state.engine = engine
        app.state.sessionmaker = create_sessionmaker(engine)
        app.state.redis = redis
        app.state.rate_limiter = RateLimiter(redis)
        recordings = RecordingStore(settings)
        app.state.recordings = recordings
        await recordings.prepare()
        oidc_http = httpx.AsyncClient(follow_redirects=False)
        app.state.oidc = OidcClient(settings, oidc_http) if settings.sso_enabled else None
        provider_http = ProviderHttp.create(
            EgressPolicy(allow_private=settings.allow_private_provider_urls)
        )
        app.state.provider_http = provider_http
        tool_services = ToolServices.create(
            settings, app.state.sessionmaker, app.state.keyring, app.state.rate_limiter, redis
        )
        app.state.tools = tool_services
        app.state.knowledge = KnowledgeServices(
            app.state.sessionmaker,
            app.state.keyring,
            provider_http,
            ocr=Ocr(settings.ocr_tesseract_cmd, settings.ocr_languages, settings.ocr_max_pages),
            page_transport=tool_services.transport,
        )
        worker = KnowledgeWorker(app.state.knowledge)
        app.state.knowledge_worker = worker
        worker_task = (
            asyncio.create_task(worker.run_forever()) if settings.knowledge_worker else None
        )
        webhook_services = WebhookServices.create(
            settings, app.state.sessionmaker, app.state.keyring, mailer=app.state.mailer
        )
        app.state.webhooks = webhook_services
        webhook_worker = WebhookWorker(webhook_services)
        app.state.webhook_worker = webhook_worker
        webhook_task = (
            asyncio.create_task(webhook_worker.run_forever()) if settings.webhook_worker else None
        )
        budget_monitor = BudgetMonitor(app.state.sessionmaker, app.state.mailer, settings.base_url)
        app.state.budget_monitor = budget_monitor
        budget_task = (
            asyncio.create_task(budget_monitor.run_forever()) if settings.budget_worker else None
        )
        dialer = CampaignDialer(app.state)
        app.state.campaign_dialer = dialer
        dialer_task = (
            asyncio.create_task(dialer.run_forever()) if settings.campaign_worker else None
        )
        log.info("startup", env=settings.env, version=API_VERSION)
        try:
            yield
        finally:
            for task in (worker_task, dialer_task, webhook_task, budget_task):
                if task is not None:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task
            await tool_services.aclose()
            await webhook_services.aclose()
            await provider_http.aclose()
            await oidc_http.aclose()
            await recordings.aclose()
            await redis.aclose()
            await engine.dispose()
            log.info("shutdown")

    app = FastAPI(
        title=API_TITLE,
        version=API_VERSION,
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
        # Stable operation ids (the endpoint function names) name the SDK methods.
        generate_unique_id_function=lambda route: route.name,
    )
    app.state.settings = settings
    app.state.keyring = settings.build_keyring()
    app.state.mailer = create_mailer(settings)

    install_error_handlers(app)
    instrument_engine = setup_telemetry(app, settings)

    # Starlette applies the last-added middleware first (outermost).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
        allow_headers=["authorization", "content-type", "x-workspace-id", "x-request-id"],
        expose_headers=["x-request-id", "retry-after"],
        max_age=600,
    )
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.trusted_hosts)
    app.add_middleware(
        BodySizeLimitMiddleware,
        max_bytes=settings.max_request_body_bytes,
        overrides=[(UPLOAD_PATH, settings.knowledge_max_upload_bytes)],
    )
    app.add_middleware(RequestContextMiddleware)

    app.include_router(health.router)
    v1 = APIRouter(prefix="/v1")
    for module in (
        auth,
        sso,
        account,
        workspaces,
        members,
        invitations,
        api_keys,
        audit_logs,
        providers,
        credentials,
        agents,
        conversations,
        tools,
        knowledge,
        voice,
        phone,
        telephony,
        analytics,
        usage,
        webhooks,
    ):
        v1.include_router(module.router)
    app.include_router(v1)
    return app


def _create_default_app() -> FastAPI:
    return create_app()


# ASGI entrypoint for uvicorn: `uvicorn app.main:app`
app = _create_default_app()
