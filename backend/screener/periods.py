"""财报报告期排序单一来源（Q1/Q2/Semi/Q3/Q4/Annual 的期次权重）。"""

from __future__ import annotations

PERIOD_RANK: dict[str, int] = {
    "Q1": 1,
    "Q2": 2,
    "Semi": 2,
    "Q3": 3,
    "Q4": 4,
    "Annual": 4,
}


def period_key(year: int, period: str | None) -> tuple[int, int]:
    """报告期排序键：(年, 期次权重)。"""
    return (year, PERIOD_RANK.get(period or "", 0))
