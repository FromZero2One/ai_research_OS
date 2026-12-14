"""本地 market.stock_prices 数据质量自查（只读，不写库）。

用法（cd backend）：
    .venv\\Scripts\\python tools\\probe_local_price_quality.py
    .venv\\Scripts\\python tools\\probe_local_price_quality.py --tickers 601288,600519

用途：
- 现状（修复前）：量化减法复权造成的污染范围（close<=0、异常单期收益）
- WP-C 重灌后（修复后）：同一脚本作为验收自查 —— close<=0 应为 0 行，
  异常单期收益应清零或逐条可解释（真实涨跌停/停牌/退市）

口径：单期收益 = 同一 ticker 相邻交易日 close 比值 - 1（减法复权会在
价格接近 0 的区间把它放大到几倍甚至负价格）。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text  # noqa: E402

from core.database import managed_session  # noqa: E402

DEFAULT_TICKERS = ("601288", "600519", "601318", "601398")


async def overview() -> None:
    print("\n### 总览")
    async with managed_session() as db:
        row = (
            (
                await db.execute(
                    text(
                        "SELECT count(*) AS rows, "
                        "count(*) FILTER (WHERE close IS NULL) AS close_null, "
                        "count(*) FILTER (WHERE close <= 0) AS close_nonpos, "
                        "count(*) FILTER (WHERE adjusted_close IS NOT NULL) AS adj_filled, "
                        "count(DISTINCT ticker) AS tickers, "
                        "min(date) AS d0, max(date) AS d1 "
                        "FROM market.stock_prices"
                    )
                )
            )
            .mappings()
            .first()
        )
        for k, v in dict(row).items():
            print(f"  {k} = {v}")


async def nonpositive_by_year() -> None:
    print("\n### close<=0 的年份分布（减法复权的重灾区）")
    async with managed_session() as db:
        rows = (
            (
                await db.execute(
                    text(
                        "SELECT extract(year FROM date)::int AS y, count(*) AS n, "
                        "count(DISTINCT ticker) AS tickers "
                        "FROM market.stock_prices WHERE close <= 0 "
                        "GROUP BY y ORDER BY y"
                    )
                )
            )
            .mappings()
            .all()
        )
    if not rows:
        print("  无 close<=0 行")
        return
    for r in rows:
        print(f"  {r['y']}: 行数={r['n']:>8}  涉及股票数={r['tickers']}")


async def suspicious_jumps(threshold: float, limit: int) -> None:
    print(f"\n### 相邻交易日单期收益绝对值 > {threshold:.0%} 的样本（前 {limit} 条）")
    sql = text(
        """
        WITH s AS (
            SELECT ticker, date, close,
                   lag(close) OVER (PARTITION BY ticker ORDER BY date) AS prev,
                   lag(date) OVER (PARTITION BY ticker ORDER BY date) AS prev_date
            FROM market.stock_prices
        )
        SELECT ticker, prev_date, prev, date, close,
               close / NULLIF(prev, 0) - 1 AS ret
        FROM s
        WHERE prev IS NOT NULL AND prev <> 0 AND close IS NOT NULL
          AND abs(close / NULLIF(prev, 0) - 1) > :th
        ORDER BY abs(close / NULLIF(prev, 0) - 1) DESC
        LIMIT :lim
        """
    )
    async with managed_session() as db:
        rows = (await db.execute(sql, {"th": threshold, "lim": limit})).mappings().all()
        total = (
            await db.execute(
                text(
                    "WITH s AS (SELECT ticker, close, lag(close) OVER "
                    "(PARTITION BY ticker ORDER BY date) AS prev FROM market.stock_prices) "
                    "SELECT count(*) AS n FROM s "
                    "WHERE prev IS NOT NULL AND prev <> 0 AND close IS NOT NULL "
                    "AND abs(close / NULLIF(prev, 0) - 1) > :th"
                ),
                {"th": threshold},
            )
        ).scalar()
    print(f"  命中总数 = {total}")
    for r in rows:
        print(
            f"  {r['ticker']} {r['prev_date']}({r['prev']}) → {r['date']}({r['close']}) "
            f"ret={float(r['ret']):+.1%}"
        )


async def yearly_average(tickers: list[str]) -> None:
    print("\n### 样本票逐年均价（对照真实历史收盘即可判定复权口径）")
    sql = text(
        "SELECT extract(year FROM date)::int AS y, count(*) AS n, "
        "round(avg(close)::numeric, 3) AS avg_c, min(close) AS min_c, max(close) AS max_c "
        "FROM market.stock_prices WHERE ticker = :t GROUP BY y ORDER BY y"
    )
    async with managed_session() as db:
        for t in tickers:
            rows = (await db.execute(sql, {"t": t})).mappings().all()
            print(f"  {t}: " + ("无数据" if not rows else ""))
            for r in rows:
                print(
                    f"    {r['y']}: avg={r['avg_c']:>10} min={r['min_c']:>9} "
                    f"max={r['max_c']:>9} n={r['n']}"
                )


async def coverage() -> None:
    print("\n### 日线覆盖度（回测票池口径相关）")
    async with managed_session() as db:
        rows = (
            (
                await db.execute(
                    text(
                        "SELECT count(DISTINCT ticker) AS tickers, "
                        "count(*) FILTER (WHERE date >= '2010-01-01') AS rows_since_2010, "
                        "count(DISTINCT ticker) FILTER (WHERE date < '2011-01-01') AS t2010, "
                        "count(DISTINCT ticker) FILTER (WHERE date < '2016-01-01') AS t2015 "
                        "FROM market.stock_prices"
                    )
                )
            )
            .mappings()
            .first()
        )
    for k, v in dict(rows).items():
        print(f"  {k} = {v}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tickers", default=",".join(DEFAULT_TICKERS))
    ap.add_argument("--jump-threshold", type=float, default=0.6)
    ap.add_argument("--limit", type=int, default=15)
    ap.add_argument("--skip-samples", action="store_true")
    args = ap.parse_args()

    async def run() -> None:
        await overview()
        await coverage()
        await nonpositive_by_year()
        await suspicious_jumps(args.jump_threshold, args.limit)
        if not args.skip_samples:
            await yearly_average([x.strip() for x in args.tickers.split(",") if x.strip()])

    asyncio.run(run())


if __name__ == "__main__":
    main()
