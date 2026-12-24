"""数据采集模块测试：注册表完整性 + 运行器生命周期 + API。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from collect import runner
from collect.registry import COLLECT_TASKS, CollectTask, get_task

BACKEND_DIR = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _reset_runner():
    runner.reset_state()
    yield
    runner.reset_state()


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


async def test_script_task_lifecycle(tmp_path, monkeypatch):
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
    record = runner.start_task("test_echo")
    assert record["status"] == "running"
    await asyncio.gather(*spawned)
    done = runner.get_run(record["id"])
    assert done["status"] == "success"
    assert done["exit_code"] == 0
    assert done["duration_ms"] is not None
    assert any("hello collect" in line for line in done["output"])
    assert any("warn line" in line for line in done["output"])
    tasks = runner.list_tasks()
    assert tasks[0]["latest_run"]["status"] == "success"
    assert tasks[0]["running"] is False
    runs = runner.list_runs()
    assert runs[0]["id"] == record["id"]
    assert "output" not in runs[0]


async def test_job_task_lifecycle(monkeypatch):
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
    record = runner.start_task("test_job")
    await asyncio.gather(*spawned)
    done = runner.get_run(record["id"])
    assert done["status"] == "success"
    assert any("daily_pipeline" in line for line in done["output"])

    # 调度任务运行中不允许取消（job 无法中断）
    async def _slow_job(name: str) -> dict:
        await asyncio.sleep(0.2)
        return {"status": "error", "job": name, "message": "boom"}

    monkeypatch.setattr("core.scheduler.run_job", _slow_job)
    spawned.clear()
    record = runner.start_task("test_job")
    try:
        runner.cancel_run(record["id"])
    except RuntimeError as e:
        assert "无法中断" in str(e)
    else:  # pragma: no cover - 不应到达
        raise AssertionError("运行中的 job 任务不应允许取消")
    await asyncio.gather(*spawned)
    done = runner.get_run(record["id"])
    assert done["status"] == "failed"
    assert done["error"] == "boom"


async def test_script_task_failure_and_missing(tmp_path, monkeypatch):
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
    record = runner.start_task("test_fail")
    await asyncio.gather(*spawned)
    done = runner.get_run(record["id"])
    assert done["status"] == "failed"
    assert done["exit_code"] == 3
    assert "3" in (done["error"] or "")
    assert any("boom" in line for line in done["output"])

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
    record = runner.start_task("test_missing")
    await asyncio.gather(*spawned)
    done = runner.get_run(record["id"])
    assert done["status"] == "failed"
    assert "不存在" in (done["error"] or "")
