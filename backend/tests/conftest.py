"""Test fixtures — sync + async TestClient, per-test table cleanup.

Tests run against a dedicated database (default ``airesearch_test``), never
the development database: the per-test TRUNCATE would destroy real data.
The test DB is created and migrated on first use; a guard refuses to run
if the resolved test URL points at the same database as the dev URL.
"""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

import screener.models  # noqa: F401  # 尚未挂载路由，需显式导入以注册到 Base.metadata
from api.app import create_app
from core.config import settings
from core.container import Container
from core.database import get_container, get_db

# ── Dedicated test database ─────────────────────────────────────────────

TEST_DB_NAME = os.getenv("TEST_DATABASE_NAME", "airesearch_test")
TEST_DATABASE_URL = os.getenv(
    "TEST_DATABASE_URL",
    default=f"{settings.DATABASE_URL.rsplit('/', 1)[0]}/{TEST_DB_NAME}",
)


def _db_name(url: str) -> str:
    """Extract the database name from a SQLAlchemy URL."""
    return url.rstrip("/").rsplit("/", 1)[-1].split("?")[0]


if _db_name(TEST_DATABASE_URL) == _db_name(settings.DATABASE_URL):
    raise RuntimeError(
        "Refusing to run tests against the development database "
        f"({settings.DATABASE_URL!r}). Set TEST_DATABASE_URL (or "
        "TEST_DATABASE_NAME) to a dedicated test database."
    )


def _sync(url: str) -> str:
    """Convert an asyncpg URL to the psycopg2 dialect used by sync engines."""
    return url.replace("postgresql+asyncpg://", "postgresql+psycopg2://")


def _ensure_test_db() -> None:
    """Idempotently create the test database, extensions, and schema."""
    from core.base import Base

    # 1. Create the database if missing (via the postgres maintenance DB).
    admin_url = _sync(f"{settings.DATABASE_URL.rsplit('/', 1)[0]}/postgres")
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    with admin_engine.connect() as conn:
        exists = conn.execute(
            text("SELECT 1 FROM pg_database WHERE datname = :name"),
            {"name": TEST_DB_NAME},
        ).scalar()
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{TEST_DB_NAME}"'))
    admin_engine.dispose()

    # 2. Extensions + schemas then create tables. The api.app import chain
    #    registers only part of the metadata — import every model module
    #    (same set as alembic/env.py) or their tables are silently missing.
    import collect.models  # noqa: F401
    import core.event_log  # noqa: F401
    import market.models  # noqa: F401

    test_engine = create_engine(_sync(TEST_DATABASE_URL), pool_pre_ping=True)
    with test_engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
        for schema in (
            "market",
            "screener",
            "core",
        ):
            conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))
    Base.metadata.create_all(test_engine)
    # 预设库内置种子（测试库不跑 alembic，与迁移共用唯一事实源）
    from screener.seeds import insert_builtin_seeds

    with test_engine.begin() as conn:
        insert_builtin_seeds(conn)
    test_engine.dispose()


_ensure_test_db()


# ── Test async engine with NullPool (avoids asyncpg event-loop conflict) ─

test_async_engine = create_async_engine(
    TEST_DATABASE_URL,
    echo=False,
    poolclass=NullPool,
)


async def _get_test_db() -> AsyncGenerator[AsyncSession, None]:
    """Test DB dependency — commit after each request, rollback on error."""
    async with test_async_engine.connect() as conn:
        session = AsyncSession(bind=conn, expire_on_commit=False)
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def _get_test_container() -> AsyncGenerator[Container, None]:
    """Test DI container bound to the per-test NullPool session.

    Containerized routes depend on ``get_container``, which internally builds
    on the shared pooled engine — connections created inside Starlette's
    TestClient loop then get reused by async tests running in pytest's loop
    (and vice versa), producing "Event loop is closed" failures. Overriding
    the container keeps every request on the isolated test session instead.
    """
    from core.container import create_container

    async for session in _get_test_db():
        yield create_container(session)


# ── Synchronous engine for table cleanup ───────────────────────────────

sync_url = _sync(TEST_DATABASE_URL)
cleanup_engine = create_engine(sync_url, pool_pre_ping=True)


ALL_TABLES = [
    "market.stock_prices",
    "market.stock_snapshot",
    "market.ingest_runs",
    "market.financial_metrics",
    "market.data_freshness",
    "market.stock_industry",
    "market.stock_pledge",
    "core.collect_runs",
    "core.event_log",
    "screener.screener_judgements",
    "screener.run_outcomes",
    "screener.screener_runs",
]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch):
    """Clear proxy env vars that break httpx/TestClient."""
    for var in ("ALL_PROXY", "all_proxy", "HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy"):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture(autouse=True)
def _disable_background_tasks(monkeypatch: pytest.MonkeyPatch):
    """Stub background task dispatch in tests.

    后台协程会自开 session 触碰数据库——测试里直接关闭协程，不真正执行。
    """

    def _noop(coro) -> bool:
        coro.close()
        return True

    monkeypatch.setattr("core.background.spawn_bg", _noop)


@pytest.fixture(autouse=True)
def _isolate_ingest_log(monkeypatch: pytest.MonkeyPatch):
    """ingest_log 自开 managed_session（生产 engine）→ 测试期绑定到测试库。

    与 market_sync / screener_schedule 测试同模式：避免单测把审计行写进开发库。
    """
    from contextlib import asynccontextmanager

    from market import ingest_log

    @asynccontextmanager
    async def _test_managed_session():
        async with AsyncSession(bind=test_async_engine, expire_on_commit=False) as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    monkeypatch.setattr(ingest_log, "managed_session", _test_managed_session)


@pytest.fixture(autouse=True)
def _bind_collect_store_to_test_db(monkeypatch: pytest.MonkeyPatch):
    """collect.store 自开 managed_session（生产 engine）→ 测试期绑定到测试库。"""
    from contextlib import asynccontextmanager

    from collect import store as collect_store

    @asynccontextmanager
    async def _test_managed_session():
        async with AsyncSession(bind=test_async_engine, expire_on_commit=False) as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    monkeypatch.setattr(collect_store, "managed_session", _test_managed_session)


@pytest.fixture(autouse=True)
def _isolate_raw_landing(monkeypatch: pytest.MonkeyPatch, tmp_path):
    """单测原始落盘写到每用例临时目录，不污染 backend/data/raw。"""
    monkeypatch.setattr(settings, "RAW_LANDING_DIR", str(tmp_path / "raw"))


@pytest.fixture
def clean_tables():
    """Truncate all project tables before each test.

    Runs in setup (before the app/test starts) so no app-held DB
    transactions/locks can block the TRUNCATE.
    """
    with cleanup_engine.begin() as conn:
        conn.execute(text("SET session_replication_role = 'replica'"))
        conn.execute(text("SET lock_timeout = '5s'"))
        tables = ", ".join(ALL_TABLES)
        conn.execute(text(f"TRUNCATE TABLE {tables} CASCADE"))
        conn.execute(text("SET session_replication_role = 'origin'"))
    yield


@pytest.fixture
def client(clean_tables) -> TestClient:
    """FastAPI synchronous test client with NullPool DB override."""
    app = create_app()
    app.dependency_overrides[get_db] = _get_test_db
    app.dependency_overrides[get_container] = _get_test_container
    with TestClient(app) as c:
        yield c


@pytest.fixture
async def async_client(clean_tables) -> httpx.AsyncClient:
    """Async ASGI client — ignores proxy env vars (ALL_PROXY breaks httpx)."""
    app = create_app()
    app.dependency_overrides[get_db] = _get_test_db
    app.dependency_overrides[get_container] = _get_test_container
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        trust_env=False,
    ) as ac:
        yield ac


@pytest.fixture
async def test_session(clean_tables) -> AsyncGenerator[AsyncSession, None]:
    """Test DB session bound to the isolated test engine — for direct service calls."""
    async for session in _get_test_db():
        yield session
