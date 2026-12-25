"""数据采集模块测试：注册表完整性 + 运行器生命周期 + 持久化 + API。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from collect import runner
from collect.models import CollectRun
from collect.registry import COLLECT_TASKS, CollectTask, get_task
from core.event_log import EventLog

BACKEND_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _reset_runner(clean_tables):
    runner.reset_state()
    yield
    runner.reset_state()


async def _events(test_session: AsyncSession, run_id: str) -> list[EventLog]:
    return list(
        (
            await test_session.execute(
                select(EventLog).where(EventLog.entity_id == run_id).order_by(EventLog.id)
            )
        ).scalars()
    )


async def _run_row(test_session: AsyncSession, run_id: str) -> CollectRun:
    return (
        await test_session.execute(select(CollectRun).where(CollectRun.run_id == run_id))
    ).scalar_one()


def test_registry_scripts_exist_and_ids_unique():
    ids = [t.id for t in COLLECT_TASKS]
    assert len(ids) == len(set(ids))
    assert {"daily_pipeline", "ingest_listing_dates", "rebuild_price_table"} <= set(ids)
    for task in COLLECT_TASKS:
        assert get_task(task.id) is task
        if task.kind in ("script", "manual"):
            assert (BACKEND_DIR / task.target).is_file(), task.target


def test_list_tasks_api(client):
    resp = client.get("/api/v1/collect/tasks")
    assert resp.status_code == 200
    body = resp.json()
    assert "scheduler" in body["categories"]
    tasks = {t["id"]: t for t in body["tasks"]}
    assert tasks["daily_pipeline"]["kind"] == "job"
    assert tasks["ingest_listing_dates"]["kind"] == "script"
    assert tasks["rebuild_price_table"]["kind"] == "manual"
    assert tasks["rebuild_price_table"]["manual_commands"]
    assert tasks["ingest_listing_dates"]["latest_run"] is None
    assert tasks["ingest_listing_dates"]["running"] is False


def test_run_unknown_and_manual_task(client):
    assert client.post("/api/v1/collect/tasks/nope/run").status_code == 404
    resp = client.post("/api/v1/collect/tasks/rebuild_price_table/run")
    assert resp.status_code == 422


async def test_script_task_lifecycle(tmp_path, monkeypatch, test_session: AsyncSession):
    (tmp_path / "echo_task.py").write_text(
        "import sys\nprint('hello collect')\nprint('warn line', file=sys.stderr)\n",
        encoding="utf-8",
    )
    task = CollectTask(
        id="test_echo",
        name="回声脚本",
        category="listing",
        description="",
        kind="script",
        target="echo_task.py",
    )
    monkeypatch.setattr("collect.registry.COLLECT_TASKS", (task,))
    monkeypatch.setattr("collect.runner.BACKEND_DIR", tmp_path)
    spawned: list[asyncio.Task] = []
    monkeypatch.setattr(
        "collect.runner.background.spawn_bg",
        lambda coro: spawned.append(asyncio.create_task(coro)),
    )
    record = await runner.start_task("test_echo")
    assert record["status"] == "running"
    assert record["task_name"] == "回声脚本"
    await asyncio.gather(*spawned)
    done = await runner.get_run(record["id"])
    assert done["status"] == "success"
    assert done["exit_code"] == 0
    assert done["duration_ms"] is not None
    assert any("hello collect" in line for line in done["output"])
    assert any("warn line" in line for line in done["output"])
    tasks = await runner.list_tasks()
    assert tasks[0]["latest_run"]["status"] == "success"
    assert tasks[0]["running"] is False
    runs = await runner.list_runs()
    assert runs[0]["id"] == record["id"]
    assert "output" not in runs[0]

    row = await _run_row(test_session, record["id"])
    assert row.status == "success"
    assert row.task_id == "test_echo"
    assert row.exit_code == 0
    assert "hello collect" in (row.log_tail or "")
    assert "warn line" in (row.log_tail or "")
    assert row.output_truncated is False
    assert row.finished_at is not None
    events = await _events(test_session, record["id"])
    assert [e.event_type for e in events] == ["collect.completed"]


async def test_job_task_lifecycle(monkeypatch, test_session: AsyncSession):
    task = CollectTask(
        id="test_job",
        name="调度任务测试",
        category="scheduler",
        description="",
        kind="job",
        target="daily_pipeline",
    )
    monkeypatch.setattr("collect.registry.COLLECT_TASKS", (task,))

    async def _fake_run_job(name: str) -> dict:
        assert name == "daily_pipeline"
        return {"status": "ok", "job": name, "result": {"status": "ok"}}

    monkeypatch.setattr("core.scheduler.run_job", _fake_run_job)
    spawned: list[asyncio.Task] = []
    monkeypatch.setattr(
        "collect.runner.background.spawn_bg",
        lambda coro: spawned.append(asyncio.create_task(coro)),
    )
    record = await runner.start_task("test_job")
    await asyncio.gather(*spawned)
    done = await runner.get_run(record["id"])
    assert done["status"] == "success"
    assert any("daily_pipeline" in line for line in done["output"])

    # 调度任务运行中不允许取消（job 无法中断）
    async def _slow_job(name: str) -> dict:
        await asyncio.sleep(0.2)
        return {"status": "error", "job": name, "message": "boom"}

    monkeypatch.setattr("core.scheduler.run_job", _slow_job)
    spawned.clear()
    record = await runner.start_task("test_job")
    with pytest.raises(RuntimeError, match="无法中断"):
        await runner.cancel_run(record["id"])
    await asyncio.gather(*spawned)
    done = await runner.get_run(record["id"])
    assert done["status"] == "failed"
    assert done["error"] == "boom"
    row = await _run_row(test_session, record["id"])
    assert row.status == "failed"
    assert row.error_message == "boom"
    events = await _events(test_session, record["id"])
    assert [e.event_type for e in events] == ["collect.failed"]


async def test_script_task_failure_and_missing(tmp_path, monkeypatch, test_session):
    (tmp_path / "fail_task.py").write_text(
        "import sys\nprint('boom')\nsys.exit(3)\n", encoding="utf-8"
    )
    task = CollectTask(
        id="test_fail",
        name="失败脚本",
        category="listing",
        description="",
        kind="script",
        target="fail_task.py",
    )
    monkeypatch.setattr("collect.registry.COLLECT_TASKS", (task,))
    monkeypatch.setattr("collect.runner.BACKEND_DIR", tmp_path)
    spawned: list[asyncio.Task] = []
    monkeypatch.setattr(
        "collect.runner.background.spawn_bg",
        lambda coro: spawned.append(asyncio.create_task(coro)),
    )
    record = await runner.start_task("test_fail")
    await asyncio.gather(*spawned)
    done = await runner.get_run(record["id"])
    assert done["status"] == "failed"
    assert done["exit_code"] == 3
    assert "3" in (done["error"] or "")
    assert any("boom" in line for line in done["output"])
    row = await _run_row(test_session, record["id"])
    assert row.status == "failed"
    assert row.exit_code == 3
    assert "boom" in (row.log_tail or "")

    # 脚本不存在 → 失败而非抛异常
    missing = CollectTask(
        id="test_missing",
        name="缺失脚本",
        category="listing",
        description="",
        kind="script",
        target="no_such_script.py",
    )
    monkeypatch.setattr("collect.registry.COLLECT_TASKS", (missing,))
    spawned.clear()
    record = await runner.start_task("test_missing")
    await asyncio.gather(*spawned)
    done = await runner.get_run(record["id"])
    assert done["status"] == "failed"
    assert "不存在" in (done["error"] or "")
    row = await _run_row(test_session, record["id"])
    assert row.status == "failed"


async def test_runs_survive_memory_reset_and_detail_restores_output(
    tmp_path, monkeypatch, test_session: AsyncSession
):
    (tmp_path / "echo_task.py").write_text(
        "print('persist line 1')\nprint('persist line 2')\n", encoding="utf-8"
    )
    task = CollectTask(
        id="test_persist",
        name="持久化脚本",
        category="listing",
        description="",
        kind="script",
        target="echo_task.py",
    )
    monkeypatch.setattr("collect.registry.COLLECT_TASKS", (task,))
    monkeypatch.setattr("collect.runner.BACKEND_DIR", tmp_path)
    spawned: list[asyncio.Task] = []
    monkeypatch.setattr(
        "collect.runner.background.spawn_bg",
        lambda coro: spawned.append(asyncio.create_task(coro)),
    )
    record = await runner.start_task("test_persist")
    await asyncio.gather(*spawned)

    runner.reset_state()  # 模拟进程重启：内存清空，DB 仍在

    runs = await runner.list_runs()
    assert [r["id"] for r in runs] == [record["id"]]
    detail = await runner.get_run(record["id"])
    assert detail is not None
    assert detail["status"] == "success"
    assert any("persist line 1" in line for line in detail["output"])
    assert any("persist line 2" in line for line in detail["output"])
    assert detail["output_truncated"] is False
    tasks = await runner.list_tasks()
    assert tasks[0]["latest_run"]["id"] == record["id"]
    assert tasks[0]["running"] is False


async def test_cancel_running_script_records_cancelled(
    tmp_path, monkeypatch, test_session: AsyncSession
):
    (tmp_path / "sleep_task.py").write_text(
        "import time\nprint('ready', flush=True)\ntime.sleep(30)\n", encoding="utf-8"
    )
    task = CollectTask(
        id="test_cancel",
        name="可取消脚本",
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
    record = await runner.start_task("test_cancel")
    for _ in range(100):
        rec = runner._runs.get(record["id"])
        if rec and record["id"] in runner._procs and rec["output"]:
            break
        await asyncio.sleep(0.05)
    assert record["id"] in runner._procs

    current = await runner.cancel_run(record["id"])
    assert current["id"] == record["id"]
    await asyncio.gather(*spawned)

    done = await runner.get_run(record["id"])
    assert done["status"] == "cancelled"
    row = await _run_row(test_session, record["id"])
    assert row.status == "cancelled"
    assert row.error_message == "已取消"
    events = await _events(test_session, record["id"])
    assert [e.event_type for e in events] == ["collect.cancelled"]
