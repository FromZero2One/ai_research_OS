"""cleanup legacy tables and redundant id indexes

Revision ID: b7d9f1a3c5e8
Revises: f6b2c8d1a4e7
Create Date: 2026-12-16

第 5 项清理（2026-12-16）：
1. UUIDMixin.id 原来带 index=True，给每张带 mixin 的表都建了一个与主键完全重复的
   B-tree（纯写放大）。mixin 已去掉 index=True，本迁移删掉已存在的 7 个活跃表冗余索引
   （stock_prices 的已在 f6b2c8d1a4e7 删掉）。
2. 退役模块（research / portfolio / ai）与 task_manager 的遗留表代码已删、表仍在：
   ai.prompt_templates、portfolio.holdings / investment_journal、
   research.research_evidences / research_reports / research_sessions、
   core.task_records / core.observations。数据已备份到
   backups/legacy_tables_20261216.json（非空表：research_sessions 1 行、task_records 16 行）。
   注意：downgrade 只重建活跃表的 id 索引，遗留表不重建（数据在备份文件里）。
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7d9f1a3c5e8"
down_revision: str | None = "f6b2c8d1a4e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# 活跃表上与主键重复的 id 索引（schema, table, index）
_REDUNDANT_ID_INDEXES: list[tuple[str, str, str]] = [
    ("company", "companies", "ix_company_companies_id"),
    ("company", "company_tags", "ix_company_company_tags_id"),
    ("core", "event_log", "ix_core_event_log_id"),
    ("document", "document_chunks", "ix_document_document_chunks_id"),
    ("document", "documents", "ix_document_documents_id"),
    ("market", "data_freshness", "ix_market_data_freshness_id"),
    ("market", "financial_metrics", "ix_market_financial_metrics_id"),
]

_LEGACY_TABLES: list[str] = [
    "ai.prompt_templates",
    "portfolio.holdings",
    "portfolio.investment_journal",
    "research.research_evidences",
    "research.research_reports",
    "research.research_sessions",
    "core.task_records",
    "core.observations",
]


def upgrade() -> None:
    for schema, _table, index in _REDUNDANT_ID_INDEXES:
        op.execute(f'DROP INDEX IF EXISTS "{schema}"."{index}"')
    for qualified in _LEGACY_TABLES:
        op.execute(f"DROP TABLE IF EXISTS {qualified}")


def downgrade() -> None:
    for schema, table, index in _REDUNDANT_ID_INDEXES:
        op.execute(f'CREATE INDEX IF NOT EXISTS "{index}" ON "{schema}"."{table}" (id)')
    # 遗留表不重建：数据已归档 backups/legacy_tables_20261216.json
