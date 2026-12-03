"""Scheduler observability tests — failure audit trail + last_result exposure."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.fast

import pytest

from core import scheduler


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
