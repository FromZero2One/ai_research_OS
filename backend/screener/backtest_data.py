"""回测数据准备 — 财务按期补拉 + 基准指数 + 行情装载（历史日线采集见 market.price_history）。

数据守则（spec 2026-10-23；2026-12-14 WP-C 改复权与股本口径）：
- 新浪口径：close = 不复权真实成交价（估值/市值口径），adjusted_close = close ×
  当日生效 hfq 因子（收益口径），outstanding_share = 流通股本（流通 A 股口径）
- 历史日线采集/解析/落库统一在 market.price_history；本模块只负责回测侧装载与财务补拉
- 历史财务按报告期调 ingest 的市场级拉取（SAVEPOINT 隔离单期失败）
"""

from __future__ import annotations

import asyncio
import datetime as dt
from collections import defaultdict
from typing import NamedTuple

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from core.logging import logger
from market.price_history import (  # noqa: F401 — re-export for backtest callers/tests
    PriceSink,
    _as_float,
    build_price_rows,
    fetch_daily_from_sina,
    sina_symbol,
    sync_daily_to_pg,
)
from screener import backtest

# 报告期 → (报告期截止日字符串, 披露完成截止日)
_PERIOD_END = {"Q1": "0331", "Q2": "0630", "Q3": "0930", "Q4": "1231"}


def _period_from_date_str(date_str: str) -> str:
    """'20240930' → 'Q3'（按报告期截止月日映射）。"""
    md = date_str[4:8]
    return {"0331": "Q1", "0630": "Q2", "0930": "Q3", "1231": "Q4"}.get(md, "Q4")


def _period_date_str(year: int, period: str) -> str:
    return f"{year}{_PERIOD_END[period]}"


_all_tickers_cache: list[str] | None = None


async def fetch_all_tickers(
    start: dt.date, end: dt.date, db: AsyncSession | None = None
) -> list[str]:
    """全市场票池：本地 market.stock_prices 的 DISTINCT ticker，再按 pool.board_of 只留 A 股。

    2026-12-15 票池本地化：新价表（5222 只 / 2010 起）本身就是全市场全集，
    DISTINCT 走 ticker 索引秒级返回；历史日线统一由 market.price_history 采集。
    board_of 过滤与实盘同一套前缀口径，北交所/新三板等非 A 前缀直接排除。
    start/end 仅为兼容旧调用方保留（不再用于取数）。
    结果进程内缓存，避免每次回测重复查询。
    """
    from market.models import StockPrice
    from screener.pool import board_of

    global _all_tickers_cache
    if _all_tickers_cache:
        return _all_tickers_cache

    async def _query(session: AsyncSession) -> list[str]:
        rows = (await session.execute(select(StockPrice.ticker).distinct())).scalars().all()
        kept = sorted(t for t in rows if board_of(str(t)) is not None)
        dropped = len(rows) - len(kept)
        if dropped:
            logger.info("票池过滤：非 A 股/异常前缀 %d 只排除", dropped)
        return kept

    if db is not None:
        _all_tickers_cache = await _query(db)
    else:
        from core.database import managed_session

        async with managed_session() as session:
            _all_tickers_cache = await _query(session)
    if not _all_tickers_cache:
        raise RuntimeError(
            "本地 market.stock_prices 为空，无票池可取：先跑 tools\\rebuild_price_table.py"
        )
    logger.info("全市场票池：%d 只（本地价表 DISTINCT + board_of）", len(_all_tickers_cache))
    return _all_tickers_cache


# ── 历史财务按期补拉 ─────────────────────────────────────────────


def ttm_slice_periods(period: tuple[int, str]) -> tuple[tuple[int, str], ...]:
    """TTM 所需的历史切片报告期（上年 Q4 / 上年同期）；年报期无需切片。"""
    year, name = period
    if name in ("Q4", "Annual"):
        return ()
    return ((year - 1, "Q4"), (year - 1, name))


def expand_financial_periods(
    periods: list[tuple[int, str]],
) -> list[tuple[int, str]]:
    """为每个非年报报告期追加 TTM 切片（上年 Q4 / 上年同期），去重排序。"""
    from screener.periods import period_key

    expanded = set(periods)
    for period in periods:
        expanded.update(ttm_slice_periods(period))
    return sorted(expanded, key=lambda yp: period_key(yp[0], yp[1]))


async def _load_financials_by_period(
    db: AsyncSession,
    periods: list[tuple[int, str]],
    asof_by_period: dict[tuple[int, str], dt.date] | None = None,
    metric_names: list[str] | None = None,
) -> dict[tuple[int, str], dict[str, list]]:
    """{(year, period): {ticker: [FinancialMetricEntry]}}（仅所需报告期）。

    Point-in-Time（截止日口径）：报告期法定披露截止日之后的调仓才可见。
    东财 yjbb 的“最新公告日期”是**滚动最新值**（历史期会被污染成后续期公告日），
    因此把公告日钳制到报告期截止日，避免历史期被整体误排除；缺失公告日同样按
    截止日处理（回测报告会声明口径）。

    `metric_names` 限定只查哪些指标（如回测预设的 quant_rules/fact_checks 用到的
    指标），避免一次性 ORM 对象化全部指标（49 期约 900 万行是主耗时点）。
    """
    from market.domain import FinancialMetricEntry
    from market.models import FinancialMetric

    deadlines = backtest.build_disclosure_map()
    if not periods:
        return {}
    period_list = list(dict.fromkeys(periods))
    # 分批查询（每批最多 8 个报告期），且只取 6 个必需列——用 ORM 实体水合
    # 900 万行实测要 11GB 内存 / 30 分钟，列元组 + 批内生成 dataclass 快一个量级。
    cols = (
        FinancialMetric.ticker,
        FinancialMetric.fiscal_year,
        FinancialMetric.fiscal_period,
        FinancialMetric.metric_name,
        FinancialMetric.metric_value,
        FinancialMetric.announcement_date,
    )
    out: dict[tuple[int, str], dict[str, list]] = {}
    for batch_start in range(0, len(period_list), 8):
        batch = period_list[batch_start : batch_start + 8]
        stmt = select(*cols).where(
            tuple_(
                FinancialMetric.fiscal_year,
                FinancialMetric.fiscal_period,
            ).in_(batch)
        )
        if metric_names:
            stmt = stmt.where(FinancialMetric.metric_name.in_(metric_names))
        all_rows = (await db.execute(stmt)).all()
        grouped: dict[tuple[int, str], list] = {p: [] for p in batch}
        for row in all_rows:
            bucket = grouped.get((row[1], row[2]))
            if bucket is not None:
                bucket.append(row)

        for year, period in batch:
            rows = grouped[(year, period)]
            deadline = deadlines.get((year, period))
            # 同票同期取最晚公告日（期末报告/更正），作为该票该期的可见日
            announcements: dict[str, dt.date] = {}
            for ticker, _fy, _fp, _name, _val, ann in rows:
                if ann is None:
                    continue
                previous = announcements.get(ticker)
                if previous is None or ann > previous:
                    announcements[ticker] = ann

            asof = (asof_by_period or {}).get((year, period))
            by_ticker: dict[str, list] = defaultdict(list)
            for ticker, fy, fp, name, val, ann in rows:
                announced = ann or announcements.get(ticker)
                # 滚动公告日 → 钳制到本期披露截止日（截止日为空则沿用原值）
                if deadline is not None and announced is not None and announced > deadline:
                    announced = deadline
                if asof is not None and announced is not None and announced > asof:
                    continue
                by_ticker[ticker].append(
                    FinancialMetricEntry(
                        fiscal_year=fy,
                        fiscal_period=fp,
                        metric_name=name,
                        metric_value=val,
                        announcement_date=ann,
                    )
                )
            out[(year, period)] = dict(by_ticker)
    return out


_REQUIRED_METRICS = ("eps", "total_assets", "operating_cash_flow")
# F10 主要指标族（ROIC/FCFF/流动比率等），至少出现一个才算该期已补齐
_F10_MARKERS = ("roic", "fcff", "current_ratio")


async def _missing_periods(
    db: AsyncSession, periods: list[tuple[int, str]]
) -> set[tuple[int, str]]:
    """periods 中缺少关键指标族（利润表/资产负债表/现金流）的报告期。"""
    from market.models import FinancialMetric

    if not periods:
        return set()
    period_list = list(dict.fromkeys(periods))
    rows = (
        await db.execute(
            select(
                FinancialMetric.fiscal_year,
                FinancialMetric.fiscal_period,
                FinancialMetric.metric_name,
            )
            .where(
                tuple_(
                    FinancialMetric.fiscal_year,
                    FinancialMetric.fiscal_period,
                ).in_(period_list)
            )
            .distinct()
        )
    ).all()
    present: dict[tuple[int, str], set[str]] = {p: set() for p in period_list}
    for year, period, metric_name in rows:
        present.setdefault((year, period), set()).add(metric_name)
    return {
        (y, p)
        for (y, p) in period_list
        if not all(m in present[(y, p)] for m in _REQUIRED_METRICS)
        or not any(m in present[(y, p)] for m in _F10_MARKERS)
    }


async def _ingest_yjbb_for_period(db: AsyncSession, date_str: str) -> int:
    """单报告期业绩报表市场级拉取入库（复用 ingest 管线）。"""
    from screener.ingest import ingest_marketwide_yjbb

    return await ingest_marketwide_yjbb(db, date_str)


async def _ingest_zcfz_for_period(db: AsyncSession, date_str: str) -> int:
    """单报告期资产负债表入库（total_assets / total_liabilities / debt_to_equity）。"""
    from screener.ingest import ingest_marketwide_zcfz

    return await ingest_marketwide_zcfz(db, date_str)


async def _ingest_xjll_for_period(db: AsyncSession, date_str: str) -> int:
    """单报告期现金流量表入库（operating_cash_flow）。"""
    from screener.ingest import ingest_marketwide_xjll

    return await ingest_marketwide_xjll(db, date_str)


async def _missing_bvps_periods(
    db: AsyncSession, periods: list[tuple[int, str]]
) -> set[tuple[int, str]]:
    """periods 中尚无 bvps 的报告期（只缺 bvps 时单独补，不重灌其他 yjbb 指标）。"""
    from market.models import FinancialMetric

    if not periods:
        return set()
    period_list = list(dict.fromkeys(periods))
    rows = (
        await db.execute(
            select(FinancialMetric.fiscal_year, FinancialMetric.fiscal_period)
            .where(
                tuple_(
                    FinancialMetric.fiscal_year,
                    FinancialMetric.fiscal_period,
                ).in_(period_list),
                FinancialMetric.metric_name == "bvps",
            )
            .distinct()
        )
    ).all()
    present = {(year, period) for year, period in rows}
    return {p for p in period_list if p not in present}


async def _ingest_bvps_for_period(db: AsyncSession, date_str: str) -> int:
    """单报告期 yjbb 每股净资产（bvps）单独补拉，不覆盖该期其他 yjbb 指标。"""
    from screener.ingest import ingest_marketwide_bvps

    return await ingest_marketwide_bvps(db, date_str)


async def _ingest_main_finance_for_period(db: AsyncSession, date_str: str) -> int:
    """单报告期 F10 主要指标入库（ROIC/FCFF/利息保障等因子）。"""
    from screener.ingest import ingest_marketwide_main_finance

    return await ingest_marketwide_main_finance(db, date_str)


async def ensure_financial_periods(db: AsyncSession, periods: list[tuple[int, str]]) -> int:
    """对缺失的报告期补拉财务数据；单期失败 SAVEPOINT 隔离不阻塞其他期。

    先全量补缺关键指标族的期；再对仍缺 bvps 的期单独补 bvps（历史期 yjbb
    已灌过旧指标，不重灌以免覆盖/拖慢）。返回成功补拉的期数。
    """
    missing = await _missing_periods(db, periods)
    ok = 0
    for year, period in sorted(missing):
        date_str = _period_date_str(year, period)
        ingested = False
        for label, loader in (
            ("yjbb", _ingest_yjbb_for_period),
            ("资产负债表", _ingest_zcfz_for_period),
            ("现金流量表", _ingest_xjll_for_period),
            ("F10 主要指标", _ingest_main_finance_for_period),
        ):
            try:
                await db.flush()
                async with db.begin_nested():
                    await loader(db, date_str)
                ingested = True
                logger.info("回测历史财务补拉完成 %s（%s）", date_str, label)
            except Exception as e:  # noqa: BLE001 — 单类失败降级
                logger.warning("回测历史财务补拉失败 %s（%s）: %s", date_str, label, str(e)[:300])
        if ingested:
            ok += 1

    bvps_missing = await _missing_bvps_periods(db, periods)
    for year, period in sorted(bvps_missing):
        date_str = _period_date_str(year, period)
        try:
            await db.flush()
            async with db.begin_nested():
                await _ingest_bvps_for_period(db, date_str)
            ok += 1
            logger.info("回测 bvps 补拉完成 %s", date_str)
        except Exception as e:  # noqa: BLE001 — 单期失败降级
            logger.warning("回测 bvps 补拉失败 %s: %s", date_str, str(e)[:300])
    return ok


# ── 基准指数 ─────────────────────────────────────────────────────


async def fetch_index_daily(start: dt.date, end: dt.date) -> list[dict]:
    """沪深300 全收益指数 H00300 日线（中证官方 TRI）→ [{date, close}] 升序。

    2026-12-15 基准口径修正：原 sh000300 价格指数不含分红，16.93 年实测低估基准
    2.20pp/年（0.717% vs 2.914%，probe 量化），所有预设的超额被同幅高估。
    H00300 = 价格指数 + 成分股分红再投资，是"若持有该指数基金"的正确对照。
    回测与 outcomes 前瞻跟踪共用本函数，一并受益。
    """

    from market.akshare_executor import AKSHARE_PROLOGUE, run_akshare_payload

    start_str = start.strftime("%Y%m%d")
    end_str = end.strftime("%Y%m%d")
    code = (
        AKSHARE_PROLOGUE
        + "import akshare as ak, json\n"
        + "df = ak.stock_zh_index_hist_csindex(symbol='H00300', "
        f"start_date='{start_str}', end_date='{end_str}')\n"
        + 'rows = [{"date": str(r["日期"])[:10], "close": r["收盘"]} for _, r in df.iterrows()]\n'
        + 'print("__R__:" + json.dumps(rows, '
        "ensure_ascii=False, default=str))\n"
    )
    rows = await asyncio.to_thread(run_akshare_payload, code, timeout=300)
    if not rows:
        raise RuntimeError(f"指数日线拉取失败: {rows!r}")
    out = []
    for r in rows:
        if r.get("close") is None or r.get("date") is None:
            continue  # csindex 偶有停发日的空行，跳过不解析
        d = dt.date.fromisoformat(str(r["date"])[:10])
        if start <= d <= end:
            out.append({"date": d, "close": float(r["close"])})
    out.sort(key=lambda x: x["date"])
    return out


async def fetch_bond_yield_history() -> list[dict]:
    """历史中国 10 年期国债收益率（回测估值锚用）。"""
    from screener.ingest import fetch_bond_rate_history

    return await fetch_bond_rate_history()


# ── 价格快照 / 总股本 / 基准收益 ────────────────────────────────


async def _price_dates_from_pg(db: AsyncSession, start: dt.date, end: dt.date) -> list[dt.date]:
    """区间内实际交易日历（从已灌入的日线推导）。"""
    from market.models import StockPrice

    rows = (
        (
            await db.execute(
                select(StockPrice.date)
                .where(StockPrice.date >= start, StockPrice.date <= end)
                .distinct()
                .order_by(StockPrice.date)
            )
        )
        .scalars()
        .all()
    )
    return list(rows)


class DayBar(NamedTuple):
    """某票某交易日的四列行情：不复权收盘、后复权收盘、成交量、流通股本。"""

    close: float | None
    adjusted_close: float | None
    volume: float | None
    # 流通 A 股股本（新浪口径）。市值 = close × 本列；A+H 公司的 H 股不在此列内，
    # 市值会被低估 10~20%（2026-12-15 用户拍板接受，换零前视与全期口径一致）。
    # 默认 None 兼容旧调用方（覆盖率闸门测试等三列用法）。
    outstanding_share: float | None = None


async def _load_day_market(db: AsyncSession, day: dt.date, tickers: list[str]) -> dict[str, DayBar]:
    """某交易日各票三列行情（一次查询，供回测预取合并用）。

    两列价格用途不同，不可互相顶替：close 是不复权真实成交价，供市值/估值；
    adjusted_close 是后复权价，供买卖结算算收益。adjusted_close 为 NULL 表示该票
    该日的复权因子不可得（如日更当日疑似除权未回填），调用方须按「价格不可得」
    处理，不得回退成 close——同一收益窗口里混两种口径会算出因子倍数的假涨跌。
    """
    from market.models import StockPrice

    rows = (
        await db.execute(
            select(
                StockPrice.ticker,
                StockPrice.close,
                StockPrice.adjusted_close,
                StockPrice.volume,
                StockPrice.outstanding_share,
            ).where(StockPrice.date == day, StockPrice.ticker.in_(tickers))
        )
    ).all()
    return {
        t: DayBar(close=c, adjusted_close=adj, volume=v, outstanding_share=osh)
        for t, c, adj, v, osh in rows
    }


# 结算价的复权覆盖率下限。低于这个量级说明复权口径整段没接线（例如日更没回填
# adjusted_close），结算价会成片缺失，宁可失败也不出脏净值；零星缺口（个别票当日
# 疑似除权没回填）远不到这个量级，交给 compute_holding_returns 的停牌分支并打警告。
_ADJUSTED_COVERAGE_FLOOR = 0.90


def assert_adjusted_coverage(market_by_date: dict[dt.date, dict[str, DayBar]]) -> None:
    """预取行情里的复权收盘覆盖率闸门（回测预取完成后调用）。"""
    total_gap = 0
    last_full_day: dt.date | None = None
    worst_day: dt.date | None = None
    worst_ratio = 1.0
    for day in sorted(market_by_date):
        priced = [b for b in market_by_date[day].values() if b.close is not None]
        if not priced:
            continue
        gap = sum(1 for b in priced if b.adjusted_close is None)
        total_gap += gap
        ratio = 1.0 - gap / len(priced)
        if gap == 0 and (last_full_day is None or day > last_full_day):
            last_full_day = day
        if ratio < worst_ratio:
            worst_ratio = ratio
            worst_day = day
    if total_gap:
        logger.warning(
            "复权收盘缺口 %d 个票日（最后全覆盖日 %s）：缺口的结算日按停牌记账",
            total_gap,
            last_full_day,
        )
    if worst_day is not None and worst_ratio < _ADJUSTED_COVERAGE_FLOOR:
        raise ValueError(
            f"{worst_day} 的 adjusted_close 覆盖率仅 {worst_ratio:.1%}"
            f"（低于 {_ADJUSTED_COVERAGE_FLOOR:.0%}）：复权口径疑似未接线，"
            "拒绝用不复权价顶替结算，请先补齐 market.stock_prices.adjusted_close"
        )


def _bench_return(bench: list[dict], buy_day: dt.date, sell_day: dt.date) -> float:
    """基准在 [buy_day, sell_day] 的收益（取区间内首末收盘）。"""
    in_window = [b["close"] for b in bench if buy_day <= b["date"] <= sell_day]
    if len(in_window) < 2 or not in_window[0]:
        return 0.0
    return in_window[-1] / in_window[0] - 1.0
