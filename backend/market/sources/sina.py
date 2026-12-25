"""新浪数据源适配器（全市场快照；本轮唯一真实适配器）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime

from market.sources.base import SourcePayload

SOURCE = "sina"
DATASET = "market_snapshot"


def build_snapshot_payload(
    rows: list[dict],
    *,
    trade_date: date,
    fetched_at: datetime | None = None,
    meta: dict | None = None,
) -> SourcePayload:
    return SourcePayload(
        source=SOURCE,
        dataset=DATASET,
        trade_date=trade_date,
        rows=list(rows),
        fetched_at=fetched_at or datetime.now(UTC),
        meta=dict(meta or {}),
    )


async def fetch_snapshot_payload(
    rows_fetcher: Callable[[], Awaitable[list[dict]]],
    *,
    trade_date: date,
) -> SourcePayload:
    """调用注入的 rows_fetcher 拉取快照行并包成 SourcePayload（纯可测）。"""
    rows = await rows_fetcher()
    return build_snapshot_payload(rows or [], trade_date=trade_date)


class SinaSnapshotAdapter:
    """新浪全市场快照适配器；fetcher 由调用方注入（生产为 _fetch_snapshot 的闭包）。"""

    source = SOURCE

    def __init__(self, rows_fetcher: Callable[[], Awaitable[list[dict]]]) -> None:
        self._rows_fetcher = rows_fetcher

    async def fetch(self, dataset: str, **kwargs) -> SourcePayload:
        if dataset != DATASET:
            raise ValueError(f"新浪适配器不支持数据集: {dataset!r}")
        trade_date = kwargs.get("trade_date")
        if not isinstance(trade_date, date):
            raise ValueError("新浪快照适配器需要 trade_date 参数")
        return await fetch_snapshot_payload(self._rows_fetcher, trade_date=trade_date)
