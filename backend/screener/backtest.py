"""回测核心 — 纯函数（调仓日生成、财务期选择、组合收益、净值指标）。

无 IO、无 LLM。确定性可单测；数据准备见 backtest_data.py。
口径（spec 2026-10-23）：
- 4 月调仓统一用上一年年报（Q4），不混用当年 Q1
- 收益一律前复权 close
- 停牌（卖出价缺失）→ 收益 0 + suspended 标注
- 最大回撤按调仓日净值序列（MVP 简化）
- 年化按实际自然日数（365.25/天），风险指标同一口径；调仓一年约 3 期而非 4 期
"""

from __future__ import annotations

import datetime as dt
import math
import statistics

# 报告期 → 披露完成截止日（Q4 年报为次年 4-30）
_DISCLOSURE_DEADLINE = {
    "Q1": (4, 30),  # 当年 4-30
    "Q2": (8, 31),  # 当年 8-31
    "Q3": (10, 31),  # 当年 10-31
    "Q4": (4, 30),  # 次年 4-30
}


def build_disclosure_map(
    start_year: int = 1995, end_year: int = 2030
) -> dict[tuple[int, str], dt.date]:
    """报告期 (year, period) → 披露截止日。"""
    m: dict[tuple[int, str], dt.date] = {}
    for year in range(start_year, end_year):
        for period, (month, day) in _DISCLOSURE_DEADLINE.items():
            reveal_year = year + 1 if period == "Q4" else year
            m[(year, period)] = dt.date(reveal_year, month, day)
    return m


def pick_financial_period(
    asof: dt.date,
    disclosure_map: dict[tuple[int, str], dt.date] | None = None,
) -> tuple[int, str]:
    """asof 日前最近一个**已完整披露**的报告期。

    4-30~8-30 窗口用上一年 Q4（年报优先于当年 Q1，spec 决策）。
    无已披露报告期（asof 太早）→ ValueError。

    上年 Q4 的披露截止日（次年 4-30）与当年 Q1 的截止日是同一天，平票必须按规则
    判定而不是依赖 dict 构造顺序——旧实现靠 `max()` 平票取先者碰巧命中年报，任何
    改动（调整构造顺序、换映射类型）都可能悄悄翻转成当年 Q1。
    disclosure_map 只为让平票行为可单测（可注入乱序映射），生产调用不传。
    """
    m = disclosure_map if disclosure_map is not None else build_disclosure_map()
    candidates = [(d, yp) for yp, d in m.items() if d <= asof]
    if not candidates:
        raise ValueError(f"调仓日 {asof} 之前无任何已披露报告期")
    latest = max(d for d, _ in candidates)
    tied = sorted(yp for d, yp in candidates if d == latest)
    if len(tied) > 1:
        annual = [yp for yp in tied if yp[1] == "Q4"]
        if len(annual) != 1:
            raise ValueError(f"调仓日 {asof} 报告期平票且无唯一年报可取：{tied}")
        return annual[0]
    return tied[0]


def generate_rebalance_dates(
    price_dates: list[dt.date], start: dt.date, end: dt.date
) -> list[dt.date]:
    """每个披露截止日（落在区间内）后的首个交易日，升序去重。

    price_dates 为空 → ValueError("无价格日历")，不产出退化回测。
    """
    if not price_dates:
        raise ValueError("无价格日历")
    sorted_days = sorted(set(price_dates))
    m = build_disclosure_map()
    cutoffs = sorted({d for d in m.values() if start <= d <= end})
    out: list[dt.date] = []
    for cutoff in cutoffs:
        first = next((d for d in sorted_days if d > cutoff), None)
        if first is not None and first not in out:
            out.append(first)
    return sorted(out)


def select_portfolio(
    rebalance_date: dt.date,
    preset_rules: list[dict],
    snapshot_rows: list[dict],
    financials_by_ticker: dict[str, list],
    limit: int = 20,
    scope: str = "all",
    stats: dict | None = None,
) -> tuple[list[dict], list[dict]]:
    """单期选股：行业隔离 → 量化规则求值 → 排名截断（复用 screening 纯函数）。

    scope 与实盘一致：industrial 排除金融股（口径不可比），financial/bank/
    insurance 只保留对应金融子行业；all 不过滤。
    stats 可选输出字典：写入 `candidate_count` = 规则命中数（排名截断前），
    供验收门槛 5（按月候选数落差）复核。
    """
    from screener.industry import candidate_matches_scope
    from screener.screening import evaluate_quant_rules, rank_candidates

    rows = snapshot_rows
    if scope and scope != "all":
        rows = [r for r in snapshot_rows if candidate_matches_scope(r, scope)]
    passed, excluded = evaluate_quant_rules(rows, preset_rules, financials_by_ticker)
    if stats is not None:
        stats["candidate_count"] = len(passed)
    ranked = rank_candidates(passed, limit=limit)
    return ranked, excluded


def capped_equal_weights(n: int, cap: float = 0.10) -> list[float]:
    """封顶等权：等权 1/n，单票权重超过 cap 时截断。

    等权场景所有票权重相同，只有两种状态：
    - 1/n ≤ cap：无票超限，原样返回（和恒为 1）
    - 1/n > cap（即 n < 1/cap）：全体票都超限，统一截到 cap；
      截断后和 = cap·n < 1，剩余额度没有未超限票可承接 →
      以现金形式持有（模拟实盘无法强行满仓的约束），权重列表 sum < 1。
    """
    if n <= 0:
        raise ValueError("n 必须 > 0")
    if cap <= 0 or cap > 1:
        raise ValueError("cap 必须在 (0, 1]")
    equal = 1.0 / n
    if equal <= cap:
        return [equal] * n
    return [cap] * n


def weighted_period_return(returns: list[float], weights: list[float]) -> float:
    """加权期收益：sum(w_i * r_i)。权重和 ≤ 1（差额=现金，收益 0）。长度不一致 raise。"""
    if len(returns) != len(weights):
        raise ValueError("returns 与 weights 长度不一致")
    if not returns:
        return 0.0
    return sum(w * r for w, r in zip(weights, returns))


def compute_holding_returns(
    portfolio: list[dict],
    buy_prices: dict[str, float],
    sell_prices: dict[str, float],
    cost_buy: float = 0.0,
    cost_sell: float = 0.0,
) -> list[dict]:
    """组合各票买入→卖出的持有期收益（含交易成本）。

    cost_buy / cost_sell 为单边成本率（佣金 + 滑点；卖出再加印花税）。
    买入价或卖出价缺失（停牌/不可交易）→ 收益 0 + suspended。
    """
    out = []
    for cand in portfolio:
        ticker = cand["ticker"]
        buy = buy_prices.get(ticker)
        sell = sell_prices.get(ticker)
        if buy is None:
            return_row = 0.0
            suspended = True
        elif sell is None:
            return_row = 0.0
            suspended = True
        else:
            net_buy = buy * (1.0 + cost_buy)
            net_sell = sell * (1.0 - cost_sell)
            return_row = net_sell / net_buy - 1.0
            suspended = False
        out.append(
            {
                **cand,
                "buy": buy,
                "sell": sell,
                "return": return_row,
                "suspended": suspended,
            }
        )
    return out


_DAYS_PER_YEAR = 365.25


def annualize(nav: float, days: float) -> float:
    """按**实际自然日数**年化：`nav ** (365.25 / days) - 1`。

    调仓频率不是整季度：披露截止日只有 4-30 / 8-31 / 10-31 三个，一年实际 3 期。
    旧实现写死 `nav ** (4 / 期数)`，在 16 年窗口上把约 17.7% 的年化报成 25.2%。
    nav<=0 或 days<=0 → 0.0（与旧实现对空序列的处理一致，不 raise）。
    """
    if nav <= 0 or days <= 0:
        return 0.0
    return nav ** (_DAYS_PER_YEAR / days) - 1.0


def _period_days(period: dict) -> int:
    """单期自然日数；字段缺失或与日期不自洽 → 直接报错。

    宁可让回测跑不完，也不静默退回「每期一个季度」的假设——那正是年化虚高的成因。
    """
    days = period.get("period_days")
    buy = period.get("rebalance_date")
    sell = period.get("sell_date")
    if days is None or buy is None or sell is None:
        raise ValueError(f"调仓期 {buy} 缺少 sell_date/period_days：年化按实际天数，字段必须齐全")
    days = int(days)
    from_dates = (dt.date.fromisoformat(str(sell)) - dt.date.fromisoformat(str(buy))).days
    if from_dates != days:
        raise ValueError(f"调仓期 {buy} 的 sell_date 与 period_days 不一致：{from_dates} != {days}")
    return days


def _total_days(periods: list[dict]) -> float:
    """区间总自然日数 = 各期 period_days 之和（各期首尾相接，覆盖整段区间）。"""
    return float(sum(_period_days(p) for p in periods))


def build_period_result(
    rebalance_date: dt.date,
    sell_date: dt.date,
    *,
    period_return: float,
    bench_return: float,
    holdings: list[dict] | None = None,
    empty: bool = False,
    invested_weight: float | None = None,
    candidate_count: int | None = None,
) -> dict:
    """单期结果的唯一出口（回测每一期都必须经此构造）。

    `bench_return` 是**必填**参数：空仓期策略侧收益记 0（视为现金），基准收益仍要按
    该区间指数收益照常计入。旧实现在空仓期把 bench 写成 0，等于把基准净值冻结在空仓
    段上，导致同一窗口下八套预设的「基准 CAGR」互不相同，跨预设的超额不可比。
    invested_weight = 该期实际投入权重（≤1，差额为现金），供暴露度统计使用。
    candidate_count = 规则命中数（截断前，空仓期可为 0），供验收门槛 5 按月复核。
    """
    if sell_date <= rebalance_date:
        raise ValueError(f"卖出日 {sell_date} 必须晚于调仓日 {rebalance_date}")
    return {
        "year": rebalance_date.year,
        "rebalance_date": rebalance_date.isoformat(),
        "sell_date": sell_date.isoformat(),
        "period_days": (sell_date - rebalance_date).days,
        "return": 0.0 if empty else float(period_return),
        "bench": float(bench_return),
        "holdings": holdings or [],
        "empty": empty,
        "invested_weight": invested_weight,
        "candidate_count": candidate_count,
    }


def _segment_stats(periods: list[dict]) -> dict:
    """一段调仓期序列的净值/基准/回撤/胜率（分段稳健性用）。"""
    nav = 1.0
    bench_nav = 1.0
    peak = 1.0
    max_dd = 0.0
    wins = 0
    for p in periods:
        nav *= 1.0 + p["return"]
        bench_nav *= 1.0 + p["bench"]
        peak = max(peak, nav)
        if peak > 0:
            max_dd = min(max_dd, nav / peak - 1.0)
        if p["return"] > p["bench"]:
            wins += 1
    n = len(periods)
    days = _total_days(periods)
    cagr = annualize(nav, days)
    bench_cagr = annualize(bench_nav, days)
    return {
        "periods_count": n,
        "start": periods[0].get("rebalance_date") if periods else None,
        # 区间终点是卖出日而非调仓日：末期持有到最后一个交易日
        "end": periods[-1].get("sell_date") if periods else None,
        "total_days": days,
        "total_return": nav - 1.0,
        "bench_total_return": bench_nav - 1.0,
        "cagr": cagr,
        "bench_cagr": bench_cagr,
        "excess_cagr": cagr - bench_cagr,
        "max_drawdown": max_dd,
        "win_rate": wins / n if n else 0.0,
    }


def split_sample_stats(periods: list[dict]) -> dict | None:
    """样本对半切分（前半/后半）→ 稳健性观察。

    本回测不做参数优化，因此这不是严格意义的样本外验证；它用于检查
    超额收益是否只集中在某一段行情。期数 < 4 时不足以分段，返回 None。
    """
    n = len(periods)
    if n < 4:
        return None
    mid = n // 2
    first = _segment_stats(periods[:mid])
    second = _segment_stats(periods[mid:])
    return {
        "first_half": first,
        "second_half": second,
        "consistent_excess": (first["excess_cagr"] > 0 and second["excess_cagr"] > 0),
        "disclaimer": "对半切分仅作稳健性观察；回测未做参数优化，不等同严格样本外验证。",
    }


def compute_nav_and_stats(periods: list[dict], risk_free_rate: float = 0.0) -> dict:
    """调仓期收益序列 → 汇总指标 + 逐年明细。

    periods 每项须由 build_period_result 产出（含 rebalance_date / sell_date /
    period_days / return / bench / holdings）。所有年化一律按**实际自然日数**；
    risk_free_rate 为年化无风险利率，逐期按其实际持有天数折算。
    """
    nav = 1.0
    bench_nav = 1.0
    peak = 1.0
    max_dd = 0.0
    yearly: list[dict] = []
    days_list: list[int] = []
    for p in periods:
        days = _period_days(p)
        days_list.append(days)
        nav *= 1.0 + p["return"]
        bench_nav *= 1.0 + p["bench"]
        peak = max(peak, nav)
        if peak > 0:
            max_dd = min(max_dd, nav / peak - 1.0)
        yearly.append(
            {
                "year": p["year"],
                "rebalance_date": p["rebalance_date"],
                "sell_date": p["sell_date"],
                "period_days": days,
                "empty": bool(p.get("empty", False)),
                "return": p["return"],
                "bench": p["bench"],
                "excess": p["return"] - p["bench"],
                "nav": nav,
                "holdings": p.get("holdings", []),
                "candidate_count": p.get("candidate_count"),
            }
        )

    n = len(periods)
    total_days = float(sum(days_list))
    years = total_days / _DAYS_PER_YEAR
    avg_days = total_days / n if n else 0.0
    total_return = nav - 1.0
    bench_total = bench_nav - 1.0
    cagr = annualize(nav, total_days)
    bench_cagr = annualize(bench_nav, total_days)
    wins = sum(1 for y in yearly if y["excess"] > 0)

    returns = [float(p["return"]) for p in periods]
    # 无风险利率按该期实际持有天数折算（一年约 3 期，不再一律按季度的 0.25 次方）
    period_excess = [
        r - ((1.0 + risk_free_rate) ** (d / _DAYS_PER_YEAR) - 1.0)
        for r, d in zip(returns, days_list)
    ]
    mean_excess = statistics.fmean(period_excess) if period_excess else 0.0
    stdev = statistics.pstdev(returns) if len(returns) > 1 else 0.0
    ann_factor = math.sqrt(_DAYS_PER_YEAR / avg_days) if avg_days > 0 else 0.0
    annual_vol = stdev * ann_factor
    sharpe = mean_excess / stdev * ann_factor if stdev > 0 else 0.0

    downside = [min(e, 0.0) for e in period_excess]
    downside_dev = math.sqrt(statistics.fmean([x * x for x in downside])) if downside else 0.0
    sortino = mean_excess / downside_dev * ann_factor if downside_dev > 0 else 0.0
    calmar = cagr / abs(max_dd) if max_dd < 0 else 0.0

    return {
        "total_return": total_return,
        "bench_total_return": bench_total,
        "cagr": cagr,
        "bench_cagr": bench_cagr,
        "excess_cagr": cagr - bench_cagr,
        "max_drawdown": max_dd,
        "annual_volatility": annual_vol,
        "sharpe": sharpe,
        "sortino": sortino,
        "calmar": calmar,
        "win_rate": wins / n if n else 0.0,
        "periods_count": n,
        # 年化口径可追溯：区间自然日数、实际年数、每期均天数、一年几期、空仓期数
        "total_days": total_days,
        "years": years,
        "avg_period_days": avg_days,
        "rebalance_per_year": n / years if years > 0 else 0.0,
        "empty_periods": sum(1 for y in yearly if y["empty"]),
        "split_sample": split_sample_stats(periods),
        "yearly": yearly,
    }
