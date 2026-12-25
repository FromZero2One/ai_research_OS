"""``core.collect_runs`` 持久化读写、日志尾与终态审计。

内存中的 runner 记录只保留实时 output 与进程句柄；运行的权威记录在 DB。
每次写操作使用独立短事务（``managed_session``），终态更新与 ``core.event_log``
写入在同一事务内完成。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from collect.models import CollectRun
from core.database import managed_session
from core.event_service import EventLogger

LOG_TAIL_MAX_CHARS = 8000

FINAL_EVENT_TYPES: dict[str, str] = {
    "success": "collect.completed",
    "failed": "collect.failed",
    "cancelled": "collect.cancelled",
    "interrupted": "collect.interrupted",
}


def truncate_log_tail(output: list[str], *, max_chars: int = LOG_TAIL_MAX_CHARS) -> str:
    """把实时 output 行列表截成最后 ``max_chars`` 字符的文本（用于落库 log_tail）。"""
    if not output or max_chars <= 0:
        return ""
    return "\n".join(output)[-max_chars:]


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def _summary(row: CollectRun) -> dict[str, Any]:
    return {
        "id": row.run_id,
        "task_id": row.task_id,
        "task_name": row.task_name,
        "kind": row.kind,
        "status": row.status,
        "started_at": _iso(row.started_at),
        "finished_at": _iso(row.finished_at),
        "duration_ms": row.duration_ms,
        "exit_code": row.exit_code,
        "error": row.error_message,
    }


async def insert_run(
    *,
    run_id: str,
    task_id: str,
    task_name: str,
    kind: str,
    started_at: datetime,
    status: str = "running",
) -> None:
    """开始运行时插入一行（log_tail 为空，终态再写日志尾）。"""
    async with managed_session() as db:
        db.add(
            CollectRun(
                run_id=run_id,
                task_id=task_id,
                task_name=task_name,
                kind=kind,
                status=status,
                started_at=started_at,
                log_tail="",
                output_truncated=False,
            )
        )
        await db.flush()


async def finalize_run(
    *,
    run_id: str,
    task_id: str,
    kind: str,
    status: str,
    finished_at: datetime,
    duration_ms: int | None,
    exit_code: int | None,
    error_message: str | None,
    log_tail: str,
    output_truncated: bool,
) -> None:
    """终态更新运行行，并在同一事务写 core.event_log。"""
    async with managed_session() as db:
        row = (
            await db.execute(select(CollectRun).where(CollectRun.run_id == run_id))
        ).scalar_one_or_none()
        if row is None:
            return
        row.status = status
        row.finished_at = finished_at
        row.duration_ms = duration_ms
        row.exit_code = exit_code
        row.error_message = error_message
        row.log_tail = log_tail
        row.output_truncated = output_truncated
        await db.flush()
        await EventLogger(db).record(
            source="collect",
            event_type=FINAL_EVENT_TYPES.get(status, f"collect.{status}"),
            entity_type="collect_run",
            entity_id=run_id,
            summary=f"采集运行 {task_id}: {status}",
            payload={
                "run_id": run_id,
                "task_id": task_id,
                "kind": kind,
                "status": status,
                "exit_code": exit_code,
                "duration_ms": duration_ms,
            },
        )
        await db.flush()


async def list_run_summaries(limit: int = 20) -> list[dict[str, Any]]:
    """最近的运行摘要（按 started_at 倒序，不含 output）。"""
    async with managed_session() as db:
        rows = (
            (
                await db.execute(
                    select(CollectRun).order_by(CollectRun.started_at.desc()).limit(limit)
                )
            )
            .scalars()
            .all()
        )
        return [_summary(row) for row in rows]


async def latest_run_by_task() -> dict[str, dict[str, Any]]:
    """每个 task_id 最近一条运行摘要（不含 output）。"""
    async with managed_session() as db:
        rows = (
            (await db.execute(select(CollectRun).order_by(CollectRun.started_at.desc())))
            .scalars()
            .all()
        )
        latest: dict[str, dict[str, Any]] = {}
        for row in rows:
            latest.setdefault(row.task_id, _summary(row))
        return latest


async def get_run_detail(run_id: str) -> dict[str, Any] | None:
    """单次运行详情：summary + 从 log_tail 恢复 output 列表。"""
    async with managed_session() as db:
        row = (
            await db.execute(select(CollectRun).where(CollectRun.run_id == run_id))
        ).scalar_one_or_none()
        if row is None:
            return None
        data = _summary(row)
        data["output"] = (row.log_tail or "").splitlines()
        data["output_truncated"] = bool(row.output_truncated)
        return data


async def _recover_stale(db: AsyncSession, reason: str) -> list[str]:
    rows = list(
        (await db.execute(select(CollectRun).where(CollectRun.status == "running"))).scalars()
    )
    now = datetime.now(UTC)
    ids: list[str] = []
    for row in rows:
        row.status = "interrupted"
        row.finished_at = now
        row.error_message = reason
        await EventLogger(db).record(
            source="collect",
            event_type="collect.interrupted",
            entity_type="collect_run",
            entity_id=row.run_id,
            summary=f"采集运行 {row.task_id}: interrupted（{reason}）",
            payload={
                "run_id": row.run_id,
                "task_id": row.task_id,
                "kind": row.kind,
                "status": "interrupted",
                "reason": reason,
            },
        )
        ids.append(row.run_id)
    await db.flush()
    return ids


async def recover_stale_running(
    reason: str = "服务重启中断", *, session: AsyncSession | None = None
) -> list[str]:
    """把残留 ``running`` 运行标为 ``interrupted`` 并写 event_log。

    不传 session 时使用独立事务并自动提交；传入 session 时不提交，由调用方处理。
    """
    if session is not None:
        return await _recover_stale(session, reason)
    async with managed_session() as db:
        return await _recover_stale(db, reason)
