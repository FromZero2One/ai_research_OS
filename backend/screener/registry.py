"""Screener 指标注册表 — 指标元数据、依赖与分类的单一事实源。

所有消费方都从这里派生，不再各自维护清单：
- ``seeds.BUILTIN_METRICS``（写入 ``metric_defs`` 的 48 条种子定义）
- ``screening.SNAPSHOT_FIELDS``（可直接从行情快照求值的字段）
- ``valuation`` 的估值/质量/银行派生指标集合与输入映射
- ``routes/runs.py`` 的数据质量覆盖指标
- ``service.py`` 按数据源按需补采的指标分组
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

Kind = Literal["snapshot", "raw", "derived"]
ComputeGroup = Literal["valuation", "quality", "bank"]
IngestSource = Literal["yjbb", "main_finance", "bs_cf"]


@dataclass(frozen=True)
class MetricDef:
    """单个指标的元数据与求值声明。

    - ``kind="snapshot"``：来自全市场行情快照，无需财务数据
    - ``kind="raw"``：直接取最新报告期财务指标
    - ``kind="derived"``：由 ``inputs`` 经 ``compute_group`` 对应计算函数派生
    - ``in_seed``：是否写入 ``metric_defs`` 种子表（``BUILTIN_METRICS``）
    - ``ingest_source``：缺数时由哪个采集器按需补齐（``screener.ingest``）
    """

    key: str
    name_cn: str
    category: str
    data_source: str
    description: str
    unit: str = ""
    kind: Kind = "raw"
    inputs: frozenset[str] = frozenset()
    compute_group: ComputeGroup | None = None
    in_seed: bool = True
    ingest_source: IngestSource | None = None


# 指标 key → 标准单位（唯一事实源；ingest 写 metric_unit 由此派生）
_METRIC_UNITS: dict[str, str] = {
    "price": "元",
    "turnover": "%",
    "market_cap": "元",
    "roe": "%",
    "gross_margin": "%",
    "net_margin": "%",
    "revenue": "元",
    "net_income": "元",
    "revenue_growth": "%",
    "net_income_growth": "%",
    "eps": "元",
    "debt_to_equity": "%",
    "current_ratio": "倍",
    "quick_ratio": "倍",
    "monetary_funds": "元",
    "accounts_receivable": "元",
    "inventory": "元",
    "goodwill_ratio": "%",
    "dividend_yield": "%",
    "payout_ratio": "%",
    "operating_cash_flow": "元",
    "asset_turnover": "次",
    "inventory_turnover": "次",
    "receivables_turnover": "次",
    "pe": "倍",
    "pe_adj": "倍",
    "pb": "倍",
    "ps": "倍",
    "cfo_to_ni": "倍",
    "cfo_to_revenue": "%",
    "accrual_ratio": "%",
    "roic": "%",
    "interest_coverage": "倍",
    "cash_ratio": "倍",
    "fcff": "元",
    "cfo_to_operating_profit": "倍",
    "tax_rate": "%",
    "interest_debt_ratio": "%",
    "peg": "倍",
    "fcf_yield": "%",
    "fcf_yield_ttm": "%",
    "roe_ttm": "%",
    "roic_ttm": "%",
    "net_interest_margin": "%",
    "non_performing_loan": "元",
    "gross_loans": "元",
    "loan_provision_ratio": "%",
    "first_adequacy_ratio": "%",
    "npl_ratio": "%",
    "net_roi": "%",
    "earned_premium": "元",
    "solvency_ar": "%",
    "float_market_cap": "元",
    "total_assets": "元",
    "total_liabilities": "元",
    "bvps": "元",
    "net_income_adj": "元",
}


def _raw(
    key: str,
    name_cn: str,
    category: str,
    data_source: str,
    description: str,
    *,
    kind: Kind = "raw",
    in_seed: bool = True,
    ingest: IngestSource | None = None,
) -> MetricDef:
    return MetricDef(
        key=key,
        name_cn=name_cn,
        category=category,
        data_source=data_source,
        description=description,
        unit=_METRIC_UNITS[key],
        kind=kind,
        in_seed=in_seed,
        ingest_source=ingest,
    )


def _derived(
    key: str,
    name_cn: str,
    category: str,
    description: str,
    group: ComputeGroup,
    inputs: set[str],
    *,
    in_seed: bool = True,
) -> MetricDef:
    return MetricDef(
        key=key,
        name_cn=name_cn,
        category=category,
        data_source="derived",
        description=description,
        unit=_METRIC_UNITS[key],
        kind="derived",
        inputs=frozenset(inputs),
        compute_group=group,
        in_seed=in_seed,
    )


# 顺序即 BUILTIN_METRICS 种子顺序（48 条）；非种子输入指标排在末尾（in_seed=False）
_METRIC_LIST: tuple[MetricDef, ...] = (
    # 行情快照
    _raw("price", "现价(元)", "snapshot", "snapshot", "最新收盘价", kind="snapshot"),
    _raw("turnover", "换手率(%)", "snapshot", "snapshot", "当日换手率", kind="snapshot"),
    _raw("market_cap", "总市值(元)", "size", "snapshot", "总市值", kind="snapshot"),
    # 业绩报表（yjbb）
    _raw("roe", "净资产收益率(%)", "profitability", "yjbb", "净利润 / 平均净资产", ingest="yjbb"),
    _raw(
        "gross_margin", "销售毛利率(%)", "profitability", "yjbb", "毛利 / 营业收入", ingest="yjbb"
    ),
    _raw(
        "net_margin", "销售净利率(%)", "profitability", "yjbb", "净利润 / 营业收入", ingest="yjbb"
    ),
    _raw("revenue", "营业收入(元)", "growth", "yjbb", "报告期营业收入", ingest="yjbb"),
    _raw("net_income", "净利润(元)", "growth", "yjbb", "报告期归母净利润", ingest="yjbb"),
    _raw(
        "revenue_growth",
        "营业收入同比(%)",
        "growth",
        "yjbb",
        "营业总收入同比增长率",
        ingest="main_finance",
    ),
    _raw(
        "net_income_growth",
        "净利润同比(%)",
        "growth",
        "yjbb",
        "归母净利润同比增长率",
        ingest="main_finance",
    ),
    _raw(
        "eps",
        "每股收益(元)",
        "profitability",
        "yjbb",
        "基本每股收益",
        ingest="main_finance",
    ),
    # 资产负债表 / F10 主要指标
    _raw(
        "debt_to_equity",
        "负债权益比(%)",
        "solvency",
        "balance_sheet",
        "总负债 / 股东权益 × 100（D/E）",
        ingest="bs_cf",
    ),
    _raw(
        "current_ratio",
        "流动比率",
        "solvency",
        "main_finance",
        "流动资产 / 流动负债",
        ingest="main_finance",
    ),
    _raw(
        "quick_ratio",
        "速动比率",
        "solvency",
        "main_finance",
        "(流动资产-存货) / 流动负债",
        ingest="main_finance",
    ),
    # 红旗明细（2026-12，zcfz 扩展 + 商誉专题）
    _raw("monetary_funds", "货币资金(元)", "red_flag", "balance_sheet", "资产负债表货币资金"),
    _raw("accounts_receivable", "应收账款(元)", "red_flag", "balance_sheet", "资产负债表应收账款"),
    _raw("inventory", "存货(元)", "red_flag", "balance_sheet", "资产负债表存货"),
    _raw(
        "goodwill_ratio",
        "商誉/净资产(%)",
        "red_flag",
        "goodwill",
        "商誉占净资产比例（东财商誉专题；0 = 无商誉）",
    ),
    # 股东回报（2026-12，fhps 年度分红送转）
    _raw(
        "dividend_yield",
        "股息率(%)",
        "dividend",
        "dividends",
        "年度现金分红股息率（口径仅入库，未入预设规则）",
    ),
    _raw(
        "payout_ratio",
        "分红率(%)",
        "dividend",
        "dividends",
        "每股分红 / 每股收益 × 100（口径仅入库，未入预设规则）",
    ),
    # 现金流量表
    _raw(
        "operating_cash_flow",
        "经营现金流净额(元)",
        "cashflow",
        "cash_flow",
        "经营活动产生的现金流量净额",
        ingest="bs_cf",
    ),
    # 营运效率（F10 主要指标）
    _raw(
        "asset_turnover",
        "总资产周转率",
        "profitability",
        "main_finance",
        "营业收入 / 平均总资产",
        ingest="main_finance",
    ),
    _raw(
        "inventory_turnover",
        "存货周转率",
        "profitability",
        "main_finance",
        "营业成本 / 平均存货",
        ingest="main_finance",
    ),
    _raw(
        "receivables_turnover",
        "应收账款周转率",
        "profitability",
        "main_finance",
        "营业收入 / 平均应收账款",
        ingest="main_finance",
    ),
    # 估值（派生：总市值 + 最新报告期财务；PE/PS 为年化近似）
    _derived(
        "pe",
        "市盈率(年化,倍)",
        "valuation",
        "总市值 / 年化净利润（净利润≤0 时为无数据）",
        "valuation",
        {"net_income"},
    ),
    _derived(
        "pe_adj",
        "市盈率(扣非TTM,倍)",
        "valuation",
        "总市值 / TTM 扣非归母净利润（扣非≤0 时无数据；数据源未接入，挂观察）",
        "valuation",
        {"net_income_adj"},
        in_seed=False,
    ),
    _derived(
        "pb",
        "市净率(倍)",
        "valuation",
        "不复权收盘价 / 每股净资产（归母口径）",
        "valuation",
        {"bvps"},
    ),
    _derived(
        "ps", "市销率(年化,倍)", "valuation", "总市值 / 年化营业收入", "valuation", {"revenue"}
    ),
    # 盈利质量（TTM 派生）
    _derived(
        "cfo_to_ni",
        "现金流/净利润(倍)",
        "quality",
        "TTM 经营现金流 / TTM 净利润（>1 表示利润含金量高）",
        "quality",
        {"operating_cash_flow", "net_income"},
    ),
    _derived(
        "cfo_to_revenue",
        "现金流/营收(%)",
        "quality",
        "TTM 经营现金流 / TTM 营业收入 × 100",
        "quality",
        {"operating_cash_flow", "revenue"},
    ),
    _derived(
        "accrual_ratio",
        "应计比率(%)",
        "quality",
        "(TTM 净利润 - TTM 经营现金流) / 最新总资产 × 100（越低越好）",
        "quality",
        {"operating_cash_flow", "net_income", "total_assets"},
    ),
    _derived(
        "roe_ttm",
        "ROE(TTM)(%)",
        "quality",
        "TTM 归母净利 / 平均归母净资产 × 100（归母净资产 = 每股净资产 × 总股本）",
        "quality",
        {"net_income", "bvps", "eps"},
        in_seed=False,
    ),
    _derived(
        "roic_ttm",
        "ROIC(TTM)(%)",
        "quality",
        "F10 ROIC 为报告期累计比率，按 上年年报+本期累计−上年同期 拼合（缺历史期回退年化）",
        "quality",
        {"roic"},
        in_seed=False,
    ),
    # 因子深度（F10 主要指标直接提供）
    _raw(
        "roic",
        "投入资本回报率(%)",
        "quality",
        "main_finance",
        "ROIC，衡量资本使用效率",
        ingest="main_finance",
    ),
    _raw(
        "interest_coverage",
        "利息保障倍数",
        "solvency",
        "main_finance",
        "息税前利润 / 利息费用",
        ingest="main_finance",
    ),
    _raw(
        "cash_ratio",
        "现金比率",
        "solvency",
        "main_finance",
        "货币资金 / 流动负债",
        ingest="main_finance",
    ),
    _raw(
        "fcff",
        "自由现金流(元)",
        "cashflow",
        "main_finance",
        "F10 FCFF（企业自由现金流，历史口径）",
        ingest="main_finance",
    ),
    _raw(
        "cfo_to_operating_profit",
        "现金流/营业利润(倍)",
        "quality",
        "main_finance",
        "经营现金流 / 营业利润",
        ingest="main_finance",
    ),
    _raw(
        "tax_rate",
        "实际税率(%)",
        "quality",
        "main_finance",
        "所得税 / 税前利润",
        ingest="main_finance",
    ),
    _raw(
        "interest_debt_ratio",
        "有息负债率(%)",
        "solvency",
        "main_finance",
        "有息负债 / 总资产",
        ingest="main_finance",
    ),
    _derived(
        "peg",
        "PEG(倍)",
        "valuation",
        "PE / 净利润同比增速（增速≤0 时无数据）",
        "valuation",
        {"net_income", "net_income_growth"},
    ),
    _derived(
        "fcf_yield",
        "FCF收益率(%)",
        "valuation",
        "FCFF / 总市值 × 100",
        "valuation",
        {"fcff"},
    ),
    _derived(
        "fcf_yield_ttm",
        "FCF收益率(TTM)(%)",
        "valuation",
        "TTM FCFF / 总市值 × 100",
        "valuation",
        {"fcff"},
        in_seed=False,
    ),
    # 银行专属（F10）
    _raw(
        "net_interest_margin",
        "净息差(%)",
        "bank",
        "main_finance",
        "净利息收入 / 生息资产",
        ingest="main_finance",
    ),
    _raw(
        "non_performing_loan",
        "不良贷款(元)",
        "bank",
        "main_finance",
        "不良贷款余额",
        ingest="main_finance",
    ),
    _raw(
        "gross_loans",
        "贷款总额(元)",
        "bank",
        "main_finance",
        "发放贷款及垫款总额",
        ingest="main_finance",
    ),
    _raw(
        "loan_provision_ratio",
        "贷款拨备率(%)",
        "bank",
        "main_finance",
        "贷款损失准备 / 贷款总额",
        ingest="main_finance",
    ),
    _raw(
        "first_adequacy_ratio",
        "一级资本充足率(%)",
        "bank",
        "main_finance",
        "一级资本 / 风险加权资产",
        ingest="main_finance",
    ),
    _derived(
        "npl_ratio",
        "不良贷款率(%)",
        "bank",
        "不良贷款 / 贷款总额 × 100",
        "bank",
        {"non_performing_loan", "gross_loans"},
    ),
    # 保险专属（F10）
    _raw(
        "net_roi",
        "净投资收益率(%)",
        "insurance",
        "main_finance",
        "保险资金净投资收益率",
        ingest="main_finance",
    ),
    _raw(
        "earned_premium",
        "已赚保费(元)",
        "insurance",
        "main_finance",
        "已赚保费",
        ingest="main_finance",
    ),
    _raw(
        "solvency_ar",
        "偿付能力充足率(%)",
        "insurance",
        "main_finance",
        "综合偿付能力充足率",
        ingest="main_finance",
    ),
    # ── 非种子输入字段（不进 metric_defs 表，仅注册元数据供依赖校验）──
    _raw(
        "float_market_cap",
        "流通市值(元)",
        "size",
        "snapshot",
        "流通市值",
        kind="snapshot",
        in_seed=False,
    ),
    _raw(
        "total_assets",
        "总资产(元)",
        "solvency",
        "balance_sheet",
        "资产负债表总资产",
        in_seed=False,
        ingest="bs_cf",
    ),
    _raw(
        "total_liabilities",
        "总负债(元)",
        "solvency",
        "balance_sheet",
        "资产负债表总负债",
        in_seed=False,
        ingest="bs_cf",
    ),
    _raw(
        "bvps",
        "每股净资产(元)",
        "valuation",
        "yjbb",
        "归母净资产 / 总股本（yjbb 每股净资产，归母口径）",
        in_seed=False,
        ingest="yjbb",
    ),
    _raw(
        "net_income_adj",
        "扣非归母净利润(元)",
        "profitability",
        "financial_statement",
        "扣除非经常性损益后的归母净利润（逐票拉取，未接入回测与规则）",
        in_seed=False,
    ),
)

METRICS: MappingProxyType[str, MetricDef] = MappingProxyType(
    {definition.key: definition for definition in _METRIC_LIST}
)

# 选股前置数据质量卡片展示的关键指标（/screener/data-quality）
DATA_QUALITY_METRICS: tuple[str, ...] = (
    "roe",
    "revenue",
    "net_income",
    "operating_cash_flow",
    "total_assets",
    "roic",
    "fcff",
)

# 判定快照持久化保留的行情字段（流通市值仅参与筛选，不进展示快照）
JUDGEMENT_SNAPSHOT_METRICS: tuple[str, ...] = ("price", "turnover", "market_cap")

_DERIVED = frozenset(key for key, definition in METRICS.items() if definition.kind == "derived")


def snapshot_fields() -> frozenset[str]:
    """可直接从行情快照求值的字段集合。"""
    return frozenset(key for key, definition in METRICS.items() if definition.kind == "snapshot")


def metric_definitions() -> list[dict]:
    """写入 ``metric_defs`` 的种子定义（字段与历史 48 条逐条一致）。"""
    return [
        {
            "key": definition.key,
            "name_cn": definition.name_cn,
            "category": definition.category,
            "data_source": definition.data_source,
            "description": definition.description,
        }
        for definition in _METRIC_LIST
        if definition.in_seed
    ]


def metric_units() -> dict[str, str]:
    """指标 key → 标准单位（ingest 写 metric_unit 由 registry 单一来源派生）。"""
    return {key: definition.unit for key, definition in METRICS.items()}


def ingest_metrics(source: IngestSource) -> frozenset[str]:
    """缺数时由指定采集器按需补齐的指标集合。"""
    return frozenset(
        key for key, definition in METRICS.items() if definition.ingest_source == source
    )


def derived_inputs(metric_key: str) -> frozenset[str]:
    """派生指标依赖的底层财务指标；非派生指标返回空集。"""
    definition = METRICS.get(metric_key)
    return (
        definition.inputs
        if definition is not None and definition.kind == "derived"
        else frozenset()
    )


def compute_metric(metric_key: str, candidate: dict, financials: list) -> float | None:
    """按 compute_group 计算单个派生指标的当前值（非派生或未知 key 返回 None）。"""
    definition = METRICS.get(metric_key)
    if definition is None or definition.kind != "derived":
        return None
    from screener import valuation

    if definition.compute_group == "valuation":
        return valuation.derive_valuation(candidate, financials).get(metric_key)
    if definition.compute_group == "quality":
        return valuation.derive_quality(financials).get(metric_key)
    if definition.compute_group == "bank":
        return valuation.derive_bank_metrics(financials).get(metric_key)
    return None


def derived_metrics(group: ComputeGroup | None = None) -> frozenset[str]:
    """派生指标集合；传入 group 时只返回该计算组的成员。"""
    if group is None:
        return _DERIVED
    return frozenset(
        key for key, definition in METRICS.items() if definition.compute_group == group
    )
