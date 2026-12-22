"""下线 company / document / knowledge 三模块（2026-12-22）

Revision ID: e6d2a8b4c1f3
Revises: e5c1f7a9b3d2
Create Date: 2026-12-22

- DROP document.documents / document.document_chunks / company.companies / company.company_tags
- DROP SCHEMA company / document / knowledge（表均已确认为空）
- 从 screener.criteria_presets.qualitative 移除 audit_opinion / litigation 事实检查项
downgrade 不重建（数据不可恢复）。
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e6d2a8b4c1f3"
down_revision: str | None = "e5c1f7a9b3d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute('DROP TABLE IF EXISTS "document"."document_chunks"')
    op.execute('DROP TABLE IF EXISTS "document"."documents"')
    op.execute('DROP TABLE IF EXISTS "company"."company_tags"')
    op.execute('DROP TABLE IF EXISTS "company"."companies"')
    for schema in ("document", "knowledge", "company"):
        op.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')

    op.execute(
        """
        UPDATE screener.criteria_presets
        SET qualitative = COALESCE(
            (
                SELECT jsonb_agg(e ORDER BY ord)
                FROM jsonb_array_elements(qualitative) WITH ORDINALITY AS t(e, ord)
                WHERE e->>'check' NOT IN ('audit_opinion', 'litigation')
            ),
            '[]'::jsonb
        )
        WHERE qualitative @> '[{"check": "audit_opinion"}]'::jsonb
           OR qualitative @> '[{"check": "litigation"}]'::jsonb
        """
    )


def downgrade() -> None:
    # 退役模块不重建：company/document/knowledge 表与知识库数据已移除
    pass
