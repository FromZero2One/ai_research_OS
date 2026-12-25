"""数据源适配器接缝 — 统一 SourcePayload / SourceAdapter 协议。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol


@dataclass(frozen=True)
class SourcePayload:
    """一次数据源采集结果（与具体传输方式/源无关的统一载荷）。"""

    source: str
    dataset: str
    trade_date: date | None
    rows: list[dict]
    fetched_at: datetime
    meta: dict = field(default_factory=dict)


class SourceAdapter(Protocol):
    """数据源适配器协议：每个源实现 fetch(dataset, **kwargs) → SourcePayload。"""

    source: str

    async def fetch(self, dataset: str, **kwargs) -> SourcePayload: ...
