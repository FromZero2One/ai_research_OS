"""回测核心 — 纯函数（调仓日生成、财务期选择、组合收益、净值指标）。

无 IO、无 LLM。确定性可单测；数据准备见 backtest_data.py。
口径（spec 2026-10-23）：
- 4 月调仓统一用上一年年报（Q4），不混用当年 Q1
- 收益一律前复权 close
- 停牌（卖出价缺失）→ 收益 0 + suspended 标注
- 最大回撤按调仓日净值序列（MVP 简化）
"""

from __future__ import annotations

import datetime as dt

# 报告期 → 披露完成截止日（Q4 年报为次年 4-30）
_DISCLOSURE_DEADLINE = {
    "Q1": (4, 30),     # 当年 4-30
    "Q2": (8, 31),     # 当年 8-31
    "Q3": (10, 31),    # 当年 10-31
    "Q4": (4, 30),     # 次年 4-30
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


def pick_financial_period(asof: dt.date) -> tuple[int, str]:
    """asof 日前最近一个**已完整披露**的报告期。

    4-30~8-30 窗口用上一年 Q4（年报优先于当年 Q1，spec 决策）。
    无已披露报告期（asof 太早）→ ValueError。
    """
    m = build_disclosure_map()
    candidates = [(d, yp) for yp, d in m.items() if d <= asof]
    if not candidates:
        raise ValueError(f"调仓日 {asof} 之前无任何已披露报告期")
    return max(candidates, key=lambda x: x[0])[1]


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
) -> tuple[list[dict], list[dict]]:
    """单期选股：行业隔离 → 量化规则求值 → 排名截断（复用 screening 纯函数）。

    scope 与实盘一致：industrial 排除金融股（口径不可比），financial/bank/
    insurance 只保留对应金融子行业；all 不过滤。
    """
    from screener.industry import candidate_matches_scope
    from screener.screening import evaluate_quant_rules, rank_candidates

    rows = snapshot_rows
    if scope and scope != "all":
        rows = [r for r in snapshot_rows if candidate_matches_scope(r, scope)]
    passed, excluded = evaluate_quant_rules(rows, preset_rules, financials_by_ticker)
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
        out.append({
            **cand, "buy": buy, "sell": sell, "return": return_row,
            "suspended": suspended,
        })
    return out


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
    cagr = nav ** (4.0 / n) - 1.0 if n > 0 and nav > 0 else 0.0
    bench_cagr = (
        bench_nav ** (4.0 / n) - 1.0 if n > 0 and bench_nav > 0 else 0.0
    )
    return {
        "periods_count": n,
        "start": periods[0].get("rebalance_date") if periods else None,
        "end": periods[-1].get("rebalance_date") if periods else None,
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
        "consistent_excess": (
            first["excess_cagr"] > 0 and second["excess_cagr"] > 0
        ),
        "disclaimer": "对半切分仅作稳健性观察；回测未做参数优化，不等同严格样本外验证。",
    }


def compute_nav_and_stats(
    periods: list[dict], risk_free_rate: float = 0.0
) -> dict:
    """调仓期收益序列 → 汇总指标 + 逐年明细。

    periods 每项含 year/rebalance_date/return/bench/holdings。
    风险指标按季度调仓年化（×√4）；risk_free_rate 为年化无风险利率。
    """
    nav = 1.0
    bench_nav = 1.0
    peak = 1.0
    max_dd = 0.0
    yearly: list[dict] = []
    for p in periods:
        nav *= 1.0 + p["return"]
        bench_nav *= 1.0 + p["bench"]
        peak = max(peak, nav)
        if peak > 0:
            max_dd = min(max_dd, nav / peak - 1.0)
        yearly.append({
            "year": p["year"],
            "rebalance_date": p["rebalance_date"],
            "return": p["return"],
            "bench": p["bench"],
            "excess": p["return"] - p["bench"],
            "nav": nav,
            "holdings": p.get("holdings", []),
        })

    n = len(periods)
    total_return = nav - 1.0
    bench_total = bench_nav - 1.0
    # CAGR：每期约一个季度 → 年化 = nav^(4/n) - 1
    cagr = nav ** (4.0 / n) - 1.0 if n > 0 and nav > 0 else 0.0
    bench_cagr = bench_nav ** (4.0 / n) - 1.0 if n > 0 and bench_nav > 0 else 0.0
    wins = sum(1 for y in yearly if y["excess"] > 0)

    import math
    import statistics

    returns = [float(p["return"]) for p in periods]
    period_rf = (1.0 + risk_free_rate) ** 0.25 - 1.0 if risk_free_rate > -1 else 0.0
    mean_excess = (
        statistics.fmean(returns) - period_rf if returns else 0.0
    )
    stdev = statistics.pstdev(returns) if len(returns) > 1 else 0.0
    annual_vol = stdev * math.sqrt(4)
    sharpe = mean_excess / stdev * math.sqrt(4) if stdev > 0 else 0.0

    downside = [min(r - period_rf, 0.0) for r in returns]
    downside_dev = (
        math.sqrt(statistics.fmean([d * d for d in downside])) if downside else 0.0
    )
    sortino = mean_excess / downside_dev * math.sqrt(4) if downside_dev > 0 else 0.0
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
        "split_sample": split_sample_stats(periods),
        "yearly": yearly,
    }
