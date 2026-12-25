"""Tests for core infrastructure — exceptions, security, config."""

from __future__ import annotations

from fastapi.testclient import TestClient

from core.config import settings
from core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    DuplicateError,
    ExternalServiceError,
    NotFoundError,
    ValidationError,
)


class TestErrorHierarchy:
    """All custom exceptions should work with AIResearchOSError catches."""

    def test_not_found(self):
        e = NotFoundError("Company", "abc-123")
        assert str(e) == "Company not found: abc-123"
        assert e.resource == "Company"
        assert e.id == "abc-123"
        assert isinstance(e, Exception)

    def test_validation_error(self):
        e = ValidationError("Invalid ticker symbol")
        assert str(e) == "Invalid ticker symbol"

    def test_duplicate_error(self):
        e = DuplicateError("Company", "AAPL")
        assert "already exists" in str(e)
        assert "Company" in str(e)

    def test_authentication_error(self):
        e = AuthenticationError()
        assert str(e) == "Not authenticated"

    def test_authorization_error(self):
        e = AuthorizationError()
        assert str(e) == "Insufficient permissions"

    def test_external_service_error(self):
        e = ExternalServiceError("yfinance", "Connection refused")
        assert "yfinance" in str(e)


class TestHealthEndpoint:
    """Quick smoke test — the /health endpoint."""

    def test_health_returns_ok(self, client: TestClient):
        resp = client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["app"] == settings.APP_NAME
        assert "version" in data

    def test_health_not_under_api_prefix(self, client: TestClient):
        """Health endpoint lives at root, not under /api/v1."""
        resp = client.get("/api/v1/health")
        assert resp.status_code == 404


class TestNotFoundHandler:
    """API should return structured 404s."""

    def test_unknown_route_returns_404(self, client: TestClient):
        resp = client.get("/api/v1/nonexistent")
        assert resp.status_code == 404
        data = resp.json()
        assert "detail" in data or "error" in data


class TestSchedulerJobs:
    """性能快照任务已随模块删除 — 调度器不应再注册它。"""

    def test_no_performance_snapshot_job(self):
        from pathlib import Path

        import core.scheduler

        source = Path(core.scheduler.__file__).read_text(encoding="utf-8")
        assert "performance_snapshot" not in source


class TestScreenerScheduleFailure:
    """定时选股失败路径：仅记日志，不抛异常，不做任何 Webhook 推送。"""

    async def test_failure_returns_failed_without_raising(self, monkeypatch, test_session):
        from sqlalchemy import delete

        from core.database import managed_session
        from pipeline.screener_schedule import scheduled_screener_update
        from screener.models import ScreenerRun

        # 清掉测试库里残留的进行中 run，避免调度被跳过
        async with managed_session() as db:
            await db.execute(delete(ScreenerRun))
            await db.commit()

        # 定时选股失败路径测试使用仍启用的 value（深度价值）
        monkeypatch.setattr(settings, "SCREENER_SCHEDULE_PRESETS", "value")

        async def boom(db, payload, enqueue=False):
            raise RuntimeError("模拟选股失败")

        monkeypatch.setattr("screener.service.trigger_run", boom)

        result = await scheduled_screener_update()
        entry = result["presets"]["value"]
        assert entry["status"] == "failed"
        assert "模拟选股失败" in entry["error"]
        assert "notification" not in entry and "webhook" not in entry

    async def test_disabled_preset_skipped_by_schedule(self, monkeypatch, test_session):
        """v4-T5 联动：调度配置引用已禁用预设 → skipped（非 failed）。"""
        import contextlib

        from pipeline.screener_schedule import scheduled_screener_update

        # scheduled_screener_update 内部自开 managed_session（会连开发库+
        # 跨事件循环）——绑定到 test engine 的 session，与 market_sync 测试同模式
        @contextlib.asynccontextmanager
        async def _test_managed_session():
            yield test_session
            await test_session.commit()

        import pipeline.screener_schedule as schedule_mod

        monkeypatch.setattr(schedule_mod, "managed_session", _test_managed_session)
        # 注意：测试库有 test_screener_api 建的 core tag 自建预设（active），
        # 不能用 core——star（科创板）无种子预设也无自建，稳定返回「未找到启用的预设」
        monkeypatch.setattr(settings, "SCREENER_SCHEDULE_PRESETS", "star")

        result = await scheduled_screener_update()
        entry = result["presets"]["star"]
        assert entry["status"] == "skipped"
        assert "未找到启用的预设" in entry["reason"]

    def test_schedule_module_has_no_notify_dependency(self):
        from pathlib import Path

        import pipeline.screener_schedule

        source = Path(pipeline.screener_schedule.__file__).read_text(encoding="utf-8")
        assert "notify" not in source and "webhook" not in source.lower()


class TestBackgroundTasks:
    async def test_cancel_all_cancels_tracked_tasks(self):
        import asyncio
        from contextlib import suppress

        from core import background

        started = asyncio.Event()
        cancelled = asyncio.Event()

        async def _long():
            started.set()
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                cancelled.set()
                raise

        task = asyncio.create_task(_long())
        background._BG_TASKS.add(task)
        task.add_done_callback(background._on_done)
        try:
            await started.wait()
            assert background.active_count() == 1

            n = await background.cancel_all(timeout=1.0)

            assert n == 1
            assert cancelled.is_set()
            with suppress(asyncio.CancelledError):
                await task
            assert background.active_count() == 0
        finally:
            if not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            background._BG_TASKS.discard(task)

    async def test_cancel_all_returns_on_timeout_with_stubborn_task(self):
        import asyncio
        from contextlib import suppress

        from core import background

        started = asyncio.Event()

        async def _stubborn():
            started.set()
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                await asyncio.sleep(10)

        task = asyncio.create_task(_stubborn())
        background._BG_TASKS.add(task)
        task.add_done_callback(background._on_done)
        try:
            await started.wait()
            loop = asyncio.get_running_loop()
            t0 = loop.time()

            n = await background.cancel_all(timeout=0.05)

            assert n == 1
            assert loop.time() - t0 < 1.0
            assert background.active_count() == 0
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            background._BG_TASKS.discard(task)

    async def test_cancel_all_with_no_tasks_returns_zero(self):
        from core import background

        assert await background.cancel_all(timeout=0.1) == 0
