"""Scheduler observability tests — failure audit trail + last_result exposure."""

from __future__ import annotations

import pytest

from core import scheduler

pytestmark = pytest.mark.fast


@pytest.mark.asyncio
async def test_job_failure_recorded_in_event_log(monkeypatch):
    """A failing job writes an audit event (scheduler job failures must not
    be silently swallowed — historical lesson: silent breaks can persist)."""
    recorded: list[dict] = []

    class _FakeEventLogger:
        def __init__(self, session):
            pass

        async def record(self, **kwargs):
            recorded.append(kwargs)

    import contextlib

    @contextlib.asynccontextmanager
    async def _fake_managed_session():
        yield object()  # session unused by the fake logger

    monkeypatch.setattr(scheduler, "EventLogger", _FakeEventLogger)
    monkeypatch.setattr(scheduler, "managed_session", _fake_managed_session)

    async def _boom():
        raise RuntimeError("sina API broken")

    scheduler.register_job("test_failing_job", _boom)
    try:
        result = await scheduler.run_job("test_failing_job")
    finally:
        scheduler._jobs.pop("test_failing_job", None)

    assert result["status"] == "error"
    assert len(recorded) == 1
    assert recorded[0]["event_type"] == "job_failed"
    assert recorded[0]["source"] == "scheduler"
    assert "test_failing_job" in (recorded[0]["summary"] or "")


@pytest.mark.asyncio
async def test_last_result_exposed_in_status(monkeypatch):
    """get_scheduler_status exposes last run outcome per job."""

    async def _ok():
        return {"rows": 1}

    scheduler.register_job("test_ok_job", _ok)
    try:
        await scheduler.run_job("test_ok_job")
    finally:
        scheduler._jobs.pop("test_ok_job", None)

    status = scheduler.get_scheduler_status()
    last = status.get("last_results", {}).get("test_ok_job")
    assert last is not None
    assert last["status"] == "ok"
    assert last["duration_ms"] >= 0


def test_add_job_sets_single_instance():
    """add_job must pass max_instances=1 + coalesce=True so an over-running
    job never overlaps its next trigger."""
    import inspect

    src = inspect.getsource(scheduler._add_cron_job)
    assert "max_instances=1" in src
    assert "coalesce=True" in src


@pytest.mark.asyncio
async def test_daily_pipeline_runs_stages_in_order(monkeypatch):
    """统一管道顺序：行情日更 → 财务刷新 → 选股。"""
    from pipeline import data_pipeline

    order: list[str] = []

    async def _market():
        order.append("market")
        return {"status": "ok", "rows": 3}

    async def _financial():
        order.append("financial")
        return {"report_date": "20260630", "families": {}}

    async def _screener():
        order.append("screener")
        return {"presets": {}}

    monkeypatch.setattr(data_pipeline, "market_data_update", _market)
    monkeypatch.setattr(data_pipeline, "financial_data_update", _financial)
    monkeypatch.setattr(data_pipeline, "scheduled_screener_update", _screener)

    result = await data_pipeline.run_daily_pipeline()

    assert order == ["market", "financial", "screener"]
    assert result["status"] == "ok"
    assert result["stages"]["market"]["rows"] == 3
    assert result["stages"]["screener"] == {"presets": {}}


@pytest.mark.asyncio
async def test_daily_pipeline_aborts_on_market_failure(monkeypatch):
    """行情日更抛异常（已写 freshness error）→ 不跑财务/选股，异常交调度审计。"""
    from pipeline import data_pipeline

    called: list[str] = []

    async def _market():
        called.append("market")
        raise RuntimeError("sina down")

    async def _financial():
        called.append("financial")
        return {}

    async def _screener():
        called.append("screener")
        return {}

    monkeypatch.setattr(data_pipeline, "market_data_update", _market)
    monkeypatch.setattr(data_pipeline, "financial_data_update", _financial)
    monkeypatch.setattr(data_pipeline, "scheduled_screener_update", _screener)

    with pytest.raises(RuntimeError, match="sina down"):
        await data_pipeline.run_daily_pipeline()

    assert called == ["market"]


@pytest.mark.asyncio
async def test_daily_pipeline_aborts_when_market_skipped(monkeypatch):
    """行情日更跳过（空快照/无交易日）→ 中止管道并抛错，选股不跑在旧数据上。"""
    from pipeline import data_pipeline

    called: list[str] = []

    async def _market():
        called.append("market")
        return {"status": "skipped", "reason": "empty_snapshot"}

    async def _financial():
        called.append("financial")
        return {}

    async def _screener():
        called.append("screener")
        return {}

    monkeypatch.setattr(data_pipeline, "market_data_update", _market)
    monkeypatch.setattr(data_pipeline, "financial_data_update", _financial)
    monkeypatch.setattr(data_pipeline, "scheduled_screener_update", _screener)

    with pytest.raises(RuntimeError, match="empty_snapshot"):
        await data_pipeline.run_daily_pipeline()

    assert called == ["market"]


@pytest.mark.asyncio
async def test_daily_pipeline_screens_after_partial_financial_failure(monkeypatch):
    """财务单族失败已隔离（不抛异常、freshness 记 error），行情成功后选股照常跑。"""
    from pipeline import data_pipeline

    called: list[str] = []

    async def _market():
        called.append("market")
        return {"status": "ok", "rows": 1}

    async def _financial():
        called.append("financial")
        return {"report_date": "20260630", "families": {"yjbb": {"status": "failed"}}}

    async def _screener():
        called.append("screener")
        return {"presets": {}}

    monkeypatch.setattr(data_pipeline, "market_data_update", _market)
    monkeypatch.setattr(data_pipeline, "financial_data_update", _financial)
    monkeypatch.setattr(data_pipeline, "scheduled_screener_update", _screener)

    result = await data_pipeline.run_daily_pipeline()

    assert called == ["market", "financial", "screener"]
    assert result["status"] == "ok"


def test_start_scheduler_registers_single_pipeline_cron(monkeypatch):
    """调度器只挂统一管道与 outcomes_backfill 两个 cron，不再分别挂三个错序任务。"""
    from core.config import settings

    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(scheduler, "_add_cron_job", lambda name, cron: calls.append((name, cron)))
    monkeypatch.setattr(scheduler, "_scheduler", None)

    scheduler.start_scheduler()

    assert [name for name, _ in calls] == ["daily_pipeline", "outcomes_backfill"]
    assert dict(calls)["daily_pipeline"] == settings.DAILY_PIPELINE_SCHEDULE
    assert dict(calls)["outcomes_backfill"] == settings.OUTCOMES_BACKFILL_SCHEDULE
