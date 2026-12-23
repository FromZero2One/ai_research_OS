"""推荐结果前瞻跟踪 — 收益计算纯函数 + 本地后复权日线读取 + 定时回填 job。

口径（与 backtest 一致，见 models.RunOutcome docstring）：
- 后复权收盘价（本地 market.stock_prices.adjusted_close，与回测同源同口径），隐含分红
- 买入基准 = run 完成日（或其后首个交易日）收盘
- 停牌：区间内最后可得收盘冻结（status=suspended）
- 退市：horizon 末 + 30 天容忍期后仍无新价格 → 实记至退市日收益（status=delisted）
- 区间内无价格：ret=None（status=no_data）

2026-12-16：不再走腾讯 qfq 子进程（qfq 有负价且与回测口径不一致），改读本地表；
adjusted_close 为 NULL 的行按「价格不可得」跳过（与回测 day_settle_prices 一致）。
纯函数 compute_outcome 不做 IO，可独立单测。
"""

from __future__ import annotations

import datetime as dt

HORIZONS: dict[str, int] = {
    "1m": 30,
    "3m": 91,
    "6m": 182,
}

# 退市/停牌判定容忍期（天）
_GRACE_DAYS = 30


def compute_outcome(
    prices: list[dict],
    buy_date: dt.date,
    horizon_days: int,
    asof: dt.date | None = None,
) -> tuple[float | None, int, str]:
    """给定日线 [{date, close}]（无需排序），计算 [buy_date, buy_date+horizon] 收益。

    asof（默认今天）用于区分停牌与退市：
    - 价格覆盖到 horizon 末 → normal
    - 价格止于 horizon 内，但 asof 距最后价格日 ≤ 30 天 → suspended（可能复牌）
    - 价格止于 horizon 内，且 asof 已超过 horizon 末 + 30 天仍无新价格 → delisted
    返回 (ret, days_covered, status)。
    """
    if not prices:
        return None, 0, "no_data"

    _GRACE = dt.timedelta(days=30)
    if asof is None:
        asof = dt.date.today()

    sorted_prices = sorted(prices, key=lambda p: p["date"])
    end_date = buy_date + dt.timedelta(days=horizon_days)
    window = [p for p in sorted_prices if buy_date <= p["date"] <= end_date]
    if not window:
        return None, 0, "no_data"

    buy_close = window[0]["close"]
    last = window[-1]["close"]
    if buy_close is None or last is None:
        return None, 0, "no_data"

    ret = last / buy_close - 1.0
    days = (window[-1]["date"] - buy_date).days

    last_price_date = sorted_prices[-1]["date"]
    if window[-1]["date"] >= end_date or last_price_date > end_date:
        return ret, horizon_days, "normal"
    if asof <= end_date + dt.timedelta(days=_GRACE_DAYS):
        # 窗口未走完但仍在容忍期内：停牌或尚未到期重算，冻结在最后收盘
        return ret, days, "suspended"
    # horizon 已过 30 天仍无任何新价格 → 视为退市
    return ret, days, "delisted"


# ── IO 层：本地后复权日线读取 ────────────────────────────────────────


async def fetch_adjusted_daily(db, ticker: str, start: dt.date, end: dt.date) -> list[dict]:
    """单票后复权日线 [{date, close}]，读本地 market.stock_prices.adjusted_close。

    adjusted_close 为 NULL 的行（复权因子不可得）跳过——与回测 day_settle_prices
    一致，绝不回退成不复权 close（同一收益窗口混口径会算出因子倍数的假涨跌）。
    返回按日期升序；无数据返回空列表。
    """
    from sqlalchemy import select

    from market.models import StockPrice

    rows = (
        await db.execute(
            select(StockPrice.date, StockPrice.adjusted_close)
            .where(
                StockPrice.ticker == ticker,
                StockPrice.date >= start,
                StockPrice.date <= end,
                StockPrice.adjusted_close.isnot(None),
            )
            .order_by(StockPrice.date)
        )
    ).all()
    return [{"date": d, "close": float(c)} for d, c in rows]


# ── 回填 job ─────────────────────────────────────────────────────────


def _parse_finished_at(finished_at: str | None) -> dt.date | None:
    """run.finished_at（ISO 字符串）→ 日期。"""
    if not finished_at:
        return None
    try:
        return dt.datetime.fromisoformat(finished_at).date()
    except ValueError:
        return None


def _bench_return(bench: list[dict], buy_day: dt.date, sell_day: dt.date) -> float | None:
    """基准在 [buy_day, sell_day] 的收益（区间内首末收盘）。"""
    in_window = [b["close"] for b in bench if buy_day <= b["date"] <= sell_day and b["close"]]
    if len(in_window) < 2:
        return None
    return in_window[-1] / in_window[0] - 1.0


async def backfill_outcomes() -> dict:
    """定时回填：扫 completed run，为到期 horizon 计算/刷新收益。

    到期 = finished_at + horizon 天数 ≤ 今天。
    重算策略：缺行必算；suspended 行必重算（停牌可能复牌或转退市）；
    normal/delisted 为终态跳过。
    """
    from datetime import UTC, datetime

    from sqlalchemy import delete, select, tuple_

    from core.database import managed_session
    from screener.backtest_data import fetch_index_daily
    from screener.models import RunOutcome, ScreenerJudgement, ScreenerRun

    today = dt.date.today()
    computed = 0
    per_run: dict[str, int] = {}

    async with managed_session() as db:
        runs = (
            (
                await db.execute(
                    select(ScreenerRun)
                    .where(ScreenerRun.status == "completed")
                    .order_by(ScreenerRun.finished_at)
                )
            )
            .scalars()
            .all()
        )
        # 先筛出有到期 horizon 的 run，基准指数只需按最早 finished 拉一次
        plans: list[tuple[ScreenerRun, dt.date, list[tuple[str, int]]]] = []
        for run in runs:
            finished = _parse_finished_at(run.finished_at)
            if finished is None:
                continue
            due = [
                (h, days)
                for h, days in HORIZONS.items()
                if finished + dt.timedelta(days=days) <= today
            ]
            if due:
                plans.append((run, finished, due))
        if not plans:
            await db.commit()
            return {"computed": computed, "per_run": per_run}

        bench: list[dict] | None = None
        earliest_finished = min(finished for _, finished, _ in plans)
        # 批量删插：先收集所有待写入行与需删除的旧 key，最后一次性执行
        pending_rows: list[RunOutcome] = []
        delete_keys: list[tuple] = []
        now_iso = datetime.now(UTC).isoformat()

        for run, finished, due in plans:
            # 该 run 已有的 outcome 行（终态跳过；suspended 待重算）
            existing = (
                (await db.execute(select(RunOutcome).where(RunOutcome.run_id == run.id)))
                .scalars()
                .all()
            )
            final_keys = {
                (o.ticker, o.horizon) for o in existing if o.status in ("normal", "delisted")
            }

            judges = (
                (
                    await db.execute(
                        select(ScreenerJudgement).where(
                            ScreenerJudgement.run_id == run.id,
                            ScreenerJudgement.verdict == "recommend",
                        )
                    )
                )
                .scalars()
                .all()
            )
            if not judges:
                continue

            if bench is None:
                # 基准（沪深300全收益 H00300）一次拉够所有 run 的区间
                bench = await fetch_index_daily(earliest_finished, today)
            prices_cache: dict[str, list[dict]] = {}
            run_count = 0

            for j in judges:
                for horizon, days in due:
                    if (j.ticker, horizon) in final_keys:
                        continue
                    if j.ticker not in prices_cache:
                        prices_cache[j.ticker] = await fetch_adjusted_daily(
                            db, j.ticker, finished - dt.timedelta(days=7), today
                        )
                    ret, covered, status = compute_outcome(
                        prices_cache[j.ticker], finished, days, asof=today
                    )
                    sell_day = finished + dt.timedelta(days=covered)
                    bench_ret = _bench_return(bench, finished, sell_day)
                    delete_keys.append((run.id, j.ticker, horizon))
                    pending_rows.append(
                        RunOutcome(
                            run_id=run.id,
                            ticker=j.ticker,
                            name=j.name,
                            horizon=horizon,
                            days_covered=covered,
                            ret=ret,
                            benchmark_ret=bench_ret,
                            excess=(
                                ret - bench_ret
                                if ret is not None and bench_ret is not None
                                else None
                            ),
                            status=status,
                            computed_at=now_iso,
                        )
                    )
                    run_count += 1
                    computed += 1
            if run_count:
                key = str(run.id)[:8]
                per_run[key] = per_run.get(key, 0) + run_count

        if delete_keys:
            await db.execute(
                delete(RunOutcome).where(
                    tuple_(RunOutcome.run_id, RunOutcome.ticker, RunOutcome.horizon).in_(
                        delete_keys
                    )
                )
            )
            db.add_all(pending_rows)
        await db.commit()

    return {"computed": computed, "per_run": per_run}
