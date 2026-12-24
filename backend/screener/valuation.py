"""估值与盈利质量派生指标 — 快照市值 + 财务数据（纯函数，零额外数据源）。

估值：
- PE(年化/TTM) = 总市值 / 净利润（TTM 优先；缺历史期时回退单期年化）
- PE(扣非) = 总市值 / TTM 扣非归母净利润（净利≤0 时无数据）
- PS(年化/TTM) = 总市值 / 营业收入
- PB = 不复权收盘价 / 每股净资产（归母口径，免股本解）
- fcf_yield_ttm = TTM FCFF / 总市值（%）

盈利质量：
- cfo_to_ni = TTM 经营现金流 / TTM 净利润（倍）
- cfo_to_revenue = TTM 经营现金流 / TTM 营业收入（%）
- accrual_ratio = (TTM 净利润 - TTM 经营现金流) / 最新总资产（%）
- roe_ttm = TTM 归母净利 / 平均归母净资产（%）
- roic_ttm = F10 ROIC 按 TTM 拼合（%）

TTM 公式：最新年报 + 本期累计 − 上年同期累计。
例：2026Q2 TTM = FY2025 + 2026H1 − 2025H1。
若历史期缺失，回退到「本期累计 × 年化系数」，并在报告中按现有口径展示。
"""

from __future__ import annotations

from market.domain import FinancialMetricEntry
from screener.periods import PERIOD_RANK, period_key
from screener.registry import derived_inputs, derived_metrics

VALUATION_METRICS: frozenset[str] = derived_metrics("valuation")
QUALITY_METRICS: frozenset[str] = derived_metrics("quality")
BANK_METRICS: frozenset[str] = derived_metrics("bank")


def _inputs_of(metrics: frozenset[str]) -> frozenset[str]:
    return frozenset().union(*(derived_inputs(metric) for metric in metrics))


VALUATION_INPUTS: frozenset[str] = _inputs_of(VALUATION_METRICS)
QUALITY_INPUTS: frozenset[str] = _inputs_of(QUALITY_METRICS)
BANK_INPUTS: frozenset[str] = _inputs_of(BANK_METRICS)

_VALUATION_INPUT_MAP: dict[str, frozenset[str]] = {
    metric: derived_inputs(metric) for metric in VALUATION_METRICS
}
_QUALITY_INPUT_MAP: dict[str, frozenset[str]] = {
    metric: derived_inputs(metric) for metric in QUALITY_METRICS
}

_PERIOD_ANNUALIZE = {1: 4.0, 2: 2.0, 3: 4.0 / 3.0, 4: 1.0}


def annualization_factor(period: str | None) -> float:
    """年初至今累计值 → 年化值的乘数。未知期次按年报处理（×1）。"""
    return _PERIOD_ANNUALIZE.get(PERIOD_RANK.get(period or "", 4), 1.0)


def _metric_latest(
    entries: list[FinancialMetricEntry], metric: str
) -> tuple[float | None, str | None]:
    """返回 (最新值, 该值所属期次)。同 metric 多期时按 (year, period) 取最大。"""
    best: tuple[tuple[int, int], float, str] | None = None
    for entry in entries:
        if entry.metric_name != metric or entry.metric_value is None:
            continue
        key = period_key(entry.fiscal_year, entry.fiscal_period)
        if best is None or key > best[0]:
            best = (key, entry.metric_value, entry.fiscal_period)
    return (best[1], best[2]) if best else (None, None)


def _latest_period(entries: list[FinancialMetricEntry]) -> str | None:
    best: tuple[tuple[int, int], str] | None = None
    for entry in entries:
        key = period_key(entry.fiscal_year, entry.fiscal_period)
        if best is None or key > best[0]:
            best = (key, entry.fiscal_period)
    return best[1] if best else None


def _period_values(
    entries: list[FinancialMetricEntry], metric: str
) -> dict[tuple[int, str], float]:
    values: dict[tuple[int, str], float] = {}
    for entry in entries:
        if entry.metric_name != metric or entry.metric_value is None:
            continue
        values[(entry.fiscal_year, entry.fiscal_period)] = entry.metric_value
    return values


def _latest_entry_key(entries: list[FinancialMetricEntry]) -> tuple[int, str] | None:
    keys = {
        (entry.fiscal_year, entry.fiscal_period)
        for entry in entries
        if entry.metric_value is not None
    }
    if not keys:
        return None
    return max(keys, key=lambda k: period_key(k[0], k[1]))


def _metric_at_latest_period(entries: list[FinancialMetricEntry], metric: str) -> float | None:
    """取「最新报告期」该指标值；最新期缺失时返回 None（不回退到历史切片）。"""
    latest = _latest_entry_key(entries)
    if latest is None:
        return None
    return _period_values(entries, metric).get(latest)


def ttm_value(entries: list[FinancialMetricEntry], metric: str) -> tuple[float | None, bool]:
    """返回 (值, 是否为严格 TTM)。

    年报直接作为 TTM；季报用「上年年报 + 本期累计 − 上年同期」；历史期缺失
    时回退到单期年化（is_ttm=False）。无数据返回 (None, False)。
    """
    values = _period_values(entries, metric)
    if not values:
        return (None, False)

    latest_key = max(values, key=lambda k: period_key(k[0], k[1]))
    year, period = latest_key
    rank = PERIOD_RANK.get(period, 0)
    current = values[latest_key]
    if rank == 4:
        return (current, True)

    prev_same = values.get((year - 1, period))
    prev_annual = values.get((year - 1, "Q4"))
    if prev_annual is None:
        prev_annual = values.get((year - 1, "Annual"))
    if prev_same is not None and prev_annual is not None:
        return (prev_annual + current - prev_same, True)

    # 历史期缺失：保留旧口径（单期年化），避免整个指标不可用
    return (current * annualization_factor(period), False)


def _positive_float(value: object) -> float | None:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def derive_valuation(
    candidate: dict, financials: list[FinancialMetricEntry]
) -> dict[str, float | None]:
    """从快照 + 财务派生 PE/PB/PS/FCF 收益率。

    PE/PS/FCF 收益率用 TTM（缺历史期回退年化）；PB 用不复权价 / 每股净资产
    （BPS 为归母口径，股本被约掉，与市值口径统一）。market_cap 为总市值
    （实盘新浪 mktcap / 回测 close × 总股本），口径一致。
    """
    result: dict[str, float | None] = {metric: None for metric in VALUATION_METRICS}
    price = _positive_float(candidate.get("price"))
    if price is not None:
        bvps = _metric_at_latest_period(financials, "bvps")
        if bvps is not None and bvps > 0:
            result["pb"] = price / bvps

    market_cap = _positive_float(candidate.get("market_cap"))
    if market_cap is None:
        return result

    net_income, _ = ttm_value(financials, "net_income")
    revenue, _ = ttm_value(financials, "revenue")
    net_income_adj, _ = ttm_value(financials, "net_income_adj")

    if net_income is not None and net_income > 0:
        result["pe"] = market_cap / net_income
    if net_income_adj is not None and net_income_adj > 0:
        result["pe_adj"] = market_cap / net_income_adj
    if revenue is not None and revenue > 0:
        result["ps"] = market_cap / revenue

    growth, _ = _metric_latest(financials, "net_income_growth")
    if result["pe"] is not None and growth is not None and growth > 0:
        result["peg"] = result["pe"] / growth

    fcff, _ = _metric_latest(financials, "fcff")
    if fcff is not None:
        result["fcf_yield"] = fcff / market_cap * 100
    fcff_ttm, _ = ttm_value(financials, "fcff")
    if fcff_ttm is not None:
        result["fcf_yield_ttm"] = fcff_ttm / market_cap * 100
    return result


def _derive_roe_ttm(
    entries: list[FinancialMetricEntry], ttm_net_income: float | None
) -> float | None:
    """ROE(TTM) = TTM 归母净利 / 平均归母净资产 × 100。

    归母净资产 = 每股净资产 × 总股本；总股本由同报告期 net_income / eps 反推
    （两者均为累计值，比值即加权平均总股本）。平均归母净资产取「上年同期期末
    与本期期末」的均值；上年同期 BPS 缺失时回退用本期 BPS 单点近似。
    """
    if ttm_net_income is None:
        return None
    latest_key = _latest_entry_key(entries)
    if latest_key is None:
        return None
    bvps_values = _period_values(entries, "bvps")
    end_bvps = bvps_values.get(latest_key)
    if end_bvps is None or end_bvps <= 0:
        return None
    net_income_cur = _period_values(entries, "net_income").get(latest_key)
    eps_cur = _period_values(entries, "eps").get(latest_key)
    if net_income_cur is None or eps_cur is None or eps_cur == 0:
        return None
    shares = net_income_cur / eps_cur
    if shares <= 0:
        return None
    year, period = latest_key
    begin_bvps = bvps_values.get((year - 1, period))
    avg_bvps = (
        (begin_bvps + end_bvps) / 2.0 if begin_bvps is not None and begin_bvps > 0 else end_bvps
    )
    equity = avg_bvps * shares
    if equity <= 0:
        return None
    return ttm_net_income / equity * 100


def derive_quality(entries: list[FinancialMetricEntry]) -> dict[str, float | None]:
    """盈利质量：现金流/净利润、现金流/营收、应计比率、TTM ROE/ROIC。"""
    result: dict[str, float | None] = {metric: None for metric in QUALITY_METRICS}
    ocf, _ = ttm_value(entries, "operating_cash_flow")
    net_income, _ = ttm_value(entries, "net_income")
    revenue, _ = ttm_value(entries, "revenue")
    assets, _ = _metric_latest(entries, "total_assets")

    if ocf is not None and net_income is not None and net_income > 0:
        result["cfo_to_ni"] = ocf / net_income
    if ocf is not None and revenue is not None and revenue > 0:
        result["cfo_to_revenue"] = ocf / revenue * 100
    if ocf is not None and net_income is not None and assets is not None and assets > 0:
        result["accrual_ratio"] = (net_income - ocf) / assets * 100
    result["roe_ttm"] = _derive_roe_ttm(entries, net_income)
    roic_ttm, _ = ttm_value(entries, "roic")
    result["roic_ttm"] = roic_ttm
    return result


def derive_bank_metrics(entries: list[FinancialMetricEntry]) -> dict[str, float | None]:
    """银行专属派生指标：不良贷款率 = 不良贷款 / 贷款总额 × 100。"""
    npl, _ = _metric_latest(entries, "non_performing_loan")
    loans, _ = _metric_latest(entries, "gross_loans")
    ratio = npl / loans * 100 if npl is not None and loans and loans > 0 else None
    return {"npl_ratio": ratio}


def required_data_metrics(rule_metrics: set[str]) -> set[str]:
    """规则里出现派生指标时，精确追加计算它们所需的底层财务指标。"""
    metrics = set(rule_metrics)
    derived = metrics & derived_metrics()
    extra = set().union(*(derived_inputs(metric) for metric in derived)) if derived else set()
    return (metrics - derived) | extra
