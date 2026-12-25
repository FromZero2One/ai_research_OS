"""数据契约纯函数校验（无 IO、无 DB）— 采集发布前的质量闸门。

采集链路「取数 → 契约校验 → 原始落盘 + ingest_runs → 通过才发布到消费表」；
校验失败只记 ``data_freshness`` error 与 ``ingest_runs`` rejected，不污染消费表。
阈值集中在本模块常量，首日实跑若误报按实际数据修正并记录，不得为过闸门放宽。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime

# 各数据集最小行数（全市场接口正常数千行；缺失/残缺页会显著低于下限）
DATASET_MIN_ROWS: dict[str, int] = {
    "market_snapshot": 1000,
    "yjbb": 1000,
    "zcfz": 1000,
    "xjll": 1000,
    "main_finance": 1000,
    "sy": 200,
    "fhps": 200,
}

# 财务 6 数据集原始行里的 ticker 列名（不同东财接口列名不一致）
DATASET_TICKER_FIELD: dict[str, str] = {
    "yjbb": "股票代码",
    "zcfz": "股票代码",
    "xjll": "股票代码",
    "sy": "股票代码",
    "fhps": "代码",
    "main_finance": "SECURITY_CODE",
}

# 全市场快照（hs_a）只含沪深 A 股 0/3/6 开头；财务全市场接口还含北交所 8/9 开头
_A_SHARE_TICKER = re.compile(r"^[036]\d{5}$")
_ANY_A_TICKER = re.compile(r"^\d{6}$")

# 覆盖率阈值（快照选股所需字段）
_SNAPSHOT_COVERAGE_FIELDS = (
    "name",
    "turnover",
    "market_cap",
    "float_market_cap",
    "outstanding_share",
)
_MIN_COVERAGE = 0.90
_MIN_VALID_TICKER_RATIO = 0.99
_MAX_FINANCIAL_DUP_RATIO = 0.05


@dataclass(frozen=True)
class ContractResult:
    """一次契约校验的结果：``errors`` 为空 ⇔ ``ok=True``。"""

    ok: bool
    errors: list[str] = field(default_factory=list)
    stats: dict[str, float] = field(default_factory=dict)


def _ratio(numerator: int, denominator: int) -> float:
    return numerator / denominator if denominator else 0.0


def _as_float(value: object) -> float | None:
    """转 float；None/空串/占位符/NaN/非法值 → None。"""
    if value in (None, "", "-"):
        return None
    try:
        f = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return None if f != f else f


def _result(errors: list[str], stats: dict[str, float]) -> ContractResult:
    return ContractResult(ok=not errors, errors=errors, stats=stats)


def validate_market_snapshot(
    rows: list[dict] | None, *, min_rows: int | None = None
) -> ContractResult:
    """全市场快照契约：行数、ticker 合法性/唯一性、价格值域、关键字段覆盖率。"""
    errors: list[str] = []
    total = len(rows) if rows else 0
    if not rows:
        return _result(["空响应: 全市场快照为空"], {"row_count": 0.0})
    if min_rows is None:
        min_rows = DATASET_MIN_ROWS["market_snapshot"]
    if total < min_rows:
        errors.append(f"行数不足: {total} < {min_rows}")

    valid_tickers = 0
    tickers: list[str] = []
    for row in rows:
        ticker = str(row.get("ticker") or "").strip()
        if _A_SHARE_TICKER.match(ticker):
            valid_tickers += 1
        if ticker:
            tickers.append(ticker)
    valid_ratio = _ratio(valid_tickers, total)
    if valid_ratio < _MIN_VALID_TICKER_RATIO:
        errors.append(f"ticker 合法比例过低: {valid_ratio:.4f} < {_MIN_VALID_TICKER_RATIO}")

    dup_tickers = len(tickers) - len(set(tickers))
    if dup_tickers > 0:
        errors.append(f"存在重复 ticker: {dup_tickers} 行")

    bad_close = 0
    bad_market_cap = 0
    bad_turnover = 0
    coverage = {name: 0 for name in _SNAPSHOT_COVERAGE_FIELDS}
    for row in rows:
        close = _as_float(row.get("close"))
        if close is None or close <= 0:
            bad_close += 1
        market_cap = _as_float(row.get("market_cap"))
        if market_cap is not None:
            coverage["market_cap"] += 1
            if market_cap <= 0:
                bad_market_cap += 1
        turnover = _as_float(row.get("turnover"))
        if turnover is not None:
            coverage["turnover"] += 1
            if turnover < 0:
                bad_turnover += 1
        float_cap = _as_float(row.get("float_market_cap"))
        if float_cap is not None:
            coverage["float_market_cap"] += 1
        share = _as_float(row.get("outstanding_share"))
        if share is not None:
            coverage["outstanding_share"] += 1
        name = row.get("name")
        if isinstance(name, str) and name.strip():
            coverage["name"] += 1

    if bad_close:
        errors.append(f"close 非正/缺失: {bad_close} 行")
    if bad_market_cap:
        errors.append(f"market_cap 非正: {bad_market_cap} 行")
    if bad_turnover:
        errors.append(f"turnover 为负: {bad_turnover} 行")
    for name in _SNAPSHOT_COVERAGE_FIELDS:
        cov = _ratio(coverage[name], total)
        if cov < _MIN_COVERAGE:
            errors.append(f"{name} 覆盖率过低: {cov:.4f} < {_MIN_COVERAGE}")

    stats: dict[str, float] = {
        "row_count": float(total),
        "valid_ticker_ratio": valid_ratio,
        "duplicate_tickers": float(dup_tickers),
        "bad_close": float(bad_close),
    }
    for name in _SNAPSHOT_COVERAGE_FIELDS:
        stats[f"coverage_{name}"] = _ratio(coverage[name], total)
    return _result(errors, stats)


def validate_financial_rows(
    dataset: str, rows: list[dict] | None, *, min_rows: int | None = None
) -> ContractResult:
    """财务 6 数据集原始行契约：数据集已登记、行数、ticker 列合法率、重复率。"""
    errors: list[str] = []
    if dataset not in DATASET_TICKER_FIELD:
        return _result([f"未知数据集: {dataset}"], {"row_count": float(len(rows or []))})
    total = len(rows) if rows else 0
    if not rows:
        return _result([f"空响应: {dataset} 原始行为空"], {"row_count": 0.0})
    if min_rows is None:
        min_rows = DATASET_MIN_ROWS.get(dataset, 1)
    if total < min_rows:
        errors.append(f"行数不足: {total} < {min_rows}")

    field_name = DATASET_TICKER_FIELD[dataset]
    has_field = any(field_name in row for row in rows)
    if not has_field:
        errors.append(f"ticker 列缺失: {field_name}")

    valid_tickers: list[str] = []
    for row in rows:
        ticker = str(row.get(field_name) or "").strip()
        if _ANY_A_TICKER.match(ticker):
            valid_tickers.append(ticker)
    valid_ratio = _ratio(len(valid_tickers), total)
    if valid_ratio < _MIN_VALID_TICKER_RATIO:
        errors.append(f"ticker 合法比例过低: {valid_ratio:.4f} < {_MIN_VALID_TICKER_RATIO}")

    dup = len(valid_tickers) - len(set(valid_tickers))
    dup_ratio = _ratio(dup, total)
    if dup_ratio > _MAX_FINANCIAL_DUP_RATIO:
        errors.append(f"重复 ticker 比例过高: {dup_ratio:.4f} > {_MAX_FINANCIAL_DUP_RATIO}")

    stats: dict[str, float] = {
        "row_count": float(total),
        "valid_ticker_ratio": valid_ratio,
        "duplicate_ratio": dup_ratio,
    }
    return _result(errors, stats)


def _parse_bar_date(value: object) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def validate_price_bars(bars: list[dict] | None, *, min_rows: int = 1) -> ContractResult:
    """单票历史日线契约：非空、日期严格递增、close>0、复权价/量/高低值域。"""
    errors: list[str] = []
    total = len(bars) if bars else 0
    if not bars:
        return _result(["空响应: 历史日线为空"], {"row_count": 0.0})
    if total < min_rows:
        errors.append(f"行数不足: {total} < {min_rows}")

    bad_dates = 0
    non_increasing = 0
    bad_close = 0
    bad_adjusted = 0
    bad_volume = 0
    bad_high_low = 0
    prev: date | None = None
    for bar in bars:
        day = _parse_bar_date(bar.get("date"))
        if day is None:
            bad_dates += 1
        else:
            if prev is not None and day <= prev:
                non_increasing += 1
            prev = day
        close = _as_float(bar.get("close"))
        if close is None or close <= 0:
            bad_close += 1
        adj = bar.get("adjusted_close")
        if adj is not None:
            adj_f = _as_float(adj)
            if adj_f is None or adj_f <= 0:
                bad_adjusted += 1
        volume = bar.get("volume")
        if volume is not None:
            vol_f = _as_float(volume)
            if vol_f is None or vol_f < 0:
                bad_volume += 1
        high = _as_float(bar.get("high"))
        low = _as_float(bar.get("low"))
        if high is not None and low is not None and high < low:
            bad_high_low += 1

    if bad_dates:
        errors.append(f"日期不可解析: {bad_dates} 行")
    if non_increasing:
        errors.append(f"日期非严格递增/重复: {non_increasing} 行")
    if bad_close:
        errors.append(f"close 非正/缺失: {bad_close} 行")
    if bad_adjusted:
        errors.append(f"adjusted_close 非正: {bad_adjusted} 行")
    if bad_volume:
        errors.append(f"volume 为负/非法: {bad_volume} 行")
    if bad_high_low:
        errors.append(f"high < low: {bad_high_low} 行")

    stats: dict[str, float] = {
        "row_count": float(total),
        "bad_dates": float(bad_dates),
        "non_increasing_dates": float(non_increasing),
        "bad_close": float(bad_close),
        "bad_adjusted_close": float(bad_adjusted),
        "bad_volume": float(bad_volume),
        "bad_high_low": float(bad_high_low),
    }
    return _result(errors, stats)
