"""FastAPI application factory — wires all modules, middleware, and lifecycle."""

# Imports below are deliberately ordered: proxy env must be stripped before
# any httpx-dependent module is imported, and models must be registered
# before routers resolve services lazily.
# ruff: noqa: E402

from __future__ import annotations

# ── Strip proxy BEFORE any httpx import ──────────────────────────
# httpx caches proxy config at its own import time, so this must
# run before any adapter module is loaded.
from core.proxy_cleanup import clean_proxy_env

clean_proxy_env()
# ─────────────────────────────────────────────────────────────────

import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

# ── Register all ORM models ────────────────────────────────────────────
# Routers resolve services lazily via the DI container. market/screener
# models are imported explicitly here; core.event_log reaches Base.metadata
# via transitive imports — the test suite's create_all verifies the set is
# complete. Keep the explicit list in sync with alembic/env.py.
import collect.models  # noqa: F401
import market.models  # noqa: F401
import screener.models  # noqa: F401
from collect.routes import router as collect_router
from core.config import settings
from core.exceptions import (
    AIResearchOSError,
    AuthenticationError,
    AuthorizationError,
    DomainError,
    DuplicateError,
    ExternalServiceError,
    NotFoundError,
    ValidationError,
)
from core.logging import configure_logging, logger
from core.scheduler_routes import router as scheduler_router
from core.system_routes import router as system_router
from market.routes.financial_routes import router as market_financial_router
from market.routes.freshness_routes import router as market_freshness_router
from market.routes.price_routes import router as market_price_router
from market.routes.search_routes import router as market_search_router
from screener.routes import router as screener_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator:
    """Application lifecycle — startup / shutdown."""
    configure_logging()
    logger.info("Starting %s v%s", settings.APP_NAME, settings.APP_VERSION)

    # Startup: verify DB connection and schedule jobs
    from core.database import async_session_factory, engine

    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        logger.info("Database connection verified")
    except Exception as e:
        logger.error("Database not available at startup (health will report degraded): %s", e)

    # 启动恢复：收敛上次进程遗留的活跃选股 run 与采集 run（失败不阻断启动）
    try:
        from collect import runner as collect_runner
        from screener.recovery import recover_interrupted_runs

        failed = await recover_interrupted_runs()
        interrupted = await collect_runner.recover_interrupted_runs()
        if failed or interrupted:
            logger.info(
                "Startup recovery: screener failed=%d, collect interrupted=%d",
                len(failed),
                len(interrupted),
            )
    except Exception as e:  # noqa: BLE001 — 恢复失败只告警，不阻断启动
        logger.warning("Startup recovery failed (non-fatal): %s", e)

    # DI container — routes use `request.app.state.container` or the
    # `get_container` dependency to resolve services.
    from core.container import create_container

    app.state.container_factory = create_container
    app.state.engine = engine
    app.state.session_factory = async_session_factory

    # Start scheduler
    if settings.SCHEDULER_ENABLED:
        from core.scheduler import register_job, start_scheduler
        from pipeline.data_pipeline import run_daily_pipeline
        from pipeline.financial_sync import financial_data_update
        from pipeline.market_sync import market_data_update
        from pipeline.screener_schedule import scheduled_screener_update

        register_job("daily_pipeline", run_daily_pipeline)
        # 子步骤保留手动入口：POST /api/v1/scheduler/run/{job_name}
        register_job("market_data_update", market_data_update)
        register_job("financial_data_update", financial_data_update)
        register_job("screener_schedule", scheduled_screener_update)
        from screener.outcomes import backfill_outcomes

        register_job("outcomes_backfill", backfill_outcomes)
        start_scheduler()
        logger.info("Scheduler started (enabled=%s)", settings.SCHEDULER_ENABLED)
    else:
        logger.info("Scheduler disabled via config")

    yield

    # Shutdown
    logger.info("Shutting down %s", settings.APP_NAME)
    from collect import runner as collect_runner
    from core import background
    from core.adapters.cache import create_cache
    from core.scheduler import stop_scheduler
    from screener.recovery import fail_active_runs

    stop_scheduler()
    try:
        interrupted = await collect_runner.shutdown()
        if interrupted:
            logger.info("Shutdown: %d collect run(s) marked interrupted", interrupted)
    except Exception as e:  # noqa: BLE001 — 采集关闭失败不阻断关闭
        logger.warning("Shutdown collect runner failed: %s", e)
    try:
        cancelled = await background.cancel_all(timeout=5.0)
        if cancelled:
            logger.info("Shutdown: cancelled %d background task(s)", cancelled)
    except Exception as e:  # noqa: BLE001
        logger.warning("Shutdown cancel background tasks failed: %s", e)
    try:
        failed = await fail_active_runs("服务关闭中断")
        if failed:
            logger.info("Shutdown: %d active screener run(s) marked failed", len(failed))
    except Exception as e:  # noqa: BLE001
        logger.warning("Shutdown fail active screener runs failed: %s", e)
    try:
        await create_cache().close()
    except Exception as e:  # noqa: BLE001 — Redis 释放失败不阻塞关闭
        logger.warning("Failed to close Redis cache: %s", e)
    await engine.dispose()


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        lifespan=lifespan,
        docs_url="/docs" if settings.ENV != "production" else None,
        redoc_url="/redoc" if settings.ENV != "production" else None,
    )

    # ── Middleware ────────────────────────────────────────────────

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def log_requests(request: Request, call_next):
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            duration_ms = (time.perf_counter() - started) * 1000
            logger.exception("%s %s -> 500 (%.1fms)", request.method, request.url.path, duration_ms)
            raise
        duration_ms = (time.perf_counter() - started) * 1000
        logger.info(
            "%s %s -> %s (%.1fms)",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
        )
        return response

    # ── Exception handlers ────────────────────────────────────────

    @app.exception_handler(NotFoundError)
    async def not_found_handler(request: Request, exc: NotFoundError):
        return JSONResponse(
            status_code=404,
            content={
                "error": "not_found",
                "detail": str(exc),
                "resource": exc.resource,
                "id": exc.id,
            },
        )

    @app.exception_handler(ValidationError)
    async def validation_handler(request: Request, exc: ValidationError):
        return JSONResponse(
            status_code=422,
            content={"error": "validation_error", "detail": str(exc)},
        )

    @app.exception_handler(DuplicateError)
    async def duplicate_handler(request: Request, exc: DuplicateError):
        return JSONResponse(
            status_code=409,
            content={"error": "duplicate", "detail": str(exc)},
        )

    @app.exception_handler(AuthenticationError)
    async def auth_handler(request: Request, exc: AuthenticationError):
        return JSONResponse(
            status_code=401,
            content={"error": "unauthorized", "detail": str(exc)},
        )

    @app.exception_handler(AuthorizationError)
    async def permission_handler(request: Request, exc: AuthorizationError):
        return JSONResponse(
            status_code=403,
            content={"error": "forbidden", "detail": str(exc)},
        )

    @app.exception_handler(ExternalServiceError)
    async def external_handler(request: Request, exc: ExternalServiceError):
        return JSONResponse(
            status_code=502,
            content={
                "error": "external_service_error",
                "service": exc.service,
                "detail": str(exc),
            },
        )

    @app.exception_handler(AIResearchOSError)
    async def base_handler(request: Request, exc: AIResearchOSError):
        return JSONResponse(
            status_code=500,
            content={"error": "internal_error", "detail": str(exc)},
        )

    @app.exception_handler(DomainError)
    async def domain_handler(request: Request, exc: DomainError):
        return JSONResponse(
            status_code=exc.http_status,
            content={"error": "domain_error", "detail": exc.detail},
        )

    @app.exception_handler(Exception)
    async def unhandled_handler(request: Request, exc: Exception):
        logger.error("Unhandled error on %s %s: %s", request.method, request.url.path, exc)
        return JSONResponse(
            status_code=500,
            content={"error": "internal_error", "detail": "服务器内部错误"},
        )

    # ── Health ────────────────────────────────────────────────────

    @app.get("/health")
    async def health():
        from core.database import engine as db_engine

        payload = {
            "status": "ok",
            "app": settings.APP_NAME,
            "version": settings.APP_VERSION,
            "env": settings.ENV,
        }
        try:
            async with db_engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        except Exception as e:
            payload["status"] = "degraded"
            payload["error"] = str(e)[:200]
            return JSONResponse(status_code=503, content=payload)
        return payload

    # ── Register module routers ───────────────────────────────────

    app.include_router(market_price_router, prefix="/api/v1")
    app.include_router(market_financial_router, prefix="/api/v1")
    app.include_router(market_search_router, prefix="/api/v1")
    app.include_router(market_freshness_router, prefix="/api/v1")
    app.include_router(scheduler_router, prefix="/api/v1")
    app.include_router(collect_router, prefix="/api/v1")
    app.include_router(system_router, prefix="/api/v1")
    app.include_router(screener_router, prefix="/api/v1")

    return app


# Module-level app for `uvicorn api.app:app`
app = create_app()
