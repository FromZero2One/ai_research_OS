# 简化第一批（S1：删除与清理）实施计划

> **For agentic workers:** 按任务逐项执行，每项完成即勾选并运行对应验证；提交时机按项目规范：整批完成后先给用户过目再 `git commit`（不推送）。

**Goal:** 按用户「先简化、再优化」的要求，删除 4 项低价值功能、清理死代码/依赖/配置/仓库垃圾，并用回归测试与构建验证不破坏现有主链路。

**Architecture:** 纯删减与清理，不做行为重构。删除功能时保留数据库表与历史运行记录的可读性（`stock_pledge` 表、`screener_run.combine_mode` 列保留），只移除代码入口、定时任务、规则与前端选项。

**Tech Stack:** FastAPI + SQLAlchemy/Alembic + APScheduler + pytest（后端）；Vue 3 + Vite + vue-tsc（前端）。

**Spec:** `docs/audit/2026-12-22-value-investing-architecture-review.md`（2026-12-22 修订：先简化 → 再优化 → 最后方法论）

## Global Constraints

- 回复与文档使用简体中文。
- 不自动提交、不推送；提交前按项目规范给用户过目。
- 不新增任何新依赖；只删除未用依赖、声明已在用的运行时依赖（`pymysql`、把 `psycopg2-binary` 移到主依赖），并经用户确认后执行 `uv`/`npm` 安装命令。
- ruff 只检查/格式化改动文件；全仓历史债不顺手修。
- Windows 下运行 uvicorn 需 `--reload`（本次不启动服务）。
- 测试命令均在 `backend/` 下执行：`.venv\Scripts\python -m pytest ...`；前端在 `frontend/` 下 `npm run build`。
- 删除文件属破坏性操作，本计划已列明清单，开工前由用户确认整份计划。

## Review Focus

- 旧数据库未跑种子刷新迁移时，预设 `qualitative` 仍可能含 `pledge_ratio` / `earnings_yield_spread`：`run_fact_checks` 对未知检查应返回 `not_found` 而不是崩溃；迁移 `insert_builtin_seeds` 负责刷新内置预设。
- 历史 `ScreenerRun` 行可能保存 `combine_mode='intersection'/'flatten'`：保留该列与报告读取兼容，不因删除分支而报错。
- API 传 `combine='intersection'` 必须返回 422（Pydantic `Literal["union"]` 或 service `ValueError`），不能 500。
- 删除 `earnings_yield_spread` 必须同时删掉 `seeds.py` 里两条规则与指标定义，否则触发 run 时会因缺指标报错。
- 删除 `industry_score` 后，union 排名排序键需退化为 `(hits, score, market_cap)`，不能残留 `None` 比较。
- 移除 `pinia` 前确认 `frontend/src` 无 `defineStore`；移除 `vue-echarts` 前确认只有 `echarts` 被引用。
- `.env.example` 不得再含 `AKSHARE_MYSQL_*` 明文示例或已删除配置。

---

### Task 1: 删除质押快照链路（保留 `market.stock_pledge` 表与模型）

**Files:**
- Modify: `backend/api/app.py`（移除 `register_job("pledge_snapshot", ...)` 与对应导入）
- Modify: `backend/core/scheduler.py`（移除 `PLEDGE_SNAPSHOT_SCHEDULE` 的 `_add_cron_job` 块）
- Modify: `backend/core/config.py`（移除 `PLEDGE_SNAPSHOT_SCHEDULE`）
- Modify: `backend/screener/ingest.py`（删除 `_GPZY_CODE`、`fetch_pledge_raw`、`ingest_marketwide_pledge`、`refresh_pledge_snapshot`）
- Modify: `backend/screener/fact_checks.py`（删除 `_CHECK_LABELS["pledge_ratio"]`、`_check_pledge_ratio_sync`、`run_fact_checks` 中 `pledge_ratio` 分派）
- Modify: `backend/screener/service.py`（删除 `fact_needs_pledge` 数据加载块，以及 `fin.setdefault("pledge_ratio", ...)`）
- Modify: `backend/screener/seeds.py`（删除「深度价值」「金融价值」预设中 `{"type":"fact_check","check":"pledge_ratio",...}` 条目）
- Modify: `backend/tests/test_fact_checks.py`（删除 `TestPledgeRatio`；顺序断言测试去掉 pledge 项）
- Modify: `backend/tests/test_red_flags.py`（删除 `TestIngestPledge`）
- Modify: `backend/tests/test_screener_presets_models.py`（把 `test_verified_presets_have_pledge_check` 改为断言内置预设不再含 `pledge_ratio`）
- Keep: `backend/market/models.py::StockPledge`、`backend/alembic/versions/a9b2c4d6e8f0_add_stock_pledge.py`（表保留）

**Interfaces:**
- Consumes: 无
- Produces: `fact_checks.run_fact_checks` 仅支持 `cash_coverage / receivable_divergence / inventory_divergence / goodwill_ratio`；未知 `check` 返回 `not_found`（既有行为）。

- [x] **Step 1:** 删除上述调度/配置/fact_check/ingest/service/seeds 代码与测试用例。
- [x] **Step 2:** 运行 `Select-String -Path backend -Pattern "pledge_snapshot|fetch_pledge_raw|ingest_marketwide_pledge|refresh_pledge_snapshot|_check_pledge_ratio_sync"`，期望除 `market/models.py` 与迁移文件外无命中。
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_fact_checks.py tests/test_red_flags.py tests/test_screener_presets_models.py tests/test_screener_presets_run.py -q`，期望全部通过。
- [x] **Step 4:** 运行 `cd backend && .venv\Scripts\python -m ruff check api/app.py core/scheduler.py core/config.py screener/ingest.py screener/fact_checks.py screener/service.py screener/seeds.py tests/test_fact_checks.py tests/test_red_flags.py tests/test_screener_presets_models.py`，期望通过。

---

### Task 2: 删除行业相对排名（industry_ranking）

**Files:**
- Delete: `backend/screener/industry_ranking.py`、`backend/tests/test_screener_industry_ranking.py`
- Modify: `backend/screener/service.py`（删除 `from screener.industry_ranking import ...` 与 `industry_rank = compute_industry_percentiles(...)` 注入块；union 排序键去掉 `industry_score`，改为 `(e["hits"], e["score"], market_cap)`)
- Modify: `backend/screener/report.py`（删除「行业分位」渲染块 `percentiles = snap.get("industry_percentiles") ...`）
- Modify: `backend/tests/test_screener_report.py`、`backend/tests/test_screener_report_presets.py`（删除 fixture 中 `industry_percentiles` 字段与对应断言）

**Interfaces:**
- Consumes: `screening.rank_candidates`、`compose.evaluate_quant_rules_by_preset` 返回结构保持不变。
- Produces: 候选对象不再包含 `industry_percentiles` / `industry_score`；报告不再输出「行业分位」行。

- [x] **Step 1:** 删除模块与测试文件，移除 service/report 引用及测试 fixture 字段。
- [x] **Step 2:** 运行 `Select-String -Path backend,frontend/src -Pattern "industry_ranking|compute_industry_percentiles|industry_percentiles|industry_score"`，期望无命中。
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_screener_report.py tests/test_screener_report_presets.py tests/test_screener_presets_run.py -q`，期望全部通过。
- [x] **Step 4:** 对改动文件运行 ruff check + format --check。

---

### Task 3: 预设组合仅保留 union（删除 intersection/flatten）

**Files:**
- Modify: `backend/screener/compose.py`（`compose_rules(presets, pool)` 去掉 `combine` 参数；删除 flatten 覆盖分支与 `combine == "union"` 条件标签；返回 `"combine": "union"` 常量；更新 docstring）
- Modify: `backend/screener/service.py`（三处 `compose_rules` 调用改为两参；`combine = params.get("combine", "union")`，`if combine != "union": raise ValueError(...)`）
- Modify: `backend/screener/routes/runs.py`（`combine: Literal["union"] = "union"`，非法值由 Pydantic 返回 422）
- Modify: `backend/screener/report.py`（注释/文档措辞只写 union，保留 `_preset_mode` 逻辑）
- Modify: `backend/tests/test_screener_compose.py`（删除 `test_flatten_concat_with_later_override`、`test_intersection_concat_all`；所有 `compose_rules` 调用改两参）
- Modify: `backend/tests/test_screener_report_presets.py`（删除 intersection 模式用例，保留 union）
- Modify: `frontend/src/stores/api.ts`（`combine: 'union'`）
- Modify: `frontend/src/views/Screener.vue`（删除 `combineMode` ref、`_COMBINES`、组合方式 `<el-select>`；`presetParams()` 固定 `combine: 'union'`）
- Keep: `backend/screener/models.py::ScreenerRun.combine_mode`（历史数据兼容，不删列）

**Interfaces:**
- Consumes: `CriteriaPreset.quant_rules / qualitative / style_tag`
- Produces: `compose_rules(presets: list, pool: str) -> dict`；`POST /api/v1/screener/runs` 的 `combine` 只接受 `"union"`（缺省 `"union"`），其它值返回 422。

- [x] **Step 1:** 修改 compose/service/routes 与测试；确认 `git grep -n "flatten\|intersection" -- backend frontend/src` 只剩迁移/历史兼容注释（如有）。
- [x] **Step 2:** 修改前端 `api.ts` 与 `Screener.vue`。
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_screener_compose.py tests/test_screener_presets_api.py tests/test_screener_report_presets.py tests/test_screener_presets_run.py -q`，期望通过（`test_trigger_bad_combine_422` 仍通过）。
- [x] **Step 4:** 运行 `cd frontend && npm run build`，期望成功。
- [x] **Step 5:** 对改动文件运行 ruff check + format --check。

---

### Task 4: 删除 earnings_yield_spread 指标与国债实时拉取（按用户确认；执行前二次确认）

> ⚠️ 核查备注：该指标实际已接入 10 年国债收益率（`service.py` 调 `fetch_bond_rate()`，`valuation.py` 用 `candidate["bond_yield_10y"]`），并非无数据源。删除会同时移除「深度价值」「金融价值」两个预设的 `>= 2.0` 规则与每次 run 的一次国债子进程调用。执行前需用户明确确认。

**Files:**
- Modify: `backend/screener/seeds.py`（删除 `BUILTIN_METRICS` 中 `earnings_yield_spread` 定义；删除「深度价值」「金融价值」预设中的两条规则）
- Modify: `backend/screener/valuation.py`（从 `VALUATION_METRICS`、`_VALUATION_INPUT_MAP` 删除；删除 `derive_valuation` 末尾 `bond_yield` 计算块）
- Modify: `backend/screener/service.py`（删除 run 内 `fetch_bond_rate` 注入块）
- Modify: `backend/screener/ingest.py`（删除 `_BOND_RATE_CODE` 与 `fetch_bond_rate`；保留 `_BOND_RATE_HISTORY_CODE` / `fetch_bond_rate_history` 供回测使用）
- Modify: `backend/tests/test_screener_valuation.py`（删除/替换 `earnings_yield_spread` 相关断言）
- Create: `backend/alembic/versions/<new_rev>_refresh_seeds_drop_pledge_ey.py`（`down_revision = "e6d2a8b4c1f3"`，`upgrade()` 调用 `insert_builtin_seeds(op.get_bind())`，`downgrade()` no-op；用于把 Task 1 + Task 4 的种子变更刷进已有数据库）

**Interfaces:**
- Consumes: `screener.ingest.fetch_bond_rate_history`（回测仍用）
- Produces: `VALUATION_METRICS = {"pe","pb","ps","peg","fcf_yield"}`；内置指标与预设不再含 `earnings_yield_spread`。

- [x] **Step 1:** 修改代码与测试；运行 `Select-String -Path backend -Pattern "earnings_yield_spread|fetch_bond_rate\b|bond_yield_10y"`，期望仅 `fetch_bond_rate_history` 与回测相关代码命中。
- [x] **Step 2:** 新建刷新种子迁移；运行 `cd backend && .venv\Scripts\python -m alembic heads` 确认唯一 head；运行 `PYTHONPATH=. .venv\Scripts\python -m alembic upgrade head`（需 docker Postgres 运行）。
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_screener_valuation.py tests/test_screener_screening.py tests/test_screener_report.py tests/test_screener_report_presets.py -q`，期望通过。
- [x] **Step 4:** 对改动文件运行 ruff check + format --check。

---

### Task 5: 删除死代码

**Files:**
- Modify: `backend/screener/backtest_data.py`（删除未被引用的 `_load_day_closes`、`_load_day_volumes`）
- Modify: `backend/screener/ingest.py`（删除未被引用的 `_child_single`）

**Interfaces:**
- Consumes: 无
- Produces: 无（仅删除）。

- [x] **Step 1:** 先确认引用为零：`Select-String -Path backend -Pattern "_load_day_closes|_load_day_volumes|_child_single"` 仅命中定义处。
- [x] **Step 2:** 删除这两个函数。
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_screener_backtest_data.py tests/test_screener_backtest_core.py tests/test_screener_ingest.py -q`，期望通过。
- [x] **Step 4:** 对改动文件运行 ruff check + format --check。

---

### Task 6: 依赖与配置清理

**Files:**
- Modify: `backend/pyproject.toml`（dependencies 删 `openai`、`langgraph`、`opentelemetry-api`、`opentelemetry-sdk`；新增 `pymysql>=1.1`；把 `psycopg2-binary>=2.9` 从 dev extra 移到 dependencies；说明：`pymysql` 为 `backtest_data.py` 运行时使用，`psycopg2-binary` 为 `price_staging.py` 运行时使用）
- Modify: `backend/uv.lock`（通过 `cd backend && uv lock` 重新生成；再 `uv sync --extra dev` 同步 `.venv`，装回 `mypy`）
- Modify: `.pre-commit-config.yaml`（mypy entry 去掉已删除的 `research/schemas.py`）
- Modify: `backend/core/config.py`（删除未使用的 `DEBUG`、`AKSHARE_ENABLED`、`YFINANCE_ENABLED`、`EVENT_LOG_RETENTION_DAYS`）
- Rewrite: `backend/.env.example`（与 `config.py` 对齐：保留 `APP_NAME/ENV/DATABASE_URL/DB_POOL_SIZE/DB_MAX_OVERFLOW/DATABASE_ECHO/REDIS_URL/AKSHARE_MCP_DIR/AKSHARE_CLOUD_MCP_URL/BACKTEST_MYSQL_URL/BACKTEST_*/SCHEDULER_ENABLED/MARKET_DATA_SCHEDULE/FINANCIAL_DATA_SCHEDULE/SCREENER_SCHEDULE/OUTCOMES_BACKFILL_SCHEDULE/SCREENER_MIN_TURNOVER/SCREENER_MIN_MARKET_CAP/SCREENER_MAX_PER_INDUSTRY/SCREENER_SCHEDULE_PRESETS/CORS_ORIGINS`；删除 `AKSHARE_MYSQL_*` 与已删字段）
- Note: 本机 `backend/.env` 的 `LLM_PROVIDER/OPENAI_*/SECRET_KEY` 残留仅本地清理（不入库），不在计划内自动改。

**Interfaces:**
- Consumes: 无
- Produces: `settings` 不再提供 `DEBUG/AKSHARE_ENABLED/YFINANCE_ENABLED/EVENT_LOG_RETENTION_DAYS`；`.env.example` 与 `Settings` 字段一一对应。

- [x] **Step 1:** 修改 `pyproject.toml`、`.pre-commit-config.yaml`、`config.py`、`.env.example`。
- [x] **Step 2:** 运行 `cd backend && uv lock` 并 `uv sync --extra dev`，检查 `Select-String -Path uv.lock -Pattern '^name = "(openai|langgraph|opentelemetry-api|opentelemetry-sdk)"'` 无命中；`mypy --version` 可用。
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_core.py tests/test_scheduler.py -q`，期望通过。
- [x] **Step 4:** 运行 `Select-String -Path backend -Pattern "YFINANCE_ENABLED|AKSHARE_ENABLED|EVENT_LOG_RETENTION_DAYS|settings\.DEBUG"`，期望无命中（文档在 Task 10 清理）。

---

### Task 7: 仓库卫生与废弃文件

**Files:**
- Delete: `backend/tests/test_data/{empty_page,empty_pages,encrypted,sample_report,single_page}.pdf`（无引用的孤儿测试数据）
- Delete: `backend/data/presets_qualitative_backup.json`
- Untrack: `backend/tools/main_board_stocks.csv`（保留本地文件，`git rm --cached`，`.gitignore` 已有该路径）
- Delete: `docker/Dockerfile.backend`（无引用且安装顺序错误）
- Modify: `docker/init.sql`（删除过期的「ai/research/portfolio 表保留」注释，保留建 schema 与 pg_trgm）
- Modify: `Makefile`（删除失效的 `ingest-sample` 目标及 `.PHONY` 中对应项；`clean` 去掉不存在的 uploads 清理行）
- Modify: `.gitignore`（追加 `.pytest_cache/`、`.ruff_cache/`）

**Interfaces:**
- Consumes: 无
- Produces: 无（仓库清理）。

- [x] **Step 1:** 确认无引用：`Select-String -Path README.md,USAGE.md,backend,docker,Makefile -Pattern "Dockerfile.backend|sample_report.pdf|presets_qualitative_backup|main_board_stocks|ingest-sample"`，按结果同步处理（Task 10 负责文档）。
- [x] **Step 2:** 执行删除/取消跟踪/修改。
- [x] **Step 3:** 运行 `git status --short` 核对仅预期文件变动；运行 `cd backend && .venv\Scripts\python -m pytest tests/test_core.py -q` 确认测试数据删除不影响测试。

---

### Task 8: 前端未用依赖清理

**Files:**
- Modify: `frontend/package.json`、`frontend/package-lock.json`（移除 `vue-echarts`、`pinia`）
- Modify: `frontend/src/main.ts`（删除 `import { createPinia } from 'pinia'` 与 `app.use(createPinia())`）
- Modify: `frontend/README.md`（技术栈删除 Pinia、vue-echarts 描述，保留 ECharts）

**Interfaces:**
- Consumes: 无
- Produces: 前端仅使用 `echarts`（`StockChart.vue` 直接 import），不使用 Pinia/vue-echarts。

- [x] **Step 1:** 确认 `Select-String -Path frontend/src -Recurse -Pattern "defineStore|vue-echarts"` 无命中。
- [x] **Step 2:** 运行 `cd frontend && npm uninstall vue-echarts pinia`（刷新 lock），修改 `main.ts` 与 `frontend/README.md`。
- [x] **Step 3:** 运行 `cd frontend && npm run build`，期望成功。

---

### Task 9: `_PERIOD_RANK` 单一来源

**Files:**
- Create: `backend/screener/periods.py`（`PERIOD_RANK = {"Q1":1,"Q2":2,"Semi":2,"Q3":3,"Q4":4,"Annual":4}`；`def period_key(year: int, period: str | None) -> tuple[int, int]: return (year, PERIOD_RANK.get(period or "", 0))`）
- Modify: `backend/screener/screening.py`、`backend/screener/service.py`、`backend/screener/valuation.py`、`backend/screener/routes/runs.py`（删除本地 `_PERIOD_RANK`，改为 `from screener.periods import PERIOD_RANK` 或 `period_key`）
- Test: 现有 `tests/test_screener_ingest_service.py::TestLatestFinancials`、`tests/test_screener_valuation.py`、`tests/test_screener_backtest_data.py` 覆盖多期排序。

**Interfaces:**
- Consumes: 无
- Produces: `screener.periods.PERIOD_RANK: dict[str, int]`、`screener.periods.period_key(year: int, period: str | None) -> tuple[int, int]`。

- [x] **Step 1:** 新建 `periods.py`，替换四处定义；确认 `Select-String -Path backend -Pattern "_PERIOD_RANK\s*="` 只剩 `periods.py` 一处（`valuation._PERIOD_ANNUALIZE` 保留）。
- [x] **Step 2:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_screener_ingest_service.py tests/test_screener_valuation.py tests/test_screener_backtest_data.py -q`，期望通过。
- [x] **Step 3:** 对改动文件运行 ruff check + format --check。

---

### Task 10: 文档同步与整批验证

**Files:**
- Modify: `README.md`（依赖示例去掉 openai/langgraph；删除 pledge_snapshot 调度/配置行；预设组合仅写 union；指标数口径按 `BUILTIN_METRICS` 实际数量；删除 yfinance 支持表述）
- Modify: `USAGE.md`（组合方式只写 union；已删除功能说明同步）
- Modify: `backend/README.md`（配置表删除 `PLEDGE_SNAPSHOT_SCHEDULE`、`DEBUG`、`AKSHARE_ENABLED`、`YFINANCE_ENABLED`、`EVENT_LOG_RETENTION_DAYS`；调度表删除 pledge；依赖说明）
- Modify: `docs/ARCHITECTURE.md`（调度 job 从 5 个改 4 个；事实检查去掉 pledge_ratio；行业排名描述删除；数据表保留 `stock_pledge` 但注明不再刷新）
- Modify: `frontend/README.md`（已在 Task 8 处理）

- [x] **Step 1:** 更新上述文档，运行 `Select-String -Path README.md,USAGE.md,backend/README.md,docs/ARCHITECTURE.md,frontend/README.md -Pattern "pledge_snapshot|PLEDGE_SNAPSHOT|industry_ranking|intersection|flatten|earnings_yield_spread|vue-echarts|pinia|YFINANCE"`，确认仅剩必要的「已下线/表保留」说明。
- [x] **Step 2:** 后端改动文件统一 ruff：`cd backend && .venv\Scripts\python -m ruff check <changed files>` 与 `ruff format --check <changed files>`。
- [x] **Step 3:** 全量后端测试：`cd backend && .venv\Scripts\python -m pytest -q`（需 docker Postgres 运行），期望全部通过（历史 2 skipped 可保留）。
- [x] **Step 4:** 前端构建：`cd frontend && npm run build`，期望成功。
- [x] **Step 5:** 汇报改动与验证结果；按项目规范拟提交信息给用户过目后提交（不推送）。

> 执行记录：已提交 `41a4942 简化第一批 :`（54 文件，+517 / −5807），未推送。

## 验证分层

- 代码：后端定向 pytest（每任务）+ 全量 pytest（Task 10）+ 前端 `npm run build` + 改动文件 ruff check/format。
- 迁移：`alembic heads` 唯一 + `alembic upgrade head` 成功。
- 文档：通读检查 + grep 残留。
- 未确认项：`earnings_yield_spread` 删除（Task 4）执行前需用户二次确认；仓库删除清单（Task 7）随整份计划确认。
