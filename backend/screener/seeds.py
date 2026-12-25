"""Screener 预设库内置种子 — 指标定义 + 内置八套预设（唯一事实源）。

迁移 upgrade() 与测试 conftest（create_all 后）都从这里取数，
保证开发库（alembic）与测试库（create_all）种子一致。
"""

from __future__ import annotations

import sqlalchemy as sa

from screener.registry import metric_definitions

# ── 指标定义（key 对齐 metric_defs 表；单一来源见 screener/registry.py）──
BUILTIN_METRICS: list[dict] = metric_definitions()

# ── 内置预设（五套通用 + 金融行业专属）────────────────────────────────
_EX = "exclude"  # 缺数据 → 排除（保守默认）

BUILTIN_PRESETS: list[dict] = [
    {
        "name": "核心资产",
        "evidence": {
            "grade": "neutral",
            "note": "三窗口超额 -1.03% / +0.77% / -2.05%，方向不一致（中性）",
        },
        "description": "巴菲特式：高 ROE、高净利率、真金白银盈利、低杠杆、大市值",
        "style_tag": "core",
        "quant_rules": [
            {"metric": "roe_ttm", "op": ">", "value": 15, "missing_data_policy": _EX},
            {"metric": "roic_ttm", "op": ">", "value": 10, "missing_data_policy": _EX},
            {"metric": "net_margin", "op": ">", "value": 10, "missing_data_policy": _EX},
            {"metric": "cfo_to_ni", "op": ">", "value": 0.8, "missing_data_policy": _EX},
            {"metric": "debt_to_equity", "op": "<", "value": 50, "missing_data_policy": _EX},
            {"metric": "market_cap", "op": ">", "value": 3e10, "missing_data_policy": _EX},
        ],
        "qualitative": [],
        "suggested_pool": "all",
    },
    {
        "name": "高成长",
        "evidence": {
            "grade": "verified",
            "note": "三窗口超额 +2.44% / +7.25% / +4.77%，稳定跑赢基准",
        },
        "description": "费雪式：营收与净利润双高增长的中大市值成长股，配合定性赛道判断",
        "style_tag": "growth",
        "quant_rules": [
            {"metric": "revenue_growth", "op": ">", "value": 20, "missing_data_policy": _EX},
            {"metric": "net_income_growth", "op": ">", "value": 20, "missing_data_policy": _EX},
            {"metric": "roe_ttm", "op": ">", "value": 12, "missing_data_policy": _EX},
            {"metric": "net_margin", "op": ">", "value": 8, "missing_data_policy": _EX},
            {"metric": "cfo_to_ni", "op": ">", "value": 0.5, "missing_data_policy": _EX},
            {"metric": "peg", "op": "<", "value": 2, "missing_data_policy": _EX},
            {"metric": "market_cap", "op": ">", "value": 1e10, "missing_data_policy": _EX},
        ],
        "qualitative": ["所处行业渗透率持续提升", "增长由主营业务驱动", "细分行业排名前二"],
        "suggested_pool": "all",
    },
    {
        "name": "深度价值",
        "evidence": {
            "grade": "verified",
            "note": "三窗口超额 +6.34% / +5.22% / +3.08%，稳定跑赢基准",
        },
        "description": "格雷厄姆式：低负债、流动比率充裕、现金流为正、估值便宜的大市值股",
        "style_tag": "value",
        "quant_rules": [
            {"metric": "debt_to_equity", "op": "<", "value": 40, "missing_data_policy": _EX},
            {"metric": "current_ratio", "op": ">", "value": 2, "missing_data_policy": _EX},
            {"metric": "cfo_to_ni", "op": ">", "value": 0.7, "missing_data_policy": _EX},
            {"metric": "fcf_yield_ttm", "op": ">", "value": 0, "missing_data_policy": _EX},
            {"metric": "pe", "op": "<", "value": 25, "missing_data_policy": _EX},
            {"metric": "pb", "op": "<", "value": 3, "missing_data_policy": _EX},
            {"metric": "market_cap", "op": ">", "value": 5e9, "missing_data_policy": _EX},
        ],
        "qualitative": [
            {
                "type": "fact_check",
                "check": "cash_coverage",
                "metric": "cash_ratio",
                "threshold": 1.0,
                "label": "现金充裕（现金比率 ≥ 1.0）",
                # 金融股不适用工业口径现金比率，豁免
                "exempt_financial_type": ["bank", "insurance", "other"],
            },
            # 财务红旗（2026-12）：应收/存货增速背离、商誉占比。
            # 阈值语义：增速差（pct）；金融股应收/存货/商誉口径不适用，豁免。
            {
                "type": "fact_check",
                "check": "receivable_divergence",
                "threshold": 20.0,
                "exempt_financial_type": ["bank", "insurance", "other"],
            },
            {
                "type": "fact_check",
                "check": "inventory_divergence",
                "threshold": 20.0,
                "exempt_financial_type": ["bank", "insurance", "other"],
            },
            {
                "type": "fact_check",
                "check": "goodwill_ratio",
                "threshold": 30.0,
                "exempt_financial_type": ["bank", "insurance", "other"],
            },
        ],
        "suggested_pool": "all",
    },
    {
        "name": "质量价值 GARP",
        "evidence": {
            "grade": "failed",
            "note": "三窗口超额 -2.71% / -1.40% / -5.51%，回测失效",
        },
        # 价值观纪律（v9 证据重裁）：三窗口全负（failed）才默认禁用——前端灰态
        # 可见但不可选，trigger_run 服务端拦截（422）。恢复验证需手动改库或临时改此处。
        "is_active": False,
        "description": "芒格式：质量与估值兼顾，要求盈利持续性、护城河、股东回报与合理估值",
        "style_tag": "garp",
        "quant_rules": [
            {"metric": "roe_ttm", "op": ">", "value": 15, "missing_data_policy": _EX},
            {"metric": "roic_ttm", "op": ">", "value": 10, "missing_data_policy": _EX},
            {"metric": "net_margin", "op": ">", "value": 12, "missing_data_policy": _EX},
            {"metric": "debt_to_equity", "op": "<", "value": 55, "missing_data_policy": _EX},
            {"metric": "cfo_to_ni", "op": ">", "value": 0.8, "missing_data_policy": _EX},
            {"metric": "pe", "op": "<", "value": 40, "missing_data_policy": _EX},
            {"metric": "market_cap", "op": ">", "value": 2e10, "missing_data_policy": _EX},
        ],
        "qualitative": [
            "盈利具有持续性",
            "存在护城河",
            "无重大违规",
            "重视股东回报",
            {
                "type": "fact_check",
                "check": "receivable_divergence",
                "threshold": 20.0,
                "exempt_financial_type": ["bank", "insurance", "other"],
            },
            {
                "type": "fact_check",
                "check": "inventory_divergence",
                "threshold": 20.0,
                "exempt_financial_type": ["bank", "insurance", "other"],
            },
            {
                "type": "fact_check",
                "check": "goodwill_ratio",
                "threshold": 30.0,
                "exempt_financial_type": ["bank", "insurance", "other"],
            },
        ],
        "suggested_pool": "all",
    },
    {
        "name": "周期反转",
        "evidence": {
            "grade": "neutral",
            "note": "三窗口超额 +0.70% / +0.05% / -0.52%，方向不一致（中性）",
        },
        "description": "逆向：周期底部的大市值低负债龙头，市净率处于低位，赌困境反转",
        "style_tag": "cycle",
        "quant_rules": [
            {"metric": "market_cap", "op": ">", "value": 1.5e10, "missing_data_policy": _EX},
            {"metric": "debt_to_equity", "op": "<", "value": 65, "missing_data_policy": _EX},
            {"metric": "pb", "op": "<", "value": 2.5, "missing_data_policy": _EX},
        ],
        "qualitative": ["处于周期底部", "行业龙头且成本低", "无产能过剩包袱"],
        "suggested_pool": "all",
    },
    {
        "name": "金融价值",
        "evidence": {
            "grade": "verified",
            "note": "三窗口超额 +5.69% / +4.42% / +3.84%，稳定跑赢基准",
        },
        "description": (
            "银行/保险/券商专属：低 PB、低 PE、盈利稳定的金融龙头"
            "（不使用流动比率/毛利率等工业口径）"
        ),
        "style_tag": "financial",
        "quant_rules": [
            {"metric": "pb", "op": "<", "value": 1.5, "missing_data_policy": _EX},
            {"metric": "pe", "op": "<", "value": 10, "missing_data_policy": _EX},
            {"metric": "roe_ttm", "op": ">", "value": 8, "missing_data_policy": _EX},
            {"metric": "market_cap", "op": ">", "value": 1e10, "missing_data_policy": _EX},
        ],
        "qualitative": [
            {
                "type": "fact_check",
                "check": "cash_coverage",
                "metric": "first_adequacy_ratio",
                "threshold": 10.0,
                "label": "资本充足（一级资本充足率 ≥ 10%）",
                # 券商无该指标（口径不适用），豁免而非数据不足
                "exempt_financial_type": ["other"],
            },
        ],
        "suggested_pool": "all",
    },
    {
        "name": "银行价值",
        "evidence": {
            "grade": "verified",
            "note": "三窗口超额 +1.91% / +3.98% / +2.86%，稳定跑赢基准",
        },
        "description": "银行专属：低 PB/PE、不良率可控、资本充足的大型银行",
        "style_tag": "bank",
        "quant_rules": [
            {"metric": "pb", "op": "<", "value": 1.5, "missing_data_policy": _EX},
            {"metric": "pe", "op": "<", "value": 10, "missing_data_policy": _EX},
            {"metric": "roe_ttm", "op": ">", "value": 8, "missing_data_policy": _EX},
            {"metric": "npl_ratio", "op": "<", "value": 2, "missing_data_policy": _EX},
            {"metric": "first_adequacy_ratio", "op": ">", "value": 10, "missing_data_policy": _EX},
            {"metric": "market_cap", "op": ">", "value": 1e11, "missing_data_policy": _EX},
        ],
        "qualitative": ["资产质量稳健", "拨备充足"],
        "suggested_pool": "all",
    },
    {
        "name": "保险价值",
        "evidence": {
            "grade": "neutral",
            "note": "三窗口超额 -0.40% / +1.76% / -0.95%，方向不一致（中性）",
        },
        "description": "保险专属：低估值、盈利稳定、偿付能力充足的大型险企",
        "style_tag": "insurance",
        "quant_rules": [
            {"metric": "pb", "op": "<", "value": 2, "missing_data_policy": _EX},
            {"metric": "pe", "op": "<", "value": 15, "missing_data_policy": _EX},
            {"metric": "roe_ttm", "op": ">", "value": 8, "missing_data_policy": _EX},
            {"metric": "solvency_ar", "op": ">", "value": 150, "missing_data_policy": _EX},
            {"metric": "market_cap", "op": ">", "value": 5e10, "missing_data_policy": _EX},
        ],
        "qualitative": ["新业务价值增长", "投资收益率稳健"],
        "suggested_pool": "all",
    },
]

_MD = sa.MetaData()
_METRIC_TABLE = sa.Table(
    "metric_defs",
    _MD,
    sa.Column("id", sa.Uuid()),
    sa.Column("key", sa.String(64)),
    sa.Column("name_cn", sa.String(128)),
    sa.Column("category", sa.String(32)),
    sa.Column("data_source", sa.String(32)),
    sa.Column("description", sa.Text()),
    schema="screener",
)
_PRESET_TABLE = sa.Table(
    "criteria_presets",
    _MD,
    sa.Column("id", sa.Uuid()),
    sa.Column("name", sa.String(128)),
    sa.Column("description", sa.Text()),
    sa.Column("style_tag", sa.String(32)),
    sa.Column("quant_rules", sa.JSON),
    sa.Column("qualitative", sa.JSON),
    sa.Column("suggested_pool", sa.String(16)),
    sa.Column("is_builtin", sa.Boolean),
    sa.Column("is_active", sa.Boolean),
    schema="screener",
)


def insert_builtin_seeds(conn: sa.Connection) -> None:
    """幂等写入内置种子（sync connection）。

    - metric_defs：按 key upsert 更新定义（保留已有行 UUID，不删除外部自定义指标）
    - criteria_presets：内置行按定义整体刷新（删内置再插），用户自建预设不受影响
    """
    import uuid

    from sqlalchemy.dialects.postgresql import insert as pg_insert

    metric_rows = [{**m, "id": uuid.uuid4()} for m in BUILTIN_METRICS]
    metric_stmt = pg_insert(_METRIC_TABLE).values(metric_rows)
    metric_stmt = metric_stmt.on_conflict_do_update(
        index_elements=["key"],
        set_={
            "name_cn": metric_stmt.excluded.name_cn,
            "category": metric_stmt.excluded.category,
            "data_source": metric_stmt.excluded.data_source,
            "description": metric_stmt.excluded.description,
        },
    )
    conn.execute(metric_stmt)
    conn.execute(sa.delete(_PRESET_TABLE).where(_PRESET_TABLE.c.is_builtin.is_(True)))
    conn.execute(
        _PRESET_TABLE.insert().values(
            [
                {
                    **{k: v for k, v in p.items() if k != "evidence"},
                    "id": uuid.uuid4(),
                    "is_builtin": True,
                    # 按预设定义走（默认 True）——failed 预设经 v4-T5 定义为 False
                    "is_active": p.get("is_active", True),
                }
                for p in BUILTIN_PRESETS
            ]
        )
    )


# 预设名 → 回测证据（报告标注用；静态元数据，2026-12-25 v9 三窗口重裁结论）
PRESET_EVIDENCE: dict[str, dict] = {p["name"]: p["evidence"] for p in BUILTIN_PRESETS}
