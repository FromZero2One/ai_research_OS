"""回测脚本 — 按预设顺序直调回测纯函数，逐个落 JSON 报告（已去框架化）。

回测不再走任务队列 / run 状态机：本脚本直调 `screener.backtest` 纯函数 +
`screener.backtest_data` 拉数，结果 dict 原样 json.dump 到
`screener/reports/backtest-{preset}-{YYYYMMDD}.json`。

用法（cd backend）：
    .venv\\Scripts\\python tools\\run_backtest_queue.py
    .venv\\Scripts\\python tools\\run_backtest_queue.py --years 16        # 16 年窗口
    .venv\\Scripts\\python tools\\run_backtest_queue.py --start 2010-01-01  # 指定起点（终点=今天）
    .venv\\Scripts\\python tools\\run_backtest_queue.py --start 2010-01-01 --end 2024-12-31
    .venv\\Scripts\\python tools\\run_backtest_queue.py --start 2010-01-01 --tag v6main
        # 报告文件名带 tag，避免多窗口回测互相覆盖
    .venv\\Scripts\\python tools\\run_backtest_queue.py --pull-daily
        # 允许从外部 MySQL 补拉日线（前复权口径，与本地新表不同，慎用）
    .venv\\Scripts\\python tools\\run_backtest_queue.py --start 2010-09-01 --tag v6main
        # 最早可用起点（新浪日线只回溯到 2010-08 附近，更早窗口拒绝计算）
前置：
- docker 依赖栈运行中（docker compose -f docker/docker-compose.yml up -d）
- 日线与票池默认只读本地 market.stock_prices（close 不复权 / adjusted_close
  后复权 / outstanding_share 流通股本；票池 = 本地 DISTINCT ticker + board_of 过滤），
  BACKTEST_MYSQL_URL 未配置也能跑；只有 --pull-daily 才会用到外部库
- 可用 BACKTEST_YEARS 覆盖回测年数（默认 3）
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from core.config import settings  # noqa: E402
from core.database import managed_session  # noqa: E402
from core.logging import logger  # noqa: E402
from screener import backtest, backtest_data  # noqa: E402
from screener.models import CriteriaPreset  # noqa: E402
from screener.pool import hygiene_reason  # noqa: E402

PRESET_NAMES = [
    "深度价值",
    "核心资产",
    "高成长",
    "质量价值 GARP",
    "周期反转",
    "金融价值",
    "银行价值",
    "保险价值",
]
YEARS = int(os.getenv("BACKTEST_YEARS", "3"))
REPORT_DIR = Path(__file__).resolve().parent.parent / "screener" / "reports"

# CLI 参数：--years / --start / --end / --tag（start 优先级高于 years）
ARGS_YEARS: int = YEARS
ARGS_START: dt.date | None = None
ARGS_END: dt.date | None = None
ARGS_TAG: str = ""
ARGS_SKIP_FINANCIAL: bool = False
ARGS_PULL_DAILY: bool = False


def parse_args() -> None:
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--years", type=int, default=None, help="回测年数（默认 BACKTEST_YEARS=3）")
    ap.add_argument("--start", type=str, default=None, help="起始日 YYYY-MM-DD（优先于 --years）")
    ap.add_argument("--end", type=str, default=None, help="结束日 YYYY-MM-DD（默认今天）")
    ap.add_argument("--tag", type=str, default="", help="报告文件名附加标签")
    ap.add_argument(
        "--skip-financial",
        action="store_true",
        help="跳过历史财务补拉（缺数据期直接进入回测，候选按 missing_data_policy 处理）",
    )
    ap.add_argument(
        "--pull-daily",
        action="store_true",
        help="允许从外部 MySQL 补拉日线（前复权口径，同票先删后插，仅在本地确缺时手动开）",
    )
    a = ap.parse_args()
    global ARGS_YEARS, ARGS_START, ARGS_END, ARGS_TAG
    if a.years is not None:
        ARGS_YEARS = a.years
    if a.start:
        ARGS_START = dt.date.fromisoformat(a.start)
    if a.end:
        ARGS_END = dt.date.fromisoformat(a.end)
    ARGS_TAG = a.tag
    global ARGS_SKIP_FINANCIAL, ARGS_PULL_DAILY
    ARGS_SKIP_FINANCIAL = a.skip_financial
    ARGS_PULL_DAILY = a.pull_daily


class SharedData:
    """跨预设共享的预取数据（一次查询，8 套预设复用）。

    预取范围：调仓日 + 最后交易日的全市场三列行情（不复权收盘 / 后复权收盘 / 成交量）。
    消除原结构里 8 套预设 × 64 期的重复查询（512 次万行查询 → 65 次）。

    两类价格分开取：day_closes() 给估值/市值（不复权），day_settle_prices() 给
    买卖结算算收益（后复权）。取错口径不会报错，只会静默错出一个复权因子倍数。
    """

    def __init__(
        self,
        start: dt.date,
        end: dt.date,
        tickers: list[str],
        rebalance_dates: list[dt.date],
        last_trade_date: dt.date,
        financials_by_period: dict,
        industry_map: dict[str, str | None],
        industry_history: dict[str, list[tuple[dt.date, str | None]]],
        listings: dict[str, tuple[dt.date | None, dt.date | None]],
        bond_yields: list[dict],
        bench: list[dict],
        market_by_date: dict[dt.date, dict[str, backtest_data.DayBar]],
    ) -> None:
        self.start = start
        self.end = end
        self.tickers = tickers
        self.rebalance_dates = rebalance_dates
        self.last_trade_date = last_trade_date
        self.financials_by_period = financials_by_period
        self.industry_map = industry_map
        self.industry_history = industry_history
        self.listings = listings
        self.bond_yields = bond_yields
        self.bench = bench
        self.market_by_date = market_by_date

    def day_closes(self, day: dt.date, tickers: list[str] | None = None) -> dict[str, float]:
        """不复权收盘价：只供快照行的 price / market_cap（估值口径）。"""
        data = self.market_by_date.get(day, {})
        if tickers is None:
            return {t: v.close for t, v in data.items() if v.close is not None}
        return {t: data[t].close for t in tickers if data.get(t) and data[t].close is not None}

    def day_settle_prices(self, day: dt.date, tickers: list[str] | None = None) -> dict[str, float]:
        """后复权收盘价：买卖结算算收益。

        adjusted_close 缺失的票直接不进结果，交给 compute_holding_returns 按
        「价格不可得 → 收益 0 + suspended」处理。这里若回退成不复权 close，
        同一收益窗口就是两种口径相除，等于一个复权因子倍数的假涨跌。
        """
        data = self.market_by_date.get(day, {})
        if tickers is None:
            return {t: v.adjusted_close for t, v in data.items() if v.adjusted_close is not None}
        return {
            t: data[t].adjusted_close
            for t in tickers
            if data.get(t) and data[t].adjusted_close is not None
        }

    def industry_on(self, day: dt.date) -> dict[str, str | None]:
        """某调仓日的行业映射：按 ticker 取 start_date <= day 的最近一条历史分类。

        无历史记录或历史行业名为空（2013 年前的旧代码未映射）时回退当前行业。
        返回 {ticker: industry_name}。
        """
        out = dict(self.industry_map)
        for ticker, rows in self.industry_history.items():
            name = None
            for start, ind in rows:
                if start <= day:
                    name = ind
                else:
                    break
            if name:
                out[ticker] = name
        return out

    def day_volumes(
        self, day: dt.date, tickers: list[str] | None = None
    ) -> dict[str, float | None]:
        data = self.market_by_date.get(day, {})
        if tickers is None:
            return {t: v.volume for t, v in data.items()}
        return {t: (data[t].volume if data.get(t) else None) for t in tickers}

    def bond_yield(self, day: dt.date) -> float | None:
        """调仓日或之前最近一期 10 年期国债收益率（百分数）。"""
        value = None
        for row in self.bond_yields:
            if row["date"] > day:
                break
            value = row["cn_10y"]
        return value


def collect_needed_metrics(presets: list[CriteriaPreset]) -> list[str]:
    """回测需要加载的财务指标（只查这些，避免全量 35 指标 × 49 期）。

    - 预设 quant_rules 的指标（派生指标如 cfo_to_ni / pe / pb / peg / fcf_yield_ttm /
      roe_ttm / roic_ttm / npl_ratio 经 required_data_metrics 换成底层财务指标）
    - 预设 qualitative 的 fact_check 所需指标（回测主线未用，一并保留防后续接线漏数）
    - 回测内部：总股本反推需要 net_income / eps；金融类型识别需要
      gross_loans / non_performing_loan / earned_premium / solvency_ar
    - 剔除快照字段（market_cap 等不在 financial_metrics）与派生指标名（不落库）
    """
    from screener.registry import derived_metrics, snapshot_fields
    from screener.valuation import required_data_metrics

    needed: set[str] = {"net_income", "eps"}
    needed |= {"gross_loans", "non_performing_loan", "earned_premium", "solvency_ar"}
    for preset in presets:
        rule_metrics = {r["metric"] for r in (preset.quant_rules or []) if r.get("metric")}
        needed |= required_data_metrics(rule_metrics)
        for item in preset.qualitative or []:
            if not isinstance(item, dict) or item.get("type") != "fact_check":
                continue
            check = item.get("check")
            if check == "cash_coverage":
                needed.add(item.get("metric") or "cash_ratio")
            elif check in ("receivable_divergence", "inventory_divergence"):
                needed |= {"accounts_receivable", "inventory", "revenue", "total_assets"}
            elif check == "goodwill_ratio":
                needed.add("goodwill_ratio")
    needed -= snapshot_fields()
    needed -= derived_metrics()
    return sorted(needed)


async def prepare_shared_data(
    db,
    start: dt.date,
    end: dt.date,
    skip_financial: bool = False,
    pull_daily: bool = False,
    metric_names: list[str] | None = None,
) -> SharedData:
    """票池/日线补漏/调仓日/行情/财务/股本/行业/基准 —— 一次预取。"""
    # 起始日闸门放最前（DB 访问之前）：新浪日线只有近 16 年，首根 bar ≤ 2010-08-31
    # 的票仅 1718/5222 只（33%），更早起点的票池大面积缺失、每期入选名单系统性偏差
    # ——宁可失败也不出带偏差的结论。想更早窗口必须先补 2005-2010 历史源（待办⑧）。
    if start < dt.date(2010, 9, 1):
        raise ValueError(
            f"回测起始日 {start} 早于 2010-09-01：本地价表（新浪源）在 2010-08 前只有 "
            "1718/5222 只票有数据，票池会大面积缺失、入选名单系统性偏差，拒绝计算。"
            "请把起点定在 2010-09-01 及之后；需要更早窗口先补 2005-2010 历史源"
        )

    tickers = sorted(await backtest_data.fetch_all_tickers(start, end, db=db))
    logger.info("票池=全市场本地价表票池：%d 只", len(tickers))

    # 默认只读本地表：外部 MySQL 是前复权口径（close 即复权价、无流通股本），
    # 落库走「同票先删再插」，对已按新口径重灌的票会直接毁掉它的历史序列。
    # 确实缺数时才手动带 --pull-daily，且拉完须把那几只按新口径重灌。
    if pull_daily:
        synced_tickers = await backtest_data.fetch_daily_from_mysql(db, tickers, start, end)
        await db.flush()
        logger.info("回测日线本次从外部库落库 %d 只", synced_tickers)
    if not await backtest_data._price_dates_from_pg(db, start, end):
        raise ValueError(
            f"本地 market.stock_prices 在 {start} ~ {end} 无价格日历："
            "先跑 tools\\rebuild_price_table.py 灌库，或确认窗口起点不早于库内最早交易日"
        )

    price_dates = await backtest_data._price_dates_from_pg(db, start, end)
    if not price_dates:
        raise ValueError("无价格日历（灌库后仍为空）")
    rebalance_dates = backtest.generate_rebalance_dates(price_dates, start, end)

    periods = sorted({backtest.pick_financial_period(d) for d in rebalance_dates})
    # TTM 切片：每期追加 上年 Q4 / 上年同期（roe_ttm / roic_ttm / fcf_yield_ttm 需要）
    all_periods = backtest_data.expand_financial_periods(periods)
    if skip_financial:
        logger.info("跳过历史财务补拉（--skip-financial）")
    else:
        await backtest_data.ensure_financial_periods(db, all_periods)
    asof_by_period: dict[tuple[int, str], dt.date] = {}
    for d in rebalance_dates:
        fp = backtest.pick_financial_period(d)
        asof_by_period[fp] = min(asof_by_period.get(fp, d), d)
    # 切片期次沿用其来源期的可见日（PIT）；若切片本身也是当期则取更早的 asof
    for fp, asof in list(asof_by_period.items()):
        for slice_fp in backtest_data.ttm_slice_periods(fp):
            previous = asof_by_period.get(slice_fp)
            asof_by_period[slice_fp] = min(previous, asof) if previous is not None else asof
    financials_by_period = await backtest_data._load_financials_by_period(
        db, all_periods, asof_by_period, metric_names=metric_names
    )

    all_tickers = tickers

    from market.models import StockIndustry, StockListing

    industry_map = {
        t: name
        for t, name in (
            await db.execute(select(StockIndustry.ticker, StockIndustry.industry_name))
        ).all()
    }
    from market.models import StockIndustryHistory

    hist_rows = (
        await db.execute(
            select(
                StockIndustryHistory.ticker,
                StockIndustryHistory.start_date,
                StockIndustryHistory.industry_name,
            ).order_by(StockIndustryHistory.ticker, StockIndustryHistory.start_date)
        )
    ).all()
    industry_history: dict[str, list[tuple[dt.date, str | None]]] = {}
    for t, d, name in hist_rows:
        industry_history.setdefault(t, []).append((d, name))
    logger.info("行业历史：%d 只 / %d 条", len(industry_history), len(hist_rows))

    listings = {
        t: (ld, dd)
        for t, ld, dd in (
            await db.execute(
                select(StockListing.ticker, StockListing.list_date, StockListing.delist_date)
            )
        ).all()
    }
    logger.info(
        "上市日期：%d 只（含退市 %d 只）",
        len(listings),
        sum(1 for _, dd in listings.values() if dd),
    )

    bond_yields = await backtest_data.fetch_bond_yield_history()
    logger.info("国债收益率历史：%d 条", len(bond_yields))

    bench = await backtest_data.fetch_index_daily(start, end)

    # 【核心优化】预取调仓日 + 最后交易日的全市场四列行情（内存字典）
    # 原结构：8 套预设 × 64 期 × ~4 次查询 = 2048 次查询；现：65 次一次性预取。
    # 不复权收盘 + 复权收盘 + 成交量 + 流通股本同一天合并为一次查询（扫多遍表是浪费）。
    fetch_days = sorted(set(rebalance_dates) | {price_dates[-1]})
    market_by_date: dict[dt.date, dict[str, backtest_data.DayBar]] = {}
    for i, day in enumerate(fetch_days, 1):
        market_by_date[day] = await backtest_data._load_day_market(db, day, all_tickers)
        if i % 16 == 0 or i == len(fetch_days):
            print(f"  行情预取 {i}/{len(fetch_days)} 天", flush=True)

    backtest_data.assert_adjusted_coverage(market_by_date)

    logger.info(
        "共享数据预取完成：%d 调仓期 / %d 只票 / 财务 %d 期（含 TTM 切片） / 行情 %d 天",
        len(rebalance_dates),
        len(all_tickers),
        len(all_periods),
        len(fetch_days),
    )
    return SharedData(
        start=start,
        end=end,
        tickers=all_tickers,
        rebalance_dates=rebalance_dates,
        last_trade_date=price_dates[-1],
        financials_by_period=financials_by_period,
        industry_map=industry_map,
        industry_history=industry_history,
        listings=listings,
        bond_yields=bond_yields,
        bench=bench,
        market_by_date=market_by_date,
    )


def _total_shares_from_fin(fin_entries: list | None) -> float | None:
    """从当期已披露财务反推总股本：net_income / eps。

    两者都是报告期累计值，比值 = 加权平均总股本（实测茅台 2024 年报
    862.28 亿 / 68.64 = 12.56 亿股，与真实总股本一致）。eps 缺失或为 0 → None，不猜。
    """
    if not fin_entries:
        return None
    vals = {e.metric_name: e.metric_value for e in fin_entries if e.metric_value is not None}
    ni, eps = vals.get("net_income"), vals.get("eps")
    if ni is None or eps is None or eps == 0:
        return None
    shares = ni / eps
    return shares if shares > 0 else None


def _apply_hygiene(
    snapshot_rows: list[dict],
    listings: dict[str, tuple[dt.date | None, dt.date | None]] | None = None,
    rdate: dt.date | None = None,
) -> tuple[list[dict], dict[str, int]]:
    """回测选股前的股票池卫生过滤（与实盘 pool.hygiene_reason 同口径 + 上市年限）。

    排除：ST/退市（快照行 name 为 ticker，回测暂无法识别历史 ST）、停牌（价/量/市值缺失或 0）、
    低换手（< SCREENER_MIN_TURNOVER）、小市值（< SCREENER_MIN_MARKET_CAP）、
    上市不满 1 年的次新股（list_date 来自 market.stock_listing）、已退市股。
    返回 (保留行, 各原因排除计数)。
    """
    kept: list[dict] = []
    excluded: dict[str, int] = {}
    for row in snapshot_rows:
        reason = hygiene_reason(row)
        if reason is None and listings and rdate is not None:
            info = listings.get(row["ticker"])
            if info:
                list_date, delist_date = info
                if list_date is not None and (rdate - list_date).days < 365:
                    reason = "new_listing"
                elif delist_date is not None and rdate >= delist_date:
                    reason = "delisted"
        if reason:
            excluded[reason] = excluded.get(reason, 0) + 1
            continue
        kept.append(row)
    return kept, excluded


def _merge_ttm_financials(
    fin: dict[str, list],
    financials_by_period: dict[tuple[int, str], dict[str, list]],
    fp: tuple[int, str],
) -> dict[str, list]:
    """当期财务 + TTM 历史切片（上年 Q4 / 上年同期）→ 供规则求值。

    仅规则求值使用（TTM 派生指标要跨期）；快照市值 / 总股本反推 / 金融类型
    判断仍只用当期 ``fin``，避免历史切片污染「当期是否有数据」的语义。
    """
    slice_maps = [
        financials_by_period.get(slice_fp, {}) for slice_fp in backtest_data.ttm_slice_periods(fp)
    ]
    if not any(slice_maps):
        return fin
    merged: dict[str, list] = {ticker: list(entries) for ticker, entries in fin.items()}
    for slice_map in slice_maps:
        for ticker, entries in slice_map.items():
            # 只给当期已有财务的票补历史切片：当期无数据的票不回退用陈旧历史
            if ticker in merged:
                merged[ticker].extend(entries)
    return merged


def _snapshot_market_fields(
    bar: backtest_data.DayBar | None,
    fin_entries: list | None = None,
) -> tuple[float | None, float | None, float | None]:
    """快照行的 (market_cap 总市值, float_market_cap 流通市值, turnover%)。

    market_cap = 不复权收盘 × 总股本（总股本由当期财务 net_income/eps 反推，PIT 无前视）；
    float_market_cap = 不复权收盘 × 当日流通 A 股股本（outstanding_share，逐日、零前视）；
    换手率 = 成交量 / 流通股本 × 100（新浪 volume 与 outstanding_share 同为「股」）。
    总股本缺失（eps 缺失/为 0）→ market_cap=None，走 missing_data_policy。
    """
    if bar is None or bar.close is None:
        return None, None, None
    float_cap = None
    turnover = None
    if bar.outstanding_share and bar.outstanding_share > 0:
        float_cap = bar.close * bar.outstanding_share
        if bar.volume and bar.volume > 0:
            turnover = bar.volume / bar.outstanding_share * 100.0
    total_shares = _total_shares_from_fin(fin_entries)
    market_cap = bar.close * total_shares if total_shares else None
    return market_cap, float_cap, turnover


def _bench_return_or_fail(bench: list[dict], buy_day: dt.date, sell_day: dt.date) -> float:
    """基准在 [buy_day, sell_day] 的收益；指数在该区间缺数据 → 直接失败，不做 0 替代。

    `backtest_data._bench_return` 在区间内不足两个收盘时静默返回 0，会把「基准数据
    缺口」伪装成「这段时间大盘没涨」，并破坏「同窗口各预设基准 CAGR 必须相等」这条
    不变量——缺口落在哪一期会随各预设的空仓期分布而变。宁可整轮失败也不出错误结论。
    """
    in_window = [b["close"] for b in bench if buy_day <= b["date"] <= sell_day]
    if len(in_window) < 2 or not in_window[0]:
        raise RuntimeError(
            f"基准指数在 {buy_day} ~ {sell_day} 覆盖不足（{len(in_window)} 个收盘）："
            "拒绝用 0 收益替代，请补齐基准数据或收窄回测窗口"
        )
    return backtest_data._bench_return(bench, buy_day, sell_day)


async def run_preset_backtest(db, preset: CriteriaPreset, shared: SharedData) -> dict:
    """单个预设的回测计算（数据来自 shared 预取，零查询，纯计算）。"""
    start = shared.start
    end = shared.end
    rebalance_dates = shared.rebalance_dates
    last_trade_date = shared.last_trade_date  # 真实最后交易日（末期卖出日）
    financials_by_period = shared.financials_by_period
    # 行业按调仓日取当时分类（见 shared.industry_on），不再直接用当前行业
    bond_yield = shared.bond_yield

    FINANCIAL_STYLES = {"financial", "bank", "insurance"}
    scope = preset.style_tag if preset.style_tag in FINANCIAL_STYLES else "industrial"
    logger.info("回测行业隔离 scope=%s", scope)

    bench = shared.bench

    cost_buy = settings.BACKTEST_COMMISSION_RATE + settings.BACKTEST_SLIPPAGE_RATE
    cost_sell = (
        settings.BACKTEST_COMMISSION_RATE
        + settings.BACKTEST_STAMP_DUTY_RATE
        + settings.BACKTEST_SLIPPAGE_RATE
    )

    # ④ 逐调仓期：选股 → 买入/卖出结算 → 期收益
    periods_result: list[dict] = []
    hygiene_totals: dict[str, int] = {}
    for i, rdate in enumerate(rebalance_dates):
        fp = backtest.pick_financial_period(rdate)
        fin = financials_by_period.get(fp, {})

        # 当日快照行：market_cap = 总市值（不复权收盘 × 总股本，总股本由当期 net_income/eps
        # 反推，PIT 无前视）；float_market_cap = 流通市值（× 当日流通 A 股股本）。
        # PE/PB/PS/FCF yield 与市值门槛统一用总市值，与实盘（新浪 mktcap）口径一致。
        bars = shared.market_by_date.get(rdate, {})
        closes = shared.day_closes(rdate)
        industry_at = shared.industry_on(rdate)
        snapshot_rows = []
        for t, close in closes.items():
            entries = fin.get(t, [])
            market_cap, float_market_cap, turnover = _snapshot_market_fields(bars.get(t), entries)
            fin_metrics = {entry.metric_name for entry in entries}
            if {"gross_loans", "non_performing_loan"} & fin_metrics:
                financial_type = "bank"
            elif {"earned_premium", "solvency_ar"} & fin_metrics:
                financial_type = "insurance"
            else:
                financial_type = None
            snapshot_rows.append(
                {
                    "ticker": t,
                    "name": t,
                    "price": close,
                    "market_cap": market_cap,
                    "float_market_cap": float_market_cap,
                    "turnover": turnover,
                    "industry": industry_at.get(t),
                    "financial_type": financial_type,
                    "bond_yield_10y": bond_yield(rdate),
                }
            )

        snapshot_rows, period_hygiene = _apply_hygiene(snapshot_rows, shared.listings, rdate)
        for reason, n in period_hygiene.items():
            hygiene_totals[reason] = hygiene_totals.get(reason, 0) + n
        cand_stats: dict = {}
        fin_merged = _merge_ttm_financials(fin, financials_by_period, fp)
        portfolio, _excluded = backtest.select_portfolio(
            rdate,
            preset.quant_rules,
            snapshot_rows,
            fin_merged,
            limit=20,
            scope=scope,
            stats=cand_stats,
        )
        candidate_count = cand_stats.get("candidate_count", 0)
        # 卖出日 = 下一调仓日；末期持有到最后一个交易日
        sell_date = rebalance_dates[i + 1] if i + 1 < len(rebalance_dates) else last_trade_date

        if not portfolio:
            # 空仓期：策略侧收益记 0（视作现金），基准收益仍按该区间指数涨跌照实计入。
            # 旧实现把 bench 也写成 0，等于把基准净值冻结在空仓段上，导致同一窗口下
            # 各预设的基准 CAGR 互不相同（空仓期落在哪几期各不相同），超额不可比。
            periods_result.append(
                backtest.build_period_result(
                    rdate,
                    sell_date,
                    period_return=0.0,
                    bench_return=_bench_return_or_fail(bench, rdate, sell_date),
                    empty=True,
                    invested_weight=0.0,
                    candidate_count=candidate_count,
                )
            )
            continue
        held_tickers = [c["ticker"] for c in portfolio]
        buy_prices = shared.day_settle_prices(rdate, held_tickers)
        sell_prices = shared.day_settle_prices(sell_date, held_tickers)
        buy_volumes = shared.day_volumes(rdate, held_tickers)
        sell_volumes = shared.day_volumes(sell_date, held_tickers)
        # 成交量为 0 → 停牌/不可交易（涨跌停未单独建模）
        buy_prices = {t: p for t, p in buy_prices.items() if (buy_volumes.get(t) or 0) > 0}
        sell_prices = {t: p for t, p in sell_prices.items() if (sell_volumes.get(t) or 0) > 0}
        holdings = backtest.compute_holding_returns(
            portfolio,
            buy_prices,
            sell_prices,
            cost_buy=cost_buy,
            cost_sell=cost_sell,
        )
        # 封顶等权：单票权重 ≤ 10%，超出部分以现金持有（等权 5% 时无封顶触发）
        weights = backtest.capped_equal_weights(len(holdings), cap=0.10)
        period_ret = backtest.weighted_period_return([h["return"] for h in holdings], weights)

        # 期结果统一由 build_period_result 产出（sell_date / period_days 必填，
        # 年化按实际天数依赖它们；bench 漏传会在签名处直接报错）
        periods_result.append(
            backtest.build_period_result(
                rdate,
                sell_date,
                period_return=period_ret,
                bench_return=_bench_return_or_fail(bench, rdate, sell_date),
                holdings=[
                    {k: h[k] for k in ("ticker", "name", "buy", "sell", "return", "suspended")}
                    for h in holdings
                ],
                invested_weight=sum(weights),
                candidate_count=candidate_count,
            )
        )

    # ⑤ 汇总（{"summary": {...}, "yearly": [...]}，原样落盘）
    stats = backtest.compute_nav_and_stats(
        periods_result, risk_free_rate=settings.BACKTEST_RISK_FREE_RATE
    )
    result = {
        "summary": {k: v for k, v in stats.items() if k != "yearly"},
        "yearly": stats["yearly"],
    }
    result["preset_name"] = preset.name
    result["start"] = start.isoformat()
    result["end"] = end.isoformat()
    # 自述信息由实跑结果生成：年化区间、调仓频率、所用财务期次、数据截止日。
    # 旧版把「2021Q3 起、约 3 年」写死，16 年窗口的报告里仍自称 3 年。
    used_periods = sorted({backtest.pick_financial_period(d) for d in rebalance_dates})
    fin_note = (
        "无可用财务期次"
        if not used_periods
        else (
            f"所用财务期次 {used_periods[0][0]} 年 {used_periods[0][1]} ~ "
            f"{used_periods[-1][0]} 年 {used_periods[-1][1]}"
        )
    )
    span_note = (
        "无有效调仓期"
        if not periods_result
        else (
            f"年化区间 {periods_result[0]['rebalance_date']} ~ "
            f"{periods_result[-1]['sell_date']}（{stats['total_days']:.0f} 自然日）"
        )
    )
    result["meta"] = {
        "weighting": "capped_equal (cap=10%, 超出部分现金持有)",
        "benchmark": "H00300（沪深300全收益指数，中证指数官方 TRI，含分红再投资）",
        # 一次完整往返的财富系数 = (1 - 卖出成本) / (1 + 买入成本)，负值即成本拖累。
        # 旧写法 (1+买入成本)(1-卖出成本)-1 把买入成本当成收益加成，成本少报约 6 倍。
        "total_cost_roundtrip": f"{(1 - cost_sell) / (1 + cost_buy) - 1:+.4%}",
        "years": round(stats["years"], 2),
        "requested_years": ARGS_YEARS,
        "requested_start": ARGS_START.isoformat() if ARGS_START else None,
        "requested_end": ARGS_END.isoformat() if ARGS_END else None,
        "annualization": "按实际自然日数年化（nav ** (365.25 / 区间天数)）",
        "periods_count": stats["periods_count"],
        "rebalance_per_year": round(stats["rebalance_per_year"], 2),
        "avg_period_days": round(stats["avg_period_days"], 1),
        "empty_periods": stats["empty_periods"],
        "hygiene_excluded": hygiene_totals,
        "limitations": [
            span_note,
            fin_note,
            f"价格数据截止 {last_trade_date}（末期持有到该日）",
            "基准为沪深300全收益指数 H00300（含分红再投资）",
            "历史 ST/退市状态未评估：数据源无带日期的证券简称，ST 股按正常股票处理",
            "2013 年前申万旧行业代码未映射时回退当前行业（轻微前视）",
            "存在幸存者偏差：已退市股票可能不在数据源中",
        ],
    }
    result["disclaimers"] = [
        (
            f"已计交易费用：佣金 {settings.BACKTEST_COMMISSION_RATE:.2%}、"
            f"卖出印花税 {settings.BACKTEST_STAMP_DUTY_RATE:.2%}、"
            f"单边滑点 {settings.BACKTEST_SLIPPAGE_RATE:.2%}"
        ),
        "基准为沪深300全收益指数 H00300（中证指数官方 TRI，含分红再投资）",
        "停牌（成交量为 0）按不可交易处理；涨跌停不可交易未单独建模",
        "选股前应用股票池卫生过滤：停牌 / 低换手(<0.05%) / 小市值(<10亿) / 上市不满 1 年",
        "历史 ST/退市状态未评估（数据源无带日期证券简称）；已退市股按 stock_listing 退市日排除",
        "总市值 = 调仓日不复权收盘价 × 总股本（由当期 net_income/eps 反推）；"
        "流通市值 = 收盘价 × 当日流通股本",
        "PB = 不复权收盘价 / 每股净资产（归母口径）；"
        "ROE(TTM) = TTM 归母净利 / 平均归母净资产，ROIC(TTM) 与 FCF 收益率为 TTM 拼合"
        "（上年年报 + 本期累计 − 上年同期；缺历史期时回退单期年化）",
        "扣非净利润未纳入回测：全市场量化规则在初筛前求值，扣非需逐票拉取，"
        "仅实时链路预留口径（pe_adj/net_income_adj），回测与实时 PE 存在口径差",
        "存在幸存者偏差：已退市股票可能不在数据源中",
        "行业分类按申万历史分类（计入日期）取调仓日当时行业；旧代码无名称时回退当前行业",
        "财务可见性：有公告日的指标按公告日过滤；缺失公告日的按披露截止日近似",
    ]
    return result


async def main() -> None:
    parse_args()
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = dt.date.today().strftime("%Y%m%d")
    tag = f"-{ARGS_TAG}" if ARGS_TAG else ""
    async with managed_session() as db:
        end = ARGS_END or dt.date.today()
        if ARGS_START is not None:
            start = ARGS_START
        else:
            start = end.replace(year=end.year - ARGS_YEARS)
        presets_by_name: dict[str, CriteriaPreset] = {}
        for name in PRESET_NAMES:
            preset = (
                await db.execute(select(CriteriaPreset).where(CriteriaPreset.name == name).limit(1))
            ).scalar_one_or_none()
            if preset is not None:
                presets_by_name[name] = preset
        metric_names = collect_needed_metrics(list(presets_by_name.values()))
        logger.info("回测加载财务指标过滤：%d 个 %s", len(metric_names), metric_names)
        print(f"预取共享数据（{start} ~ {end}）…", flush=True)
        shared = await prepare_shared_data(
            db,
            start,
            end,
            skip_financial=ARGS_SKIP_FINANCIAL,
            pull_daily=ARGS_PULL_DAILY,
            metric_names=metric_names,
        )
        print("共享数据预取完成，开始逐预设计算", flush=True)
        for name in PRESET_NAMES:
            preset = presets_by_name.get(name)
            if preset is None:
                print(f"[{name}] 预设不存在，跳过", flush=True)
                continue
            start_desc = ARGS_START.isoformat() if ARGS_START else f"backtest {ARGS_YEARS}y"
            end_desc = ARGS_END.isoformat() if ARGS_END else "today"
            print(f"[{name}] 开始回测（start={start_desc} end={end_desc}）…", flush=True)
            try:
                result = await run_preset_backtest(db, preset, shared)
                await db.commit()
            except Exception as e:  # noqa: BLE001 — 单预设失败不阻塞后续预设
                await db.rollback()
                print(f"[{name}] 失败: {e}", flush=True)
                logger.exception("回测失败 %s", name)
                continue
            path = REPORT_DIR / f"backtest-{name}{tag}-{stamp}.json"
            path.write_text(
                json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
            )
            s = result["summary"]
            print(
                f"[{name}] 完成 → {path.name} | CAGR={s.get('cagr')} "
                f"基准CAGR={s.get('bench_cagr')} 超额={s.get('excess_cagr')} "
                f"Sharpe={s.get('sharpe')} 最大回撤={s.get('max_drawdown')}",
                flush=True,
            )
    print("=== 回测脚本完成 ===", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
