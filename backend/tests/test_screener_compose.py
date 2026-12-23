"""预设组合规则纯函数单测 — union 语义 + union 初筛。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from screener.compose import compose_rules, evaluate_quant_rules_by_preset

pytestmark = pytest.mark.fast


def _preset(name, quant_rules, qualitative=None, suggested_pool="all", style_tag="core"):
    return SimpleNamespace(
        name=name,
        quant_rules=quant_rules,
        qualitative=qualitative or [],
        suggested_pool=suggested_pool,
        style_tag=style_tag,
    )


def _rule(metric, op, value, policy="exclude"):
    return {"metric": metric, "op": op, "value": value, "missing_data_policy": policy}


# ── compose_rules ─────────────────────────────────────────────────────


def test_union_qualitative_dedupe_preserve_order():
    """union：定性条目去重拼接、保持首次出现顺序，并带来源预设前缀。"""
    p1 = _preset("P1", [_rule("roe", ">", 10)], qualitative=["护城河", "现金充裕"])
    p2 = _preset("P2", [_rule("roe", ">", 15)], qualitative=["现金充裕", "周期底部"])
    rules = compose_rules([p1, p2], pool="all")

    assert rules["combine"] == "union"
    assert rules["qualitative_criteria"] == ["[P1] 护城河", "[P1] 现金充裕", "[P2] 周期底部"]


def test_union_mixed_qualitative_dict_and_str():
    """union：dict（fact_check）拆出 fact_checks 且不加前缀；str 加前缀。"""
    p1 = _preset(
        "P1",
        [_rule("roe", ">", 10)],
        qualitative=[
            "护城河",
            {"type": "fact_check", "check": "审计意见", "prompt": "近三年审计意见均为标准无保留"},
        ],
    )
    p2 = _preset(
        "P2",
        [_rule("roe", ">", 15)],
        qualitative=[
            {"type": "fact_check", "check": "审计意见", "prompt": "近三年审计意见均为标准无保留"},
            "现金充裕",
        ],
    )
    rules = compose_rules([p1, p2], pool="all")

    assert rules["fact_checks"] == [
        {"type": "fact_check", "check": "审计意见", "prompt": "近三年审计意见均为标准无保留"},
    ]
    assert rules["qualitative_criteria"] == ["[P1] 护城河", "[P2] 现金充裕"]
    assert all(isinstance(q, str) for q in rules["qualitative_criteria"])


def test_pool_param_overrides_suggested_pool():
    """pool 参数覆盖各预设的 suggested_pool。"""
    p1 = _preset("P1", [_rule("roe", ">", 10)], suggested_pool="chinext")
    rules = compose_rules([p1], pool="star")
    assert rules["stock_pool"] == {"type": "star"}


# ── evaluate_quant_rules_by_preset ────────────────────────────────────


def test_union_eval_counts_hits_and_dedupes():
    """union 初筛：每预设独立跑，票数排名数据 = hits 计数 + 命中预设名单去重。"""
    p1 = _preset("P1", [_rule("market_cap", ">", 1e9)])
    p2 = _preset("P2", [_rule("market_cap", ">", 2e9)])
    candidates = [
        {"ticker": "AAA", "name": "甲", "market_cap": 3e9},
        {"ticker": "BBB", "name": "乙", "market_cap": 1.5e9},
        {"ticker": "CCC", "name": "丙", "market_cap": 0.5e9},
    ]
    result = evaluate_quant_rules_by_preset(candidates, [p1, p2], financials_by_ticker={})

    assert set(result) == {"AAA", "BBB"}  # CCC 全不命中 → 不出现
    assert result["AAA"]["hits"] == 2
    assert result["AAA"]["presets"] == ["P1", "P2"]
    assert result["AAA"]["score"] == 1.0
    assert result["BBB"]["hits"] == 1
    assert result["BBB"]["presets"] == ["P1"]


def test_union_eval_collects_excluded_missing_only_unmatched():
    """union 缺失名单：只收「没有任何预设命中、且因缺数据被排除」的票。"""
    p1 = _preset("P1", [_rule("roe", ">", 15)])
    p2 = _preset("P2", [_rule("market_cap", ">", 1e9)])
    candidates = [
        {"ticker": "AAA", "name": "甲", "market_cap": 3e9},
        {"ticker": "BBB", "name": "乙", "market_cap": 2e9},
        {"ticker": "CCC", "name": "丙", "market_cap": 0.5e9},
    ]
    excluded: list[dict] = []
    result = evaluate_quant_rules_by_preset(
        candidates, [p1, p2], financials_by_ticker={}, collect_excluded=excluded
    )

    assert set(result) == {"AAA", "BBB"}  # 命中了 P2
    assert excluded == [{"ticker": "CCC", "name": "丙", "missing": ["roe"], "presets": ["P1"]}]


def test_sector_scope_from_presets():
    industrial = _preset("核心", [_rule("market_cap", ">", 1e9)], style_tag="core")
    financial = _preset("金融", [_rule("pb", "<", 1.5)], style_tag="financial")
    assert compose_rules([industrial], "all")["sector_scope"] == "industrial"
    assert compose_rules([financial], "all")["sector_scope"] == "financial"
    assert compose_rules([industrial, financial], "all")["sector_scope"] == "all"


def test_sector_scope_bank_insurance():
    bank = _preset("银行", [_rule("pb", "<", 1.5)], style_tag="bank")
    insurance = _preset("保险", [_rule("pb", "<", 2)], style_tag="insurance")
    assert compose_rules([bank], "all")["sector_scope"] == "bank"
    assert compose_rules([insurance], "all")["sector_scope"] == "insurance"
    assert compose_rules([bank, insurance], "all")["sector_scope"] == "financial"


def test_union_eval_bank_scope():
    bank = _preset("银行", [_rule("market_cap", ">", 1e9)], style_tag="bank")
    candidates = [
        {"ticker": "BANK", "industry": "银行", "sector": "financial", "market_cap": 1e10},
        {"ticker": "INS", "industry": "非银金融", "sector": "financial", "market_cap": 1e10},
        {"ticker": "IND", "industry": "电子", "sector": "industrial", "market_cap": 1e10},
    ]
    result = evaluate_quant_rules_by_preset(candidates, [bank], {})
    assert set(result) == {"BANK"}


def test_union_eval_sector_isolation():
    """金融预设只看金融股；工业预设排除金融股（unknown 保留）。"""
    industrial = _preset("工业", [_rule("market_cap", ">", 1e9)], style_tag="core")
    financial = _preset("金融", [_rule("market_cap", ">", 1e9)], style_tag="financial")
    candidates = [
        {"ticker": "BANK", "name": "银行", "sector": "financial", "market_cap": 1e10},
        {"ticker": "IND", "name": "工业", "sector": "industrial", "market_cap": 1e10},
        {"ticker": "UNK", "name": "未知", "sector": "unknown", "market_cap": 1e10},
    ]
    fin = evaluate_quant_rules_by_preset(candidates, [financial], {})
    ind = evaluate_quant_rules_by_preset(candidates, [industrial], {})
    assert set(fin) == {"BANK"}
    assert set(ind) == {"IND", "UNK"}


def test_union_eval_financial_metric_rules():
    """union 初筛：财务指标规则走 financials_by_ticker。"""
    from market.domain import FinancialMetricEntry

    p1 = _preset("P1", [_rule("roe", ">", 15)])
    candidates = [
        {"ticker": "AAA", "name": "甲", "market_cap": 3e9},
        {"ticker": "BBB", "name": "乙"},
    ]
    financials = {
        "AAA": [
            FinancialMetricEntry(
                metric_name="roe",
                metric_value=18.0,
                fiscal_year=2026,
                fiscal_period="Q2",
            )
        ],
        "BBB": [
            FinancialMetricEntry(
                metric_name="roe",
                metric_value=10.0,
                fiscal_year=2026,
                fiscal_period="Q2",
            )
        ],
    }
    result = evaluate_quant_rules_by_preset(candidates, [p1], financials_by_ticker=financials)
    assert set(result) == {"AAA"}
    assert result["AAA"]["hits"] == 1


def test_union_eval_reuses_metric_budget_across_presets(monkeypatch):
    """多预设 union：同一票同一指标只算一次（跨预设共享预算缓存），结果不变。"""
    from market.domain import FinancialMetricEntry
    from screener import screening

    calls: list[tuple[str, str]] = []
    orig = screening.compute_metric

    def spy(metric, candidate, financials):
        calls.append((candidate["ticker"], metric))
        return orig(metric, candidate, financials)

    monkeypatch.setattr(screening, "compute_metric", spy)
    p1 = _preset("P1", [_rule("pe", ">", 2), _rule("pe", "<", 20)])
    p2 = _preset("P2", [_rule("pe", "<", 60)])
    candidates = [
        {"ticker": "AAA", "name": "甲", "market_cap": 1e10},
        {"ticker": "BBB", "name": "乙", "market_cap": 1e10},
    ]
    financials = {
        "AAA": [
            FinancialMetricEntry(
                metric_name="net_income",
                metric_value=5e8,
                fiscal_year=2026,
                fiscal_period="Q2",
            )
        ],
        "BBB": [
            FinancialMetricEntry(
                metric_name="net_income",
                metric_value=1e8,
                fiscal_year=2026,
                fiscal_period="Q2",
            )
        ],
    }
    result = evaluate_quant_rules_by_preset(candidates, [p1, p2], financials_by_ticker=financials)

    assert calls == [("AAA", "pe"), ("BBB", "pe")]
    assert result["AAA"]["hits"] == 2
    assert result["AAA"]["presets"] == ["P1", "P2"]
    assert result["AAA"]["score"] == 1.0
    assert result["BBB"]["hits"] == 1  # PE 50 只过 <60 的 P2
    assert result["BBB"]["presets"] == ["P2"]


def test_union_with_qualitative_end_to_end():
    """union + 定性标准全链路：compose_rules 产出定性条目与量化规则，评估可走通。"""
    p1 = _preset("P1", [_rule("roe", ">", 15)], qualitative=["护城河"])
    p2 = _preset("P2", [_rule("market_cap", ">", 1e9)], qualitative=["现金充裕"])
    rules = compose_rules([p1, p2], pool="all")
    assert rules["qualitative_criteria"] == ["[P1] 护城河", "[P2] 现金充裕"]

    from market.domain import FinancialMetricEntry

    candidates = [
        {"ticker": "AAA", "name": "甲", "market_cap": 3e9},
        {"ticker": "BBB", "name": "乙", "market_cap": 3e9},
    ]
    financials = {
        "AAA": [
            FinancialMetricEntry(
                metric_name="roe", metric_value=20.0, fiscal_year=2026, fiscal_period="Q2"
            )
        ],
        "BBB": [
            FinancialMetricEntry(
                metric_name="roe", metric_value=5.0, fiscal_year=2026, fiscal_period="Q2"
            )
        ],
    }
    result = evaluate_quant_rules_by_preset(candidates, [p1, p2], financials_by_ticker=financials)
    assert set(result) == {"AAA", "BBB"}  # union：命中任一预设即入选
    assert result["AAA"]["presets"] == ["P1", "P2"]
    assert result["BBB"]["presets"] == ["P2"]
