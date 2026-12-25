"""collect_runs 持久化层（store）DB 单测：读写 / 日志尾 / 终态事件 / 启动 stale 收敛。"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import select

from collect import store
from collect.models import CollectRun
from core.event_log import EventLog

T0 = dt.datetime(2026, 12, 25, 10, 0, 0, tzinfo=dt.UTC)
T1 = dt.datetime(2026, 12, 25, 10, 0, 5, tzinfo=dt.UTC)


async def _runs(session) -> list[CollectRun]:
    return list((await session.execute(select(CollectRun).order_by(CollectRun.run_id))).scalars())


async def _events(session, event_type: str) -> list[EventLog]:
    return list(
        (await session.execute(select(EventLog).where(EventLog.event_type == event_type))).scalars()
    )


def test_truncate_log_tail_limits_tail():
    assert store.truncate_log_tail([]) == ""
    text = "\n".join(f"line-{i}" for i in range(100))
    tail = store.truncate_log_tail(["line-1", "line-2", "line-3"], max_chars=11)
    assert len(tail) <= 11
    assert tail.endswith("e-2\nline-3") or tail == "e-2\nline-3"
    assert len(store.truncate_log_tail(text.splitlines())) <= store.LOG_TAIL_MAX_CHARS


async def test_insert_and_finalize_run_persists_fields_and_completed_event(test_session):
    await store.insert_run(
        run_id="run-1",
        task_id="daily_pipeline",
        task_name="统一日更管道",
        kind="job",
        started_at=T0,
    )
    await store.finalize_run(
        run_id="run-1",
        task_id="daily_pipeline",
        kind="job",
        status="success",
        finished_at=T1,
        duration_ms=5000,
        exit_code=0,
        error_message=None,
        log_tail="hello\nworld",
        output_truncated=False,
    )

    runs = await _runs(test_session)
    assert len(runs) == 1
    run = runs[0]
    assert run.run_id == "run-1"
    assert run.task_id == "daily_pipeline"
    assert run.task_name == "统一日更管道"
    assert run.kind == "job"
    assert run.status == "success"
    assert run.started_at == T0
    assert run.finished_at == T1
    assert run.duration_ms == 5000
    assert run.exit_code == 0
    assert run.error_message is None
    assert run.log_tail == "hello\nworld"
    assert run.output_truncated is False

    events = await _events(test_session, "collect.completed")
    assert len(events) == 1
    event = events[0]
    assert event.source == "collect"
    assert event.entity_type == "collect_run"
    assert event.entity_id == "run-1"
    assert event.payload is not None
    assert event.payload["task_id"] == "daily_pipeline"
    assert event.payload["status"] == "success"
    assert event.payload["exit_code"] == 0


async def test_finalize_run_maps_terminal_statuses_to_event_types(test_session):
    mapping = {
        "failed": "collect.failed",
        "cancelled": "collect.cancelled",
        "interrupted": "collect.interrupted",
    }
    for idx, (status, event_type) in enumerate(mapping.items()):
        run_id = f"run-map-{idx}"
        await store.insert_run(
            run_id=run_id,
            task_id="echo",
            task_name="回声",
            kind="script",
            started_at=T0,
        )
        await store.finalize_run(
            run_id=run_id,
            task_id="echo",
            kind="script",
            status=status,
            finished_at=T1,
            duration_ms=10,
            exit_code=1 if status == "failed" else None,
            error_message=f"err-{status}",
            log_tail="",
            output_truncated=False,
        )
        events = await _events(test_session, event_type)
        assert len(events) == 1
        assert events[0].entity_id == run_id
        assert events[0].payload["status"] == status


async def test_list_run_summaries_orders_and_limits(test_session):
    for run_id, started in (
        ("run-a", T0),
        ("run-b", T0 + dt.timedelta(seconds=10)),
        ("run-c", T0 + dt.timedelta(seconds=20)),
    ):
        await store.insert_run(
            run_id=run_id,
            task_id=f"task-{run_id}",
            task_name=run_id,
            kind="script",
            started_at=started,
        )

    summaries = await store.list_run_summaries(limit=2)

    assert [s["id"] for s in summaries] == ["run-c", "run-b"]
    first = summaries[0]
    assert set(first) == {
        "id",
        "task_id",
        "task_name",
        "kind",
        "status",
        "started_at",
        "finished_at",
        "duration_ms",
        "exit_code",
        "error",
    }
    assert first["started_at"] == (T0 + dt.timedelta(seconds=20)).isoformat()
    assert first["status"] == "running"
    assert first["error"] is None
    assert "output" not in first


async def test_latest_run_by_task_returns_newest_per_task(test_session):
    rows = (
        ("old-a", "task-a", 0),
        ("new-a", "task-a", 10),
        ("only-b", "task-b", 5),
    )
    for run_id, task_id, offset in rows:
        await store.insert_run(
            run_id=run_id,
            task_id=task_id,
            task_name=task_id,
            kind="script",
            started_at=T0 + dt.timedelta(seconds=offset),
        )

    latest = await store.latest_run_by_task()

    assert set(latest) == {"task-a", "task-b"}
    assert latest["task-a"]["id"] == "new-a"
    assert latest["task-b"]["id"] == "only-b"
    assert "output" not in latest["task-a"]


async def test_get_run_detail_restores_output_from_log_tail(test_session):
    await store.insert_run(
        run_id="run-detail",
        task_id="echo",
        task_name="回声",
        kind="script",
        started_at=T0,
    )
    await store.finalize_run(
        run_id="run-detail",
        task_id="echo",
        kind="script",
        status="success",
        finished_at=T1,
        duration_ms=12,
        exit_code=0,
        error_message=None,
        log_tail="line1\nline2\n中文尾",
        output_truncated=True,
    )

    detail = await store.get_run_detail("run-detail")

    assert detail is not None
    assert detail["id"] == "run-detail"
    assert detail["output"] == ["line1", "line2", "中文尾"]
    assert detail["output_truncated"] is True
    assert await store.get_run_detail("missing") is None


async def test_recover_stale_running_with_explicit_session(test_session):
    await store.insert_run(
        run_id="stale-1", task_id="t1", task_name="T1", kind="script", started_at=T0
    )
    await store.insert_run(
        run_id="stale-2", task_id="t2", task_name="T2", kind="job", started_at=T0
    )
    await store.insert_run(
        run_id="done-1", task_id="t3", task_name="T3", kind="script", started_at=T0
    )
    await store.finalize_run(
        run_id="done-1",
        task_id="t3",
        kind="script",
        status="success",
        finished_at=T1,
        duration_ms=1,
        exit_code=0,
        error_message=None,
        log_tail="",
        output_truncated=False,
    )

    ids = await store.recover_stale_running("服务重启中断", session=test_session)
    await test_session.flush()

    assert sorted(ids) == ["stale-1", "stale-2"]
    runs = {r.run_id: r for r in await _runs(test_session)}
    for run_id in ("stale-1", "stale-2"):
        assert runs[run_id].status == "interrupted"
        assert runs[run_id].error_message == "服务重启中断"
        assert runs[run_id].finished_at is not None
    assert runs["done-1"].status == "success"
    events = await _events(test_session, "collect.interrupted")
    assert sorted(e.entity_id for e in events) == ["stale-1", "stale-2"]


async def test_recover_stale_running_without_session_commits(test_session):
    await store.insert_run(
        run_id="stale-auto", task_id="t", task_name="T", kind="script", started_at=T0
    )

    ids = await store.recover_stale_running("服务重启中断")

    assert ids == ["stale-auto"]
    runs = await _runs(test_session)
    assert runs[0].status == "interrupted"
    assert runs[0].error_message == "服务重启中断"
    assert len(await _events(test_session, "collect.interrupted")) == 1
