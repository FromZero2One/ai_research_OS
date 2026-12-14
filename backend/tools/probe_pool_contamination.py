r"""回测票池污染自查（只读，不写库）—— Q14 / Q15 证据采集。

用法（cd backend）：
    .venv\Scripts\python tools\probe_pool_contamination.py
    .venv\Scripts\python tools\probe_pool_contamination.py --dates 2015-04-30,2020-04-30

背景：回测票池来自 backtest_data.fetch_all_tickers()，它对外部库
stock_name_entity 做 SELECT DISTINCT symbol，不做板别过滤；实盘用的
pool.filter_pool（非 A 股排除 + ST/停牌/流动性/小市值卫生）在回测路径上
从未被调用（run_backtest_queue.py 直接由本地收盘价构造 snapshot_rows）。
本脚本量化两件事：
- Q14：本地价表里混进了多少非 A 股板别（新三板 / 北交所）代码；
- Q15：调仓日快照行缺少 name / turnover，卫生过滤无法照搬实盘实现。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text  # noqa: E402

from core.database import managed_session  # noqa: E402

# 板别判定与实盘 pool.board_of 保持同一套前缀口径
_BOARD_SQL = """
CASE
    WHEN ticker LIKE '60%' OR ticker LIKE '00%' THEN 'main'
    WHEN ticker LIKE '30%' THEN 'chinext'
    WHEN ticker LIKE '68%' THEN 'star'
    WHEN ticker LIKE '43%' OR ticker LIKE '92%' THEN 'bse'
    WHEN ticker LIKE '8%' THEN 'neeq'
    ELSE 'other'
END
"""


async def by_board() -> None:
    print("\n### 板别分布（非 A 股板别 = 回测票池不该出现的代码）")
    async with managed_session() as db:
        rows = (
            (
                await db.execute(
                    text(
                        f"SELECT {_BOARD_SQL} AS board, count(DISTINCT ticker) AS tickers, "
                        "count(*) AS rows, "
                        "count(*) FILTER (WHERE close <= 0) AS close_nonpos, "
                        "min(date) AS d0, max(date) AS d1 "
                        "FROM market.stock_prices GROUP BY board ORDER BY rows DESC"
                    )
                )
            )
            .mappings()
            .all()
        )
    print(f"  {'board':<9} {'股票数':>7} {'行数':>10} {'close<=0':>9}  区间")
    for r in rows:
        print(
            f"  {r['board']:<9} {r['tickers']:>7} {r['rows']:>10} "
            f"{r['close_nonpos']:>9}  {r['d0']} ~ {r['d1']}"
        )


async def on_rebalance_dates(dates: list[str]) -> None:
    print("\n### 调仓日当天非 A 股代码是否真的可选（有行情 = 会进快照行）")
    for d in dates:
        async with managed_session() as db:
            row = (
                (
                    await db.execute(
                        text(
                            f"""
                            WITH s AS (
                                SELECT ticker, close, volume,
                                       {_BOARD_SQL} AS board
                                FROM market.stock_prices WHERE date = :d
                            )
                            SELECT count(*) FILTER (WHERE board IN ('bse','neeq','other')) AS nona,
                                   count(*) FILTER (WHERE board IN ('bse','neeq','other')
                                       AND close > 0) AS nona_selectable,
                                   count(*) FILTER (WHERE board IN ('bse','neeq','other')
                                       AND close <= 0) AS nona_bad_price,
                                   count(*) FILTER (WHERE close <= 0) AS all_bad_price,
                                   count(*) AS total
                            FROM s
                            """
                        ),
                        {"d": dt.date.fromisoformat(d)},
                    )
                )
                .mappings()
                .first()
            )
        r = dict(row)
        print(
            f"  {d}: 快照行={r['total']} 非A股={r['nona']} 价>0可选={r['nona_selectable']}"
            f"  非A股价<=0={r['nona_bad_price']}  当日全部价<=0={r['all_bad_price']}"
        )


async def samples(limit: int) -> None:
    print(f"\n### 非 A 股代码负价样本（前 {limit} 条）")
    async with managed_session() as db:
        rows = (
            (
                await db.execute(
                    text(
                        f"SELECT ticker, date, close, volume FROM market.stock_prices "
                        f"WHERE close <= 0 AND ({_BOARD_SQL}) IN ('bse','neeq','other') "
                        "ORDER BY date LIMIT :lim"
                    ),
                    {"lim": limit},
                )
            )
            .mappings()
            .all()
        )
    if not rows:
        print("  无非 A 股负价行")
        return
    for r in rows:
        print(f"  {r['ticker']}  {r['date']}  close={r['close']}  volume={r['volume']}")


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dates", default="2015-04-30,2020-04-30,2024-04-30")
    ap.add_argument("--limit", type=int, default=15)
    args = ap.parse_args()
    await by_board()
    await on_rebalance_dates([x.strip() for x in args.dates.split(",") if x.strip()])
    await samples(args.limit)


if __name__ == "__main__":
    asyncio.run(main())
