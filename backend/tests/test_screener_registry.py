"""指标注册表一致性 — 单一事实源约束（种子的 key/顺序/元数据不可漂移）。"""

from __future__ import annotations

import pytest

from screener import registry, screening, seeds, valuation
from screener.routes.runs import _DQ_METRICS
from screener.service import metrics_without_any_data

pytestmark = pytest.mark.fast

# 2026-12-23 S1 后的 48 条内置指标种子快照（重构不得改动任何字段或顺序）
_EXPECTED_SEED_FIELDS = [
    ("price", "现价(元)", "snapshot", "snapshot", "最新收盘价"),
    ("turnover", "换手率(%)", "snapshot", "snapshot", "当日换手率"),
    ("market_cap", "总市值(元)", "size", "snapshot", "总市值"),
    ("roe", "净资产收益率(%)", "profitability", "yjbb", "净利润 / 平均净资产"),
    ("gross_margin", "销售毛利率(%)", "profitability", "yjbb", "毛利 / 营业收入"),
    ("net_margin", "销售净利率(%)", "profitability", "yjbb", "净利润 / 营业收入"),
    ("revenue", "营业收入(元)", "growth", "yjbb", "报告期营业收入"),
    ("net_income", "净利润(元)", "growth", "yjbb", "报告期归母净利润"),
    ("revenue_growth", "营业收入同比(%)", "growth", "yjbb", "营业总收入同比增长率"),
    ("net_income_growth", "净利润同比(%)", "growth", "yjbb", "归母净利润同比增长率"),
    ("eps", "每股收益(元)", "profitability", "yjbb", "基本每股收益"),
    (
        "debt_to_equity",
        "负债权益比(%)",
        "solvency",
        "balance_sheet",
        "总负债 / 股东权益 × 100（D/E）",
    ),
    ("current_ratio", "流动比率", "solvency", "main_finance", "流动资产 / 流动负债"),
    ("quick_ratio", "速动比率", "solvency", "main_finance", "(流动资产-存货) / 流动负债"),
    (
        "monetary_funds",
        "货币资金(元)",
        "red_flag",
        "balance_sheet",
        "资产负债表货币资金",
    ),
    (
        "accounts_receivable",
        "应收账款(元)",
        "red_flag",
        "balance_sheet",
        "资产负债表应收账款",
    ),
    ("inventory", "存货(元)", "red_flag", "balance_sheet", "资产负债表存货"),
    (
        "goodwill_ratio",
        "商誉/净资产(%)",
        "red_flag",
        "goodwill",
        "商誉占净资产比例（东财商誉专题；0 = 无商誉）",
    ),
    (
        "dividend_yield",
        "股息率(%)",
        "dividend",
        "dividends",
        "年度现金分红股息率（口径仅入库，未入预设规则）",
    ),
    (
        "payout_ratio",
        "分红率(%)",
        "dividend",
        "dividends",
        "每股分红 / 每股收益 × 100（口径仅入库，未入预设规则）",
    ),
    (
        "operating_cash_flow",
        "经营现金流净额(元)",
        "cashflow",
        "cash_flow",
        "经营活动产生的现金流量净额",
    ),
    ("asset_turnover", "总资产周转率", "profitability", "main_finance", "营业收入 / 平均总资产"),
    ("inventory_turnover", "存货周转率", "profitability", "main_finance", "营业成本 / 平均存货"),
    (
        "receivables_turnover",
        "应收账款周转率",
        "profitability",
        "main_finance",
        "营业收入 / 平均应收账款",
    ),
    (
        "pe",
        "市盈率(年化,倍)",
        "valuation",
        "derived",
        "总市值 / 年化净利润（净利润≤0 时为无数据）",
    ),
    ("pb", "市净率(倍)", "valuation", "derived", "不复权收盘价 / 每股净资产（归母口径）"),
    ("ps", "市销率(年化,倍)", "valuation", "derived", "总市值 / 年化营业收入"),
    (
        "cfo_to_ni",
        "现金流/净利润(倍)",
        "quality",
        "derived",
        "TTM 经营现金流 / TTM 净利润（>1 表示利润含金量高）",
    ),
    (
        "cfo_to_revenue",
        "现金流/营收(%)",
        "quality",
        "derived",
        "TTM 经营现金流 / TTM 营业收入 × 100",
    ),
    (
        "accrual_ratio",
        "应计比率(%)",
        "quality",
        "derived",
        "(TTM 净利润 - TTM 经营现金流) / 最新总资产 × 100（越低越好）",
    ),
    ("roic", "投入资本回报率(%)", "quality", "main_finance", "ROIC，衡量资本使用效率"),
    ("interest_coverage", "利息保障倍数", "solvency", "main_finance", "息税前利润 / 利息费用"),
    ("cash_ratio", "现金比率", "solvency", "main_finance", "货币资金 / 流动负债"),
    (
        "fcff",
        "自由现金流(元)",
        "cashflow",
        "main_finance",
        "F10 FCFF（企业自由现金流，历史口径）",
    ),
    (
        "cfo_to_operating_profit",
        "现金流/营业利润(倍)",
        "quality",
        "main_finance",
        "经营现金流 / 营业利润",
    ),
    ("tax_rate", "实际税率(%)", "quality", "main_finance", "所得税 / 税前利润"),
    ("interest_debt_ratio", "有息负债率(%)", "solvency", "main_finance", "有息负债 / 总资产"),
    ("peg", "PEG(倍)", "valuation", "derived", "PE / 净利润同比增速（增速≤0 时无数据）"),
    ("fcf_yield", "FCF收益率(%)", "valuation", "derived", "FCFF / 总市值 × 100"),
    ("net_interest_margin", "净息差(%)", "bank", "main_finance", "净利息收入 / 生息资产"),
    ("non_performing_loan", "不良贷款(元)", "bank", "main_finance", "不良贷款余额"),
    ("gross_loans", "贷款总额(元)", "bank", "main_finance", "发放贷款及垫款总额"),
    ("loan_provision_ratio", "贷款拨备率(%)", "bank", "main_finance", "贷款损失准备 / 贷款总额"),
    (
        "first_adequacy_ratio",
        "一级资本充足率(%)",
        "bank",
        "main_finance",
        "一级资本 / 风险加权资产",
    ),
    ("npl_ratio", "不良贷款率(%)", "bank", "derived", "不良贷款 / 贷款总额 × 100"),
    ("net_roi", "净投资收益率(%)", "insurance", "main_finance", "保险资金净投资收益率"),
    ("earned_premium", "已赚保费(元)", "insurance", "main_finance", "已赚保费"),
    ("solvency_ar", "偿付能力充足率(%)", "insurance", "main_finance", "综合偿付能力充足率"),
]


class TestSeedSingleSource:
    def test_metric_definitions_match_snapshot(self):
        fields = [
            (m["key"], m["name_cn"], m["category"], m["data_source"], m["description"])
            for m in registry.metric_definitions()
        ]
        assert fields == _EXPECTED_SEED_FIELDS
        assert len(registry.metric_definitions()) == 48

    def test_builtin_metrics_is_derived_from_registry(self):
        assert seeds.BUILTIN_METRICS == registry.metric_definitions()

    def test_metric_keys_unique(self):
        keys = [m["key"] for m in registry.metric_definitions()]
        assert len(keys) == len(set(keys))


class TestMetricDispatchMetadata:
    def test_snapshot_fields_from_registry(self):
        assert registry.snapshot_fields() == {
            "price",
            "turnover",
            "market_cap",
            "float_market_cap",
        }
        assert screening.SNAPSHOT_FIELDS == registry.snapshot_fields()

    def test_derived_metrics_have_inputs_and_compute_group(self):
        for key, definition in registry.METRICS.items():
            if definition.kind != "derived":
                continue
            assert definition.inputs, f"{key} 缺少 inputs"
            assert definition.inputs <= set(registry.METRICS), f"{key} 引用了未注册指标"
            assert definition.compute_group in {"valuation", "quality", "bank"}
        assert registry.derived_inputs("pe") == {"net_income"}
        assert registry.derived_inputs("pb") == {"bvps"}
        assert registry.derived_inputs("roe_ttm") == {"net_income", "bvps", "eps"}
        assert registry.derived_inputs("roic_ttm") == {"roic"}
        assert registry.derived_inputs("fcf_yield_ttm") == {"fcff"}
        assert registry.derived_inputs("pe_adj") == {"net_income_adj"}
        assert registry.derived_inputs("npl_ratio") == {"non_performing_loan", "gross_loans"}

    def test_compute_metric_dispatches_by_group(self):
        assert registry.compute_metric("pe", {"market_cap": None}, []) is None
        assert registry.compute_metric("cfo_to_ni", {}, []) is None
        assert registry.compute_metric("npl_ratio", {}, []) is None

    def test_valuation_groups_partition_derived_metrics(self):
        derived = {
            key for key, definition in registry.METRICS.items() if definition.kind == "derived"
        }
        valuation.required_data_metrics(derived)  # 不抛错即可
        assert valuation.VALUATION_METRICS == {
            "pe",
            "pe_adj",
            "pb",
            "ps",
            "peg",
            "fcf_yield",
            "fcf_yield_ttm",
        }
        assert valuation.QUALITY_METRICS == {
            "cfo_to_ni",
            "cfo_to_revenue",
            "accrual_ratio",
            "roe_ttm",
            "roic_ttm",
        }
        assert valuation.BANK_METRICS == {"npl_ratio"}

    def test_required_data_metrics_expands_derived_inputs_only(self):
        assert valuation.required_data_metrics({"pe"}) == {"net_income"}
        assert valuation.required_data_metrics({"roe"}) == {"roe"}
        assert valuation.required_data_metrics({"roe_ttm"}) == {"net_income", "bvps", "eps"}
        assert valuation.required_data_metrics({"roic_ttm"}) == {"roic"}
        assert valuation.required_data_metrics({"fcf_yield_ttm"}) == {"fcff"}
        assert valuation.required_data_metrics({"pb"}) == {"bvps"}
        assert valuation.required_data_metrics({"pe_adj"}) == {"net_income_adj"}
        assert valuation.required_data_metrics({"npl_ratio"}) == {
            "non_performing_loan",
            "gross_loans",
        }
        assert valuation.required_data_metrics({"pe", "roe"}) == {"net_income", "roe"}

    def test_preset_rule_metrics_are_registered(self):
        for preset in seeds.BUILTIN_PRESETS:
            for rule in preset["quant_rules"]:
                assert rule["metric"] in registry.METRICS, rule["metric"]

    def test_data_quality_metrics_from_registry(self):
        assert tuple(_DQ_METRICS) == registry.DATA_QUALITY_METRICS
        assert set(_DQ_METRICS) <= set(registry.METRICS)

    def test_snapshot_exclusion_uses_registry(self):
        assert metrics_without_any_data({"price", "float_market_cap"}, {}) == []


class TestConsumerDerivation:
    def test_ingest_groups_match_legacy_sets(self):
        from screener import service

        assert registry.ingest_metrics("yjbb") == {
            "roe",
            "gross_margin",
            "net_margin",
            "revenue",
            "net_income",
            "bvps",
        }
        assert service._YJBB_METRICS == registry.ingest_metrics("yjbb")
        assert service._MAIN_FINANCE_METRICS == registry.ingest_metrics("main_finance")
        assert service._BS_CF_METRICS == registry.ingest_metrics("bs_cf")
        assert len(service._MAIN_FINANCE_METRICS) == 23
        assert len(service._BS_CF_METRICS) == 4

    def test_judge_snapshot_fields_derive_from_registry(self):
        from screener import service

        assert set(registry.JUDGEMENT_SNAPSHOT_METRICS) <= registry.snapshot_fields()
        assert service._JUDGE_SNAPSHOT_FIELDS[:3] == registry.JUDGEMENT_SNAPSHOT_METRICS
        assert service._JUDGE_SNAPSHOT_FIELDS[3:] == (
            "score",
            "hits",
            "presets",
            "industry",
            "sector",
        )
