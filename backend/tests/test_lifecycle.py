"""应用 lifespan 集成测试：启动收敛 + 优雅关闭（真实 create_app + 测试库）。"""

from __future__ import annotations

import asyncio
import datetime as dt
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from api.app import create_app
from collect import runner as collect_runner
from collect import store as collect_store
from collect.models import CollectRun
from core import background
from core.config import settings
from core.event_log import EventLog
from screener import recovery
from screener.models import ScreenerRun
from tests.conftest import test_async_engine


@pytest.fixture(autouse=True)
def _reset_lifecycle_state(clean_tables):
    collect_runner.reset_state()
    yield
    collect_runner.reset_state()


def _patch_test_db(monkeypatch):
    @asynccontextmanager
    async def _test_managed_session():
        async with AsyncSession(bind=test_async_engine, expire_on_commit=False) as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    monkeypatch.setattr(recovery, "managed_session", _test_managed_session)
    monkeypatch.setattr(collect_store, "managed_session", _test_managed_session)


def _screener_run(status: str, **extra) -> ScreenerRun:
    return ScreenerRun(
        status=status,
        criteria_hash="h",
        criteria_text="t",
        mode="presets",
        **extra,
    )


async def _seed_startup_state() -> tuple[str, str]:
    async with AsyncSession(bind=test_async_engine, expire_on_commit=False) as session:
        pending = _screener_run("pending")
        completed = _screener_run("completed")
        stale_collect = CollectRun(
            run_id="stale-collect-1",
            task_id="ingest_listing_dates",
            task_name="证券列表",
            kind="script",
            status="running",
            started_at=dt.datetime.now(dt.UTC),
            log_tail="",
            output_truncated=False,
        )
        session.add_all([pending, completed, stale_collect])
        await session.commit()
        return str(pending.id), str(completed.id)


async def _startup_results() -> dict:
    async with AsyncSession(bind=test_async_engine, expire_on_commit=False) as session:
        runs = {str(r.id): r for r in (await session.execute(select(ScreenerRun))).scalars().all()}
        collect_rows = (await session.execute(select(CollectRun))).scalars().all()
        events = list((await session.execute(select(EventLog))).scalars().all())
        return {"screener": runs, "collect": collect_rows, "events": events}


async def _insert_active_screener() -> str:
    async with AsyncSession(bind=test_async_engine, expire_on_commit=False) as session:
        run = _screener_run("pending")
        session.add(run)
        await session.commit()
        return str(run.id)


async def _shutdown_results(active_id: str) -> dict:
    async with AsyncSession(bind=test_async_engine, expire_on_commit=False) as session:
        run = (
            await session.execute(select(ScreenerRun).where(ScreenerRun.id == active_id))
        ).scalar_one()
        collect_rows = (await session.execute(select(CollectRun))).scalars().all()
        events = list(
            (
                await session.execute(select(EventLog).where(EventLog.entity_id == active_id))
            ).scalars()
        )
        # 活跃索引已释放：可插入新的 pending run
        fresh = _screener_run("pending")
        session.add(fresh)
        await session.commit()
        return {"run": run, "collect": collect_rows, "events": events}


async def _collect_rows() -> list[CollectRun]:
    async with AsyncSession(bind=test_async_engine, expire_on_commit=False) as session:
        return list((await session.execute(select(CollectRun))).scalars().all())


async def _collect_events(run_id: str) -> list[EventLog]:
    async with AsyncSession(bind=test_async_engine, expire_on_commit=False) as session:
        return list(
            (await session.execute(select(EventLog).where(EventLog.entity_id == run_id))).scalars()
        )


def test_app_startup_recovers_active_screener_and_collect_runs(monkeypatch):
    _patch_test_db(monkeypatch)
    monkeypatch.setattr(settings, "SCHEDULER_ENABLED", False)
    pending_id, completed_id = asyncio.run(_seed_startup_state())

    with TestClient(create_app()):
        pass

    result = asyncio.run(_startup_results())
    screener = result["screener"]
    assert screener[pending_id].status == "failed"
    assert "服务重启中断" in (screener[pending_id].error or "")
    assert screener[pending_id].finished_at is not None
    assert screener[completed_id].status == "completed"
    assert screener[completed_id].error is None

    collect_rows = result["collect"]
    assert len(collect_rows) == 1
    assert collect_rows[0].status == "interrupted"
    assert collect_rows[0].error_message == "服务重启中断"
    assert collect_rows[0].finished_at is not None

    by_type = {e.event_type: e for e in result["events"]}
    assert set(by_type) == {"screener.failed", "collect.interrupted"}
    assert by_type["screener.failed"].entity_id == pending_id
    assert (by_type["screener.failed"].payload or {})["reason"] == "服务重启中断"
    assert by_type["collect.interrupted"].entity_id == "stale-collect-1"


def test_app_shutdown_marks_running_collect_and_active_screener_interrupted(monkeypatch):
    _patch_test_db(monkeypatch)
    monkeypatch.setattr(settings, "SCHEDULER_ENABLED", False)
    cancel_calls: list[float] = []

    async def _fake_cancel_all(timeout: float = 5.0) -> int:
        cancel_calls.append(timeout)
        return 0

    monkeypatch.setattr(background, "cancel_all", _fake_cancel_all)

    with TestClient(create_app()):
        record = asyncio.run(collect_runner.start_task("daily_pipeline"))
        active_id = asyncio.run(_insert_active_screener())

    assert cancel_calls == [5.0]
    assert collect_runner._runs[record["id"]]["status"] == "interrupted"

    result = asyncio.run(_shutdown_results(active_id))
    run = result["run"]
    assert run.status == "failed"
    assert run.error == "服务关闭中断"
    assert run.finished_at is not None
    assert any(
        e.event_type == "screener.failed" and (e.payload or {}).get("reason") == "服务关闭中断"
        for e in result["events"]
    )

    rows = asyncio.run(_collect_rows())
    assert len(rows) == 1
    assert rows[0].run_id == record["id"]
    assert rows[0].status == "interrupted"
    assert rows[0].error_message == "服务关闭中断"
    events = asyncio.run(_collect_events(record["id"]))
    assert [e.event_type for e in events] == ["collect.interrupted"]
