"""采集审计日志写入 — ``market.ingest_runs``。

每次外部采集（快照 / 财务 6 数据集 / 历史日线批）记一行：来源、数据集、
业务日、起止时间、状态、行数、原始文件路径与内容哈希、错误摘要。

写入是「尽力而为」：使用独立短事务（``managed_session``），失败只告警，
绝不拖垮或回滚主数据流程。
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from core.database import managed_session
from core.logging import logger

INGEST_STATUS = frozenset({"running", "ok", "failed", "rejected"})


async def record_ingest_run(
    *,
    source: str,
    dataset: str,
    trade_date: date | None,
    started_at: datetime,
    finished_at: datetime | None = None,
    status: str,
    row_count: int | None = None,
    content_hash: str | None = None,
    file_path: str | None = None,
    error_message: str | None = None,
) -> None:
    """写一行采集审计；任何异常（含 DB 不可用）只 warning，不向上抛。"""
    from market.models import IngestRun

    finished = finished_at or datetime.now(UTC)
    if started_at.tzinfo is None:
        started_at = started_at.replace(tzinfo=UTC)
    if finished.tzinfo is None:
        finished = finished.replace(tzinfo=UTC)
    try:
        async with managed_session() as db:
            db.add(
                IngestRun(
                    source=source,
                    dataset=dataset,
                    trade_date=trade_date,
                    started_at=started_at,
                    finished_at=finished,
                    status=status,
                    row_count=row_count,
                    content_hash=content_hash,
                    file_path=file_path,
                    error_message=error_message[:300] if error_message else None,
                )
            )
            await db.flush()
    except Exception as e:  # noqa: BLE001 — 审计写入失败不得影响主流程
        logger.warning("写入 ingest_runs 失败（%s/%s）: %s", source, dataset, e)
