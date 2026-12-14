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
前置：
- docker 依赖栈运行中（docker compose -f docker/docker-compose.yml up -d）
- .env 配置 BACKTEST_MYSQL_URL（外部 MySQL 前复权日线）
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
    a = ap.parse_args()
    global ARGS_YEARS, ARGS_START, ARGS_END, ARGS_TAG
    if a.years is not None:
        ARGS_YEARS = a.years
    if a.start:
        ARGS_START = dt.date.fromisoformat(a.start)
    if a.end:
        ARGS_END = dt.date.fromisoformat(a.end)
    ARGS_TAG = a.tag
    global ARGS_SKIP_FINANCIAL
    ARGS_SKIP_FINANCIAL = a.skip_financial


class SharedData:
    """跨预设共享的预取数据（一次查询，8 套预设复用）。

    预取范围：调仓日全市场收盘/成交量 + 最后交易日收盘/成交量（末期卖出价）。
    消除原结构里 8 套预设 × 64 期的重复查询（512 次万行查询 → 65 次）。
    """

    def __init__(
        self,
        start: dt.date,
        end: dt.date,
        tickers: list[str],
        rebalance_dates: list[dt.date],
        last_trade_date: dt.date,
        financials_by_period: dict,
        shares: dict[str, float],
        industry_map: dict[str, str | None],
        bond_yields: list[dict],
        bench: list[dict],
        market_by_date: dict[dt.date, dict[str, tuple[float | None, float | None]]],
    ) -> None:
        self.start = start
        self.end = end
        self.tickers = tickers
        self.rebalance_dates = rebalance_dates
        self.last_trade_date = last_trade_date
        self.financials_by_period = financials_by_period
        self.shares = shares
        self.industry_map = industry_map
        self.bond_yields = bond_yields
        self.bench = bench
        self.market_by_date = market_by_date

    def day_closes(self, day: dt.date, tickers: list[str] | None = None) -> dict[str, float]:
        data = self.market_by_date.get(day, {})
        if tickers is None:
            return {t: v[0] for t, v in data.items() if v[0] is not None}
        return {t: data[t][0] for t in tickers if data.get(t) and data[t][0] is not None}

    def day_volumes(
        self, day: dt.date, tickers: list[str] | None = None
    ) -> dict[str, float | None]:
        data = self.market_by_date.get(day, {})
        if tickers is None:
            return {t: v[1] for t, v in data.items()}
        return {t: data.get(t, (None, None))[1] for t in tickers}

    def bond_yield(self, day: dt.date) -> float | None:
        """调仓日或之前最近一期 10 年期国债收益率（百分数）。"""
        value = None
        for row in self.bond_yields:
            if row["date"] > day:
                break
            value = row["cn_10y"]
        return value


async def prepare_shared_data(
    db, start: dt.date, end: dt.date, skip_financial: bool = False
) -> SharedData:
    """票池/日线补漏/调仓日/行情/财务/股本/行业/基准 —— 一次预取。"""
    from company.models import Company

    MIN_ACTIVE_UNIVERSE = 100
    active = set(
        (await db.execute(select(Company.ticker).where(Company.is_active.is_(True))))
        .scalars()
        .all()
    )
    market = set(await backtest_data.fetch_all_tickers(start, end))
    if len(active) >= MIN_ACTIVE_UNIVERSE:
        overlap = active & market
        if len(overlap) >= MIN_ACTIVE_UNIVERSE:
            tickers = sorted(overlap)
            logger.info("票池=活跃公司 ∩ 外部日线：%d 只", len(tickers))
        else:
            tickers = sorted(market)
            logger.info(
                "活跃公司与外部日线交集过小（%d 只），改用全市场：%d 只",
                len(overlap),
                len(market),
            )
    else:
        tickers = sorted(market)
        logger.info("活跃公司票池过小（%d 只），改用全市场票池：%d 只", len(active), len(market))

    synced_tickers = await backtest_data.fetch_daily_from_mysql(db, tickers, start, end)
    if synced_tickers == 0 and not await backtest_data._price_dates_from_pg(db, start, end):
        raise ValueError("外部日线数据为空（BACKTEST_MYSQL_URL 或外部库不可用）")
    await db.flush()
    logger.info("回测日线本次落库 %d 只", synced_tickers)

    price_dates = await backtest_data._price_dates_from_pg(db, start, end)
    if not price_dates:
        raise ValueError("无价格日历（灌库后仍为空）")
    rebalance_dates = backtest.generate_rebalance_dates(price_dates, start, end)

    periods = sorted({backtest.pick_financial_period(d) for d in rebalance_dates})
    if skip_financial:
        logger.info("跳过历史财务补拉（--skip-financial）")
    else:
        await backtest_data.ensure_financial_periods(db, periods)
    asof_by_period: dict[tuple[int, str], dt.date] = {}
    for d in rebalance_dates:
        fp = backtest.pick_financial_period(d)
        asof_by_period[fp] = min(asof_by_period.get(fp, d), d)
    financials_by_period = await backtest_data._load_financials_by_period(
        db, periods, asof_by_period
    )

    all_tickers = tickers
    shares = await backtest_data._fetch_total_shares(db, all_tickers)

    from market.models import StockIndustry

    industry_map = {
        t: name
        for t, name in (
            await db.execute(select(StockIndustry.ticker, StockIndustry.industry_name))
        ).all()
    }

    bond_yields = await backtest_data.fetch_bond_yield_history()
    logger.info("国债收益率历史：%d 条", len(bond_yields))

    bench = await backtest_data.fetch_index_daily(start, end)

    # 【核心优化】预取调仓日 + 最后交易日的全市场收盘/成交量（内存字典）
    # 原结构：8 套预设 × 64 期 × ~4 次查询 = 2048 次查询；现：65 次一次性预取。
    # 收盘价+成交量同一天合并为一次双列查询（同一天扫两遍表是浪费）。
    fetch_days = sorted(set(rebalance_dates) | {price_dates[-1]})
    market_by_date: dict[dt.date, dict[str, tuple[float | None, float | None]]] = {}
    for i, day in enumerate(fetch_days, 1):
        market_by_date[day] = await backtest_data._load_day_market(db, day, all_tickers)
        if i % 16 == 0 or i == len(fetch_days):
            print(f"  行情预取 {i}/{len(fetch_days)} 天", flush=True)

    logger.info(
        "共享数据预取完成：%d 调仓期 / %d 只票 / 财务 %d 期 / 行情 %d 天",
        len(rebalance_dates),
        len(all_tickers),
        len(periods),
        len(fetch_days),
    )
    return SharedData(
        start=start,
        end=end,
        tickers=all_tickers,
        rebalance_dates=rebalance_dates,
        last_trade_date=price_dates[-1],
        financials_by_period=financials_by_period,
        shares=shares,
        industry_map=industry_map,
        bond_yields=bond_yields,
        bench=bench,
        market_by_date=market_by_date,
    )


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
    shares = shared.shares
    industry_map = shared.industry_map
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
    for i, rdate in enumerate(rebalance_dates):
        fp = backtest.pick_financial_period(rdate)
        fin = financials_by_period.get(fp, {})

        # 当日快照行：价格 + 近似市值（收盘价 × 当前总股本）
        closes = shared.day_closes(rdate)
        snapshot_rows = []
        for t, close in closes.items():
            shares_n = shares.get(t)
            fin_metrics = {entry.metric_name for entry in fin.get(t, [])}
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
                    "market_cap": close * shares_n if shares_n else None,
                    "turnover": None,
                    "industry": industry_map.get(t),
                    "financial_type": financial_type,
                    "bond_yield_10y": bond_yield(rdate),
                }
            )

        portfolio, _excluded = backtest.select_portfolio(
            rdate, preset.quant_rules, snapshot_rows, fin, limit=20, scope=scope
        )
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
                )
            )
            continue
        held_tickers = [c["ticker"] for c in portfolio]
        buy_prices = shared.day_closes(rdate, held_tickers)
        sell_prices = shared.day_closes(sell_date, held_tickers)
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
        "limitations": [
            span_note,
            fin_note,
            f"价格数据截止 {last_trade_date}（末期持有到该日）",
            "存在幸存者偏差：已退市股票可能不在数据源中",
        ],
    }
    result["disclaimers"] = [
        (
            f"已计交易费用：佣金 {settings.BACKTEST_COMMISSION_RATE:.2%}、"
            f"卖出印花税 {settings.BACKTEST_STAMP_DUTY_RATE:.2%}、"
            f"单边滑点 {settings.BACKTEST_SLIPPAGE_RATE:.2%}"
        ),
        "停牌（成交量为 0）按不可交易处理；涨跌停不可交易未单独建模",
        "市值为近似值：调仓日收盘价 × 当前总股本",
        "存在幸存者偏差：已退市股票可能不在数据源中",
        "财务可见性：有公告日的指标按公告日过滤；缺失公告日的按披露截止日近似",
        "估值与盈利指标为累计报告期口径，未做 TTM 归一；扣非净利润未纳入回测（仅实时链路取用）",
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
        print(f"预取共享数据（{start} ~ {end}）…", flush=True)
        shared = await prepare_shared_data(db, start, end, skip_financial=ARGS_SKIP_FINANCIAL)
        print("共享数据预取完成，开始逐预设计算", flush=True)
        for name in PRESET_NAMES:
            preset = (
                await db.execute(select(CriteriaPreset).where(CriteriaPreset.name == name).limit(1))
            ).scalar_one_or_none()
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
