"""数据契约纯函数单测（market/contracts.py）— 每类失败路径 + 合法样本。"""

from __future__ import annotations

import pytest

from market import contracts
from market.contracts import (
    DATASET_MIN_ROWS,
    DATASET_TICKER_FIELD,
    ContractResult,
    validate_financial_rows,
    validate_market_snapshot,
    validate_price_bars,
)

pytestmark = pytest.mark.fast


def _snap_row(
    ticker: str = "600519",
    *,
    close: float | None = 1500.0,
    name: str | None = "贵州茅台",
    turnover: float | None = 1.5,
    market_cap: float | None = 1.9e12,
    float_market_cap: float | None = 1.9e12,
    outstanding_share: float | None = 1.25e9,
) -> dict:
    return {
        "ticker": ticker,
        "name": name,
        "close": close,
        "turnover": turnover,
        "market_cap": market_cap,
        "float_market_cap": float_market_cap,
        "outstanding_share": outstanding_share,
    }


def _fin_row(ticker: str, field: str = "股票代码") -> dict:
    return {field: ticker, "x": 1}


def test_contract_result_is_frozen_dataclass():
    r = ContractResult(ok=True, errors=[], stats={"row_count": 1.0})
    assert r.ok is True
    with pytest.raises(Exception):
        r.ok = False  # type: ignore[misc]


def test_constants_have_expected_thresholds():
    assert DATASET_MIN_ROWS["market_snapshot"] == 1000
    assert DATASET_MIN_ROWS["yjbb"] == 1000
    assert DATASET_MIN_ROWS["sy"] == 200
    assert DATASET_MIN_ROWS["fhps"] == 200
    assert DATASET_TICKER_FIELD["fhps"] == "代码"
    assert DATASET_TICKER_FIELD["main_finance"] == "SECURITY_CODE"
    assert DATASET_TICKER_FIELD["yjbb"] == "股票代码"


# ── validate_market_snapshot ─────────────────────────────────────────────────


def test_market_snapshot_empty_and_none_fail():
    assert validate_market_snapshot([]).ok is False
    assert validate_market_snapshot(None).ok is False


def test_market_snapshot_too_few_rows_fails():
    res = validate_market_snapshot([_snap_row()], min_rows=2)
    assert res.ok is False
    assert any("行数" in e for e in res.errors)


def test_market_snapshot_invalid_ticker_ratio_fails():
    rows = [_snap_row("600519"), _snap_row("600520"), _snap_row("BADCODE")]
    res = validate_market_snapshot(rows, min_rows=1)
    assert res.ok is False
    assert any("ticker" in e for e in res.errors)


def test_market_snapshot_duplicate_ticker_fails():
    rows = [_snap_row("600519"), _snap_row("600519")]
    res = validate_market_snapshot(rows, min_rows=1)
    assert res.ok is False
    assert any("重复" in e for e in res.errors)


def test_market_snapshot_non_positive_close_fails():
    rows = [_snap_row("600519"), _snap_row("000001", close=0.0)]
    res = validate_market_snapshot(rows, min_rows=1)
    assert res.ok is False
    assert any("close" in e for e in res.errors)


def test_market_snapshot_low_name_coverage_fails():
    rows = [
        _snap_row("600519", name="贵州茅台"),
        _snap_row("000001", name=None),
        _snap_row("300750", name=""),
    ]
    res = validate_market_snapshot(rows, min_rows=1)
    assert res.ok is False
    assert any("覆盖率" in e for e in res.errors)


def test_market_snapshot_bad_market_cap_and_turnover_fail():
    rows = [
        _snap_row("600519", market_cap=-1.0),
        _snap_row("000001", turnover=-0.5),
    ]
    res = validate_market_snapshot(rows, min_rows=1)
    assert res.ok is False
    msgs = " ".join(res.errors)
    assert "market_cap" in msgs
    assert "turnover" in msgs


def test_market_snapshot_valid_sample_passes():
    rows = [
        _snap_row("600519"),
        _snap_row("000001", name="平安银行", close=10.0),
        _snap_row("300750", name="宁德时代", close=200.0),
    ]
    res = validate_market_snapshot(rows, min_rows=3)
    assert res.ok is True
    assert res.errors == []
    assert res.stats["row_count"] == 3
    assert res.stats["valid_ticker_ratio"] == 1.0


# ── validate_financial_rows ──────────────────────────────────────────────────


def test_financial_unknown_dataset_fails():
    res = validate_financial_rows("unknown", [_fin_row("600519")], min_rows=1)
    assert res.ok is False
    assert any("未知" in e for e in res.errors)


def test_financial_empty_and_row_shortage_fail():
    assert validate_financial_rows("yjbb", [], min_rows=1).ok is False
    res = validate_financial_rows("yjbb", [_fin_row("600519")], min_rows=2)
    assert res.ok is False
    assert any("行数" in e for e in res.errors)


def test_financial_wrong_ticker_column_fails():
    # yjbb 的 ticker 列是「股票代码」，只给「代码」列应判失败而非通过
    rows = [_fin_row("600519", field="代码")]
    res = validate_financial_rows("yjbb", rows, min_rows=1)
    assert res.ok is False
    assert any("股票代码" in e for e in res.errors)


def test_financial_bad_ticker_ratio_fails():
    rows = [_fin_row("600519"), _fin_row("ABC")]
    res = validate_financial_rows("yjbb", rows, min_rows=1)
    assert res.ok is False
    assert any("ticker" in e for e in res.errors)


def test_financial_duplicate_ticker_ratio_over_limit_fails():
    rows = [_fin_row("600519"), _fin_row("600519"), _fin_row("000001")]
    res = validate_financial_rows("yjbb", rows, min_rows=1)
    assert res.ok is False
    assert any("重复" in e for e in res.errors)


def test_financial_valid_samples_pass_all_datasets():
    for dataset, field in DATASET_TICKER_FIELD.items():
        res = validate_financial_rows(dataset, [_fin_row("600519", field)], min_rows=1)
        assert res.ok is True, (dataset, res.errors)
        assert res.errors == []


def test_financial_min_rows_uses_runtime_dict(monkeypatch):
    """单测可 monkeypatch DATASET_MIN_ROWS 以适配小样本（生产阈值不写死进默认参数）。"""
    monkeypatch.setitem(contracts.DATASET_MIN_ROWS, "yjbb", 1)
    res = validate_financial_rows("yjbb", [_fin_row("600519")])
    assert res.ok is True


# ── validate_price_bars ──────────────────────────────────────────────────────


def _bar(day: str, close: float = 10.0, **kw) -> dict:
    return {
        "date": day,
        "open": 9.5,
        "high": 10.5,
        "low": 9.0,
        "close": close,
        "volume": 1000.0,
        "adjusted_close": 20.0,
        **kw,
    }


def test_price_bars_empty_and_shortage_fail():
    assert validate_price_bars([]).ok is False
    assert validate_price_bars(None).ok is False
    assert validate_price_bars([_bar("2026-01-02")], min_rows=2).ok is False


def test_price_bars_dates_must_be_strictly_increasing():
    res = validate_price_bars([_bar("2026-01-03"), _bar("2026-01-02")])
    assert res.ok is False
    assert any("日期" in e for e in res.errors)
    dup = validate_price_bars([_bar("2026-01-02"), _bar("2026-01-02")])
    assert dup.ok is False


def test_price_bars_bad_values_fail():
    assert validate_price_bars([_bar("2026-01-02", close=0.0)]).ok is False
    assert validate_price_bars([_bar("2026-01-02", adjusted_close=-1.0)]).ok is False
    assert validate_price_bars([_bar("2026-01-02", volume=-5.0)]).ok is False
    assert validate_price_bars([_bar("2026-01-02", high=8.0, low=9.0)]).ok is False


def test_price_bars_optional_fields_may_be_none():
    bar = {"date": "2026-01-02", "close": 10.0}
    assert validate_price_bars([bar]).ok is True


def test_price_bars_valid_sample_passes():
    bars = [_bar("2026-01-02"), _bar("2026-01-05", close=10.5)]
    res = validate_price_bars(bars)
    assert res.ok is True
    assert res.errors == []
    assert res.stats["row_count"] == 2
