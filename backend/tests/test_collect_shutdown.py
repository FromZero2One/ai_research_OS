"""collect runner 优雅关闭测试：子进程终止 + interrupted 持久化 + 幂等 event_log。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from collect import runner
from collect.models import CollectRun
from collect.registry import CollectTask
from core.event_log import EventLog


@pytest.fixture(autouse=True)
def _reset_runner(clean_tables):
    runner.reset_state()
    yield
    runner.reset_state()


async def _wait_until(predicate, timeout: float = 8.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("条件等待超时")


async def _events(test_session: AsyncSession, run_id: str) -> list[EventLog]:
    return list(
        (
            await test_session.execute(
                select(EventLog).where(EventLog.entity_id == run_id).order_by(EventLog.id)
            )
        ).scalars()
    )


async def test_shutdown_terminates_script_and_marks_interrupted(
    tmp_path: Path, monkeypatch, test_session: AsyncSession
):
    (tmp_path / "sleep_task.py").write_text(
        "import time\nprint('ready', flush=True)\ntime.sleep(30)\n", encoding="utf-8"
    )
    task = CollectTask(
        id="test_shutdown_script",
        name="关闭脚本",
        category="listing",
        description="",
        kind="script",
        target="sleep_task.py",
    )
    monkeypatch.setattr("collect.registry.COLLECT_TASKS", (task,))
    monkeypatch.setattr("collect.runner.BACKEND_DIR", tmp_path)
    spawned: list[asyncio.Task] = []
    monkeypatch.setattr(
        "collect.runner.background.spawn_bg",
        lambda coro: spawned.append(asyncio.create_task(coro)),
    )

    record = await runner.start_task("test_shutdown_script")
    run_id = record["id"]
    await _wait_until(
        lambda: (
            run_id in runner._procs
            and any("ready" in line for line in runner._runs.get(run_id, {}).get("output", []))
        )
    )
    proc = runner._procs[run_id]

    interrupted = await runner.shutdown()

    assert interrupted == 1
    assert {k: v for k, v in runner._procs.items() if k == run_id} == {}
    await _wait_until(lambda: proc.poll() is not None)
    await asyncio.gather(*spawned)

    record = runner._runs[run_id]
    assert record["status"] == "interrupted"
    assert record["error"] == "服务关闭中断"
    assert any("ready" in line for line in record["output"])

    row = (
        await test_session.execute(select(CollectRun).where(CollectRun.run_id == run_id))
    ).scalar_one()
    assert row.status == "interrupted"
    assert row.error_message == "服务关闭中断"
    assert "ready" in (row.log_tail or "")
    events = await _events(test_session, run_id)
    assert [e.event_type for e in events] == ["collect.interrupted"]
    assert len(await runner.list_runs()) == 1


async def test_shutdown_marks_running_job_interrupted_and_is_idempotent(
    monkeypatch, test_session: AsyncSession
):
    task = CollectTask(
        id="test_shutdown_job",
        name="关闭任务",
        category="scheduler",
        description="",
        kind="job",
        target="daily_pipeline",
    )
    monkeypatch.setattr("collect.registry.COLLECT_TASKS", (task,))
    started = asyncio.Event()

    async def _slow_job(name: str) -> dict:
        started.set()
        await asyncio.sleep(0.2)
        return {"status": "ok", "job": name, "result": {}}

    monkeypatch.setattr("core.scheduler.run_job", _slow_job)
    spawned: list[asyncio.Task] = []
    monkeypatch.setattr(
        "collect.runner.background.spawn_bg",
        lambda coro: spawned.append(asyncio.create_task(coro)),
    )

    record = await runner.start_task("test_shutdown_job")
    run_id = record["id"]
    await asyncio.wait_for(started.wait(), timeout=3)

    assert await runner.shutdown() == 1
    # 再次 shutdown / 后续 _execute 取消时不得重复写终态与 event_log
    assert await runner.shutdown() == 0
    await asyncio.gather(*spawned)

    rec = runner._runs[run_id]
    assert rec["status"] == "interrupted"
    row = (
        await test_session.execute(select(CollectRun).where(CollectRun.run_id == run_id))
    ).scalar_one()
    assert row.status == "interrupted"
    assert row.error_message == "服务关闭中断"
    events = await _events(test_session, run_id)
    assert [e.event_type for e in events] == ["collect.interrupted"]
