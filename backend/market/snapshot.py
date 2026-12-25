"""全市场快照本地表（market.stock_snapshot）读写与转换。"""

from __future__ import annotations

import datetime as dt
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from market.models import StockSnapshot

# 全市场 ~5,500 行；按 1000 行分批 upsert（与 stock_prices 批量策略一致）
_UPSERT_BATCH_ROWS = 1000


def snapshot_rows_from_fetch(rows: list[dict], trade_date: dt.date) -> list[dict]:
    """OHLCV 抓取行 → stock_snapshot 行（``price = close``，其余字段同名映射）。"""
    out: list[dict] = []
    for row in rows:
        ticker = str(row.get("ticker") or "").strip()
        if not ticker:
            continue
        out.append(
            {
                "ticker": ticker,
                "trade_date": trade_date,
                "name": row.get("name"),
                "price": row.get("close"),
                "turnover": row.get("turnover"),
                "market_cap": row.get("market_cap"),
                "float_market_cap": row.get("float_market_cap"),
            }
        )
    return out


async def upsert_stock_snapshot(
    session: AsyncSession,
    trade_date: dt.date,
    rows: list[dict],
    *,
    source: str = "sina",
    fetched_at: dt.datetime | None = None,
) -> int:
    """批量 upsert 快照行（ON CONFLICT (trade_date, ticker) DO UPDATE，同日重跑覆盖）。"""
    if not rows:
        return 0
    ts = fetched_at or dt.datetime.now(dt.UTC)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=dt.UTC)

    payload = []
    for row in rows:
        ticker = str(row.get("ticker") or "").strip()
        if not ticker:
            continue
        payload.append(
            {
                "id": uuid4(),
                "ticker": ticker,
                "trade_date": trade_date,
                "name": row.get("name"),
                "price": row.get("price"),
                "turnover": row.get("turnover"),
                "market_cap": row.get("market_cap"),
                "float_market_cap": row.get("float_market_cap"),
                "source": source,
                "fetched_at": ts,
            }
        )
    if not payload:
        return 0

    for start in range(0, len(payload), _UPSERT_BATCH_ROWS):
        batch = payload[start : start + _UPSERT_BATCH_ROWS]
        stmt = pg_insert(StockSnapshot).values(batch)
        stmt = stmt.on_conflict_do_update(
            index_elements=["trade_date", "ticker"],
            set_={
                "name": stmt.excluded.name,
                "price": stmt.excluded.price,
                "turnover": stmt.excluded.turnover,
                "market_cap": stmt.excluded.market_cap,
                "float_market_cap": stmt.excluded.float_market_cap,
                "source": stmt.excluded.source,
                "fetched_at": stmt.excluded.fetched_at,
                "updated_at": func.now(),
            },
        )
        await session.execute(stmt)
    return len(payload)


async def load_latest_snapshot(session: AsyncSession) -> tuple[dt.date, list[dict]] | None:
    """读取最近交易日快照：返回 ``(trade_date, rows)``；空表返回 None。

    rows 按 ticker 升序，字段与选股池消费口径一致，附 ``data_asof``（交易日 ISO 串）。
    """
    latest = (await session.execute(select(func.max(StockSnapshot.trade_date)))).scalar()
    if latest is None:
        return None
    rows = (
        (
            await session.execute(
                select(StockSnapshot)
                .where(StockSnapshot.trade_date == latest)
                .order_by(StockSnapshot.ticker)
            )
        )
        .scalars()
        .all()
    )
    asof = latest.isoformat()
    mapped = [
        {
            "ticker": r.ticker,
            "name": r.name,
            "price": r.price,
            "turnover": r.turnover,
            "market_cap": r.market_cap,
            "float_market_cap": r.float_market_cap,
            "data_asof": asof,
        }
        for r in rows
    ]
    return latest, mapped
