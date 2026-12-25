"""选股僵尸 run 收敛：活跃 pending/screening → failed + event_log + 释放活跃索引。"""

from __future__ import annotations

from sqlalchemy import select

from core.event_log import EventLog
from screener.models import ScreenerRun
from screener.recovery import fail_active_runs, recover_interrupted_runs


def _run(status: str, **extra) -> ScreenerRun:
    return ScreenerRun(
        status=status,
        criteria_hash="h",
        criteria_text="t",
        mode="presets",
        **extra,
    )


async def test_recover_interrupted_runs_marks_active_failed_and_frees_index(test_session):
    pending = _run("pending")
    screening = _run("screening")
    completed = _run("completed")
    test_session.add_all([pending, screening, completed])
    await test_session.commit()

    ids = await recover_interrupted_runs(session=test_session)
    await test_session.flush()

    assert sorted(ids) == sorted([str(pending.id), str(screening.id)])
    rows = {r.id: r for r in (await test_session.execute(select(ScreenerRun))).scalars().all()}
    for run_id in (pending.id, screening.id):
        row = rows[run_id]
        assert row.status == "failed"
        assert "服务重启中断" in (row.error or "")
        assert row.finished_at is not None
    assert rows[completed.id].status == "completed"
    assert rows[completed.id].error is None

    events = list(
        (
            await test_session.execute(
                select(EventLog).where(EventLog.event_type == "screener.failed")
            )
        ).scalars()
    )
    assert len(events) == 2
    assert {e.entity_id for e in events} == {str(pending.id), str(screening.id)}
    assert all(e.source == "screener" for e in events)
    assert all((e.payload or {}).get("reason") == "服务重启中断" for e in events)

    # 活跃部分唯一索引已释放：可以插入新的 pending run
    new_run = _run("pending")
    test_session.add(new_run)
    await test_session.flush()
    assert new_run.id is not None


async def test_fail_active_runs_uses_reason_and_preserves_existing_error(test_session):
    pending = _run("pending")
    with_error = _run("screening", error="已有错误")
    test_session.add_all([pending, with_error])
    await test_session.commit()

    ids = await fail_active_runs("服务关闭中断", session=test_session)
    await test_session.flush()

    assert sorted(ids) == sorted([str(pending.id), str(with_error.id)])
    rows = {r.id: r for r in (await test_session.execute(select(ScreenerRun))).scalars().all()}
    assert rows[pending.id].status == "failed"
    assert rows[pending.id].error == "服务关闭中断"
    assert rows[with_error.id].status == "failed"
    assert rows[with_error.id].error == "已有错误"
    events = list(
        (
            await test_session.execute(
                select(EventLog).where(EventLog.event_type == "screener.failed")
            )
        ).scalars()
    )
    assert all((e.payload or {}).get("reason") == "服务关闭中断" for e in events)
