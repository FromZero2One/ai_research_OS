# 下线 company / document / knowledge 三模块（2026-12-22）

范围（用户确认）：删审计意见/诉讼检查、company 模块壳与表、覆盖矩阵、Qdrant 容器与 document 相关依赖。

## 批次 1：删 document + knowledge 整条链

- [x] `backend/document/`、`backend/knowledge/` 删除；`core/adapters/{embedding,pdf_parser,reranker,vector_store}.py` 删除（保留 cache.py）
- [x] `core/config.py` 删 Vector/Embedding/Ollama/Document/BM25 配置；`core/container.py`/`interfaces.py` 删 knowledge/document/company 服务与 Protocol；`api/app.py` 删 document/company 路由与模型导入、删除 embedding prewarm
- [x] `screener/fact_checks.py` 删 audit_opinion/litigation 及检索代码；`run_fact_checks(checks, financials, financial_type=None)`
- [x] `screener/service.py` 删 `_create_knowledge`、`_resolve_company_id(s)`、knowledge/company_ids 传递
- [x] `screener/seeds.py` 深度价值/金融价值去 audit_opinion/litigation；DB 预设行由迁移同步
- [x] `market/service/freshness_service.py` 删 `get_coverage_matrix`/`dt_priority`；`freshness_routes.py` 删 `/market/freshness/coverage`
- [x] `screener/routes/runs.py` data-quality 去 knowledge 字段/告警
- [x] 前端删 `Documents.vue`、路由/侧边栏/命令面板入口、api.ts 文档/公司 hooks、Market 覆盖矩阵、Screener 知识库行
- [x] `tools/{fetch_cninfo_reports,upload_reports,index_pending_parallel,check_kb_hit}.py` 移入 `tools/archive/`；`tools/README.md` 清理
- [x] `scripts/seed_data.py` 删除（仅 seed Company）
- [x] `pyproject.toml` 去 document/vector/AI 依赖；`.env.example`/`.env` 清理
- [x] `docker-compose.yml` 删 qdrant 服务与卷；`init.sql` 删 company/document/knowledge schema
- [x] 删除 `tests/{test_document,test_pdf_parser,test_content_classifier,test_freshness_coverage}.py`；清理 conftest 与其他测试
- [x] 验证：ruff 改动文件、pytest 相关测试（fast/单测）、`npm run build`

## 批次 2：删 company 模块壳与表

- [x] 删 `backend/company/`
- [x] `market/service/search_service.py` 改查 `market.stock_listing`；`search_routes.py` 文档更新
- [x] `screener/routes/runs.py` data-quality 公司数改查 `market.stock_listing`（活跃 A 股）
- [x] `screener/pool.py` 删 watchlist 分支与 `watched_tickers` 参数；`service.py` 去 Company watched 读取
- [x] `tools/run_backtest_queue.py` 去 Company 活跃票池，直接用本地全市场票池
- [x] 新 alembic 迁移：DROP document/company 表与 schema，清理 `criteria_presets.qualitative` 中 audit_opinion/litigation；`alembic/env.py` 去 company/document 导入
- [x] 验证：alembic upgrade head；psql 确认表/schema 已删、预设清理；pytest；ruff

## 批次 3：文档与基础设施同步

- [x] 停删 `airesearch-qdrant` 容器及 qdrant 卷；确认 docker ps
- [x] 更新 `AGENTS.md`、`README.md`、`USAGE.md`、`backend/README.md`、`frontend/README.md`、`docs/ARCHITECTURE.md`、`memory/ai-research-os-session.md`
- [x] 全仓 grep 残留引用；完整相关验证；汇报（不提交不推送）

