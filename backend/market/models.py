"""Market Center ORM models — prices, financials, freshness."""

from __future__ import annotations

from datetime import UTC, date, datetime
from enum import StrEnum

from sqlalchemy import Date, DateTime, Float, Index, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from core.base import Base, TimestampMixin, UUIDMixin


class StockPrice(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "stock_prices"

    # ticker 不再单列索引：uq_stock_prices_ticker_date 的左前缀已覆盖该查询路径
    # （2026-12-15 待办⑦删除两个冗余索引，迁移 f6b2c8d1a4e7）。
    ticker: Mapped[str] = mapped_column(String(16), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    open: Mapped[float | None] = mapped_column(Float, nullable=True)
    high: Mapped[float | None] = mapped_column(Float, nullable=True)
    low: Mapped[float | None] = mapped_column(Float, nullable=True)
    close: Mapped[float | None] = mapped_column(Float, nullable=True)
    volume: Mapped[float | None] = mapped_column(Float, nullable=True)
    adjusted_close: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 流通股本（新浪 outstanding_share，流通 A 股口径）：不复权 close × 本列 = 流通市值
    outstanding_share: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 数据溯源：本次行情的采集来源与复权口径（默认新浪日线：不复权 close + 后复权 adjusted_close）
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="sina", server_default="sina"
    )
    adj_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="raw+hfq", server_default="raw+hfq"
    )

    # Composite unique: one row per ticker per date (幂等灌库前提)
    __table_args__ = (
        UniqueConstraint("ticker", "date", name="uq_stock_prices_ticker_date"),
        # 日更/回测按日期范围查（market_sync 的 date <= today、回测区间取价）
        Index("ix_market_stock_prices_date", "date"),
        {"schema": "market"},
    )


class FinancialMetricName(StrEnum):
    """标准化财务指标名称（值即数据库中存储的字符串，兼容历史数据）。"""

    REVENUE = "revenue"
    NET_INCOME = "net_income"
    GROSS_PROFIT = "gross_profit"
    OPERATING_INCOME = "operating_income"
    EBITDA = "ebitda"
    ROE = "roe"
    ROA = "roa"
    EPS = "eps"
    DIVIDEND_PER_SHARE = "dividend_per_share"
    DIVIDEND_YIELD = "dividend_yield"
    MARKET_CAP = "market_cap"
    BOOK_VALUE = "book_value"
    CURRENT_RATIO = "current_ratio"
    QUICK_RATIO = "quick_ratio"
    DEBT_TO_EQUITY = "debt_to_equity"
    ASSET_TURNOVER = "asset_turnover"
    INVENTORY_TURNOVER = "inventory_turnover"
    RECEIVABLES_TURNOVER = "receivables_turnover"
    FREE_CASH_FLOW = "free_cash_flow"
    CAPEX = "capex"
    TAX_RATE = "tax_rate"


class FinancialMetricUnit(StrEnum):
    """标准化财务指标单位（值即存储字符串）。"""

    YUAN = "元"
    YUAN_10K = "万元"
    YUAN_100M = "亿元"
    PERCENT = "%"
    RATIO = "倍"
    SHARES = "股"


# 中文指标名 → 标准枚举值（用于入库前归一化）
_METRIC_NAME_CN_MAP: dict[str, str] = {
    "营业收入": "revenue",
    "营收": "revenue",
    # 财报摘要接口（stock_financial_abstract）的指标名变体
    "营业总收入": "revenue",
    "归属于母公司所有者的净利润": "net_income",
    "基本每股收益": "eps",
    "净利润": "net_income",
    "毛利润": "gross_profit",
    "营业利润": "operating_income",
    "净资产收益率": "roe",
    "总资产收益率": "roa",
    "每股收益": "eps",
    "每股分红": "dividend_per_share",
    "股息率": "dividend_yield",
    "总市值": "market_cap",
    "账面价值": "book_value",
    "流动比率": "current_ratio",
    "速动比率": "quick_ratio",
    "资产负债率": "debt_to_equity",
    "总资产周转率": "asset_turnover",
    "存货周转率": "inventory_turnover",
    "应收账款周转率": "receivables_turnover",
    "自由现金流": "free_cash_flow",
    "资本支出": "capex",
    "实际税率": "tax_rate",
}


def normalize_metric_name(name: str) -> str:
    """把中文/别名指标名归一化为标准枚举值；未知名称原样返回（小写化）。"""
    return _METRIC_NAME_CN_MAP.get(name, name.strip().lower())


class FinancialMetric(Base, UUIDMixin, TimestampMixin):
    __tablename__ = "financial_metrics"
    __table_args__ = (
        UniqueConstraint(
            "ticker",
            "fiscal_year",
            "fiscal_period",
            "metric_name",
            name="uq_financial_metrics_ticker_year_period_metric",
        ),
        # 回测按报告期取数 / 缺期检测走 (fiscal_year, fiscal_period)
        Index("ix_market_financial_metrics_year_period", "fiscal_year", "fiscal_period"),
        {"schema": "market"},
    )

    ticker: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    fiscal_year: Mapped[int] = mapped_column(nullable=False)
    fiscal_period: Mapped[str] = mapped_column(String(16), nullable=False)  # Q1/Q2/Q3/Q4/Annual
    metric_name: Mapped[str] = mapped_column(String(128), nullable=False)
    """存储归一化后的标准名（FinancialMetricName 值），历史数据保持原值兼容读取"""

    metric_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    metric_unit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    """标准单位（FinancialMetricUnit 值），历史数据为 NULL"""

    reported_at: Mapped[datetime | None] = mapped_column(nullable=True)

    announcement_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    """公告日（Point-in-Time）：回测只使用公告日 <= 调仓日的数据。"""


class IngestRun(Base, UUIDMixin, TimestampMixin):
    """外部采集审计（raw landing / 财务 / 历史日线批），只增不改。"""

    __tablename__ = "ingest_runs"
    __table_args__ = (
        Index("ix_market_ingest_runs_dataset_trade_date", "dataset", "trade_date"),
        Index("ix_market_ingest_runs_started_at", "started_at"),
        {"schema": "market"},
    )

    source: Mapped[str] = mapped_column(String(16), nullable=False)
    dataset: Mapped[str] = mapped_column(String(32), nullable=False)
    trade_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    row_count: Mapped[int | None] = mapped_column(nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class StockSnapshot(Base, UUIDMixin, TimestampMixin):
    """全市场快照本地表（行情日更写入，选股读取最近交易日）。"""

    __tablename__ = "stock_snapshot"
    __table_args__ = (
        UniqueConstraint("trade_date", "ticker", name="uq_market_stock_snapshot_date_ticker"),
        {"schema": "market"},
    )

    ticker: Mapped[str] = mapped_column(String(16), nullable=False)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    price: Mapped[float | None] = mapped_column(Float, nullable=True)
    turnover: Mapped[float | None] = mapped_column(Float, nullable=True)
    market_cap: Mapped[float | None] = mapped_column(Float, nullable=True)
    float_market_cap: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(
        String(16), nullable=False, default="sina", server_default="sina"
    )
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DataFreshness(Base, UUIDMixin, TimestampMixin):
    """Per-ticker data freshness tracking — when was each data type last fetched.

    One row per (ticker, data_type) combination, upserted on each successful fetch.
    """

    __tablename__ = "data_freshness"
    __table_args__ = (
        UniqueConstraint("ticker", "data_type", name="uq_data_freshness_ticker_data_type"),
        {"schema": "market"},
    )

    ticker: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    data_type: Mapped[str] = mapped_column(String(32), nullable=False)
    """prices | financials | profile | news"""

    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
    )
    """When the data was last successfully fetched."""

    record_count: Mapped[int | None] = mapped_column(nullable=True)
    """How many records were fetched (e.g. number of price rows)."""

    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ok")
    """ok | stale | error | never_fetched"""

    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class StockIndustry(Base, UUIDMixin, TimestampMixin):
    """个股行业分类（新浪行业节点），供选股报告/深判上下文使用。"""

    __tablename__ = "stock_industry"
    __table_args__ = (
        UniqueConstraint("ticker", name="uq_stock_industry_ticker"),
        {"schema": "market"},
    )

    ticker: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    industry_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    industry_name: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="sina")


class StockPledge(Base, UUIDMixin, TimestampMixin):
    """股权质押快照（东财 stock_gpzy_pledge_ratio_em，只含有质押的公司）。

    v4-T6a：fact_checks.pledge_ratio 数据源。候选不在本表 = 无质押 = pass；
    质押比例单位为 %（质押股数/总股本 ×100，接口原始口径）。
    快照数据：每次采集先删再插（幂等），保留最新一期即可。
    """

    __tablename__ = "stock_pledge"
    __table_args__ = (
        UniqueConstraint("ticker", name="uq_stock_pledge_ticker"),
        {"schema": "market"},
    )

    ticker: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    pledge_ratio: Mapped[float] = mapped_column(nullable=False)
    """质押比例（%，质押股数/总股本 ×100）"""
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    """快照交易日期"""


class StockIndustryHistory(Base):
    """申万行业分类历史（计入日期 → 行业代码/名称），供回测按调仓日取当时行业。

    数据源：申万宏源 StockClassifyUse_stock.xls（含每只股票的行业变更历史，
    计入日期为生效日）。行业代码→一级行业名称由现有 stock_industry 反推。
    """

    __tablename__ = "stock_industry_history"
    __table_args__ = {"schema": "market"}

    ticker: Mapped[str] = mapped_column(String(16), primary_key=True)
    start_date: Mapped[date] = mapped_column(Date, primary_key=True)
    industry_code: Mapped[str] = mapped_column(String(16), nullable=False)
    industry_name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=True
    )


class StockListing(Base):
    """个股上市/退市日期（沪深交易所名录，供回测上市年限过滤）。

    ticker 为自然主键（一票一行，无需 UUID 主键与额外索引）；
    delist_date 来自交易所退市名录，未退市为 NULL。
    """

    __tablename__ = "stock_listing"
    __table_args__ = {"schema": "market"}

    ticker: Mapped[str] = mapped_column(String(16), primary_key=True)
    list_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    delist_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    name: Mapped[str | None] = mapped_column(String(64), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=True
    )
