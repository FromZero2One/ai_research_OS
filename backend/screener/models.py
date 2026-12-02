"""Screener ORM models — 选股运行、深判结果、标准翻译缓存。"""

from __future__ import annotations

import uuid

from sqlalchemy import Float, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from core.base import Base, TimestampMixin, UUIDMixin


class ScreenerRun(Base, UUIDMixin, TimestampMixin):
    """一次选股运行的完整记录（状态机 pending → screening → judging → completed/failed）。"""

    __tablename__ = "screener_runs"
    __table_args__ = (
        # 并发触发防线：同一时刻至多一个进行中的 run（路由 409 判断 + 数据库兜底）
        Index(
            "uq_screener_runs_active",
            "status",
            unique=True,
            postgresql_where=text(
                "status IN ('pending', 'screening', 'judging')"
            ),
        ),
        {"schema": "screener"},
    )

    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    criteria_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    criteria_text: Mapped[str] = mapped_column(Text, nullable=False)
    rules: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    candidate_count: Mapped[int | None] = mapped_column(nullable=True)
    result_count: Mapped[int | None] = mapped_column(nullable=True)
    report_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    finished_at: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # v1.5 预设模式列（NULL = v1 自由文本运行，向后兼容）
    mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    preset_ids: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    combine_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    pool_override: Mapped[str | None] = mapped_column(String(16), nullable=True)


class MetricDef(Base, UUIDMixin, TimestampMixin):
    """指标定义库 — 预设量化规则的 metric 键唯一事实源（种子由迁移写入）。"""

    __tablename__ = "metric_defs"
    __table_args__ = {"schema": "screener"}

    key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name_cn: Mapped[str] = mapped_column(String(128), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False)
    data_source: Mapped[str] = mapped_column(String(32), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class CriteriaPreset(Base, UUIDMixin, TimestampMixin):
    """标准预设模板 — 内置五套不可删改，用户自建可编辑删除。"""

    __tablename__ = "criteria_presets"
    __table_args__ = {"schema": "screener"}

    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    style_tag: Mapped[str | None] = mapped_column(String(32), nullable=True)
    quant_rules: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    qualitative: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    suggested_pool: Mapped[str] = mapped_column(String(16), nullable=False, default="all")
    is_builtin: Mapped[bool] = mapped_column(nullable=False, default=False)
    is_active: Mapped[bool] = mapped_column(nullable=False, default=True)


class ScreenerJudgement(Base, UUIDMixin, TimestampMixin):
    """单只候选的 LLM 深判结果（recommend 可空 — 深判失败时无结论）。"""

    __tablename__ = "screener_judgements"
    __table_args__ = {"schema": "screener"}

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("screener.screener_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    ticker: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    recommend: Mapped[bool | None] = mapped_column(nullable=True)
    # recommend | reject | insufficient | failed — 区分“不符合”和“数据不足”
    verdict: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    reasons: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    criteria_hits: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    snapshot: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    # ok | failed — 单只深判失败不拖垮整次运行
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ok")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


# ScreenerBacktestRun ORM 类已随五次简化删除（回测脚本直调纯函数，不再落库）；
# screener.backtest_runs 表保留（删类留表模式）。


class RunOutcome(Base, UUIDMixin, TimestampMixin):
    """推荐结果前瞻跟踪 — 推荐/候选股在 run 完成后 1/3/6 个月的收益。

    收益口径（与回测一致，先定死避免两套标准）：
    - 前复权收盘价计算，隐含分红
    - 停牌：按最后成交价冻结（ret 用区间首末可得收盘，suspended 标注）
    - 退市：记录至退市日的实际收益，不剔除、不记 0（delisted 标注）
    - 基准：同期沪深300（fetch_index_daily），excess = ret - benchmark_ret
    """

    __tablename__ = "run_outcomes"
    __table_args__ = (
        # 一轮 run 一只票一个 horizon 只算一次；重算走 delete+insert
        Index("uq_run_outcomes_run_ticker_horizon", "run_id", "ticker", "horizon", unique=True),
        {"schema": "screener"},
    )

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("screener.screener_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    ticker: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    # 1m / 3m / 6m
    horizon: Mapped[str] = mapped_column(String(8), nullable=False, index=True)
    # 实际覆盖的天数（退市/数据不足时可短于名义 horizon；0 = 区间内无价格）
    days_covered: Mapped[int] = mapped_column(nullable=False, default=0)
    ret: Mapped[float | None] = mapped_column(Float, nullable=True)
    benchmark_ret: Mapped[float | None] = mapped_column(Float, nullable=True)
    excess: Mapped[float | None] = mapped_column(Float, nullable=True)
    # normal | suspended | delisted
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="normal")
    computed_at: Mapped[str] = mapped_column(String(64), nullable=False)
