"""选股活跃运行收敛（应用启动/关闭恢复）。

把遗留 ``pending`` / ``screening`` 的选股运行标为 ``failed`` 并写 ``core.event_log``，
释放 ``screener_runs`` 的活跃部分唯一索引（重启后可继续触发新 run）。
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import managed_session
from core.event_service import EventLogger
from screener.models import ScreenerRun

_ACTIVE_STATUSES = ("pending", "screening")


async def _fail_active(db: AsyncSession, reason: str) -> list[str]:
    rows = list(
        (await db.execute(select(ScreenerRun).where(ScreenerRun.status.in_(_ACTIVE_STATUSES))))
        .scalars()
        .all()
    )
    finished_at = datetime.now(UTC).isoformat()
    ids: list[str] = []
    for run in rows:
        run.status = "failed"
        run.error = run.error or reason
        run.finished_at = finished_at
        await EventLogger(db).record(
            source="screener",
            event_type="screener.failed",
            entity_type="screener_run",
            entity_id=str(run.id),
            summary=f"选股运行失败（{reason}）: {run.id}",
            payload={"reason": reason, "run_id": str(run.id)},
        )
        ids.append(str(run.id))
    await db.flush()
    return ids


async def fail_active_runs(reason: str, *, session: AsyncSession | None = None) -> list[str]:
    """把活跃 pending/screening 运行标 failed 并写 event_log。

    不传 session 时使用独立事务并自动提交；传入 session 时不提交由调用方处理。
    """
    if session is not None:
        return await _fail_active(session, reason)
    async with managed_session() as db:
        return await _fail_active(db, reason)


async def recover_interrupted_runs(*, session: AsyncSession | None = None) -> list[str]:
    """应用启动恢复：残留活跃选股运行标 failed（原因「服务重启中断」）。"""
    return await fail_active_runs("服务重启中断", session=session)
