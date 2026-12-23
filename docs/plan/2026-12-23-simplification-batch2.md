# 简化第二批（S2：去重与统一）实施计划

> **For agentic workers:** 按任务逐项执行，每项完成即勾选并运行对应验证；提交时机按项目规范：整批完成后先给用户过目再 `git commit`（不推送）。

**用户已确认（2026-12-23）：**
- Task 1：接受 `BUILTIN_METRICS` 由注册表生成（字段与现有 48 条逐条一致）。
- Task 4：采用 ① 合并为单一 pipeline cron（保留子步骤函数与手动入口）。
- 审计文档中的性能债（`upsert_metrics_batch` 逐期 DELETE、回测财务全表扫描、`backfill_outcomes` 重复拉指数）留第三批。

**Goal:** 在 S1（删除与清理）完成后的干净地基上，消除三处结构性重复与顺序错误：指标定义/计算/覆盖率的多处散落、两套 akshare 子进程执行器、以及依赖墙钟时间的数据管道顺序。

**Architecture:** 只做去重与统一，不引入新功能、不改筛选语义（预设规则与筛选结果应保持逐字节一致）。所有统一以「现有行为不变、测试全绿」为硬约束；必要时先写特征测试固定现状，再重构。

**Tech Stack:** FastAPI + SQLAlchemy/Alembic + APScheduler + pytest（后端）；Vue 3 + Vite + vue-tsc（前端）。

**Spec:** `docs/audit/2026-12-22-value-investing-architecture-review.md` §3.1、§3.2、§4「第二批 S2」。

**前置状态：** S1 已完成，其中 `_PERIOD_RANK` 四处重复已收敛到 `backend/screener/periods.py`（`PERIOD_RANK` + `period_key`），本批无需重复处理。

## Global Constraints

- 回复与文档使用简体中文。
- 不自动提交、不推送；提交前按项目规范给用户过目。
- 不新增依赖；如需变更依赖必须先说明用途并经用户确认。
- ruff 只检查/格式化改动文件；全仓历史债不顺手修。
- 测试命令均在 `backend/` 下执行：`.venv\Scripts\python -m pytest ...`；前端在 `frontend/` 下 `npm run build`。
- Windows 下 uvicorn 需 `--reload`；测试与实盘运行不要并发（pytest 会清 dev 库 screener 表）。
- 语义不变：内置预设与指标种子（`BUILTIN_METRICS` / `BUILTIN_PRESETS`）的输出、筛选结果、报告结构在重构前后必须一致。
- 破坏性操作（删除模块/文件/表、改迁移）须先经用户确认。

## Review Focus

- 指标注册表必须是**单一事实源**：`seeds.py` 的指标定义、`screening.SNAPSHOT_FIELDS`、`valuation` 的派生依赖映射、`routes/runs.py::_DQ_METRICS`、覆盖率与报告标签都应从注册表派生；不得出现两套需要手工同步的清单。
- 注册表重构不改变数据库种子内容：若 `BUILTIN_METRICS` 条目字段/顺序变化，需确认既有迁移 `insert_builtin_seeds` 幂等刷新仍成立，且 `test_screener_presets_models.py`、`test_screener_metric_coverage.py` 全绿。
- 合并 akshare 执行器时，失败语义要明确且统一：`market/akshare_executor.py::run_akshare` 当前返回 `None`（非零退出/异常/超时），`screener/ingest.py::_run_child` 当前抛 `RuntimeError` 并解析 `__R__:` JSON。合并后选择一种约定（推荐：底层返回 stdout 或抛统一异常 / 上层解析），并同步所有调用方与测试 monkeypatch 点。
- `screener/backtest_data.py` 依赖 `screener.ingest._AKSHARE_PROLOGUE` 与 `_run_child`；合并执行器时需同时处理这两处引用，避免回测拉数链路断裂。
- 数据管道顺序：现状 `market_data_update` 工作日 18:00、`financial_data_update` 3:15、`screener_schedule` 16:30（选股早于日更且财务是当日凌晨），且全市场同步不写 `data_freshness`。统一后应为「日更完成 → 写 freshness → 再触发选股」，并保留失败记录（`data_freshness.status='error'`）。
- 保留 `SCHEDULER_ENABLED`、`MARKET_DATA_SCHEDULE`、`FINANCIAL_DATA_SCHEDULE`、`SCREENER_SCHEDULE` 的向后兼容语义，或在迁移文档中明确替代关系与 `.env.example` / `backend/README.md` 同步。
- `data_freshness` 目前无 `(ticker, data_type)` 唯一约束（`FreshnessService.upsert` 靠先查后插）；全市场级汇总写入需决定 `ticker` 口径（如 `__MARKET__`）与 `data_type` 取值（`prices` / `financials`），并在 S2 或第三批统一约束。

---

### Task 1: 指标注册表（`screener/registry.py`）——核心建模

**Files:**
- Create: `backend/screener/registry.py`（指标元数据单一来源：`key / name_cn / category / data_source / description / unit / kind（snapshot|raw|derived）/ inputs / compute` 等，提供查询函数：快照字段集合、派生指标依赖、指标定义列表、供种子使用）
- Modify: `backend/screener/screening.py`（`SNAPSHOT_FIELDS` 与规则求值中的指标分派改为从 registry 读取；保持 `_metric_value` / `_rule_value` 行为一致）
- Modify: `backend/screener/valuation.py`（`VALUATION_METRICS` / `QUALITY_METRICS` / `BANK_METRICS` / `VALUATION_INPUTS` / `QUALITY_INPUTS` / `BANK_INPUTS` / `_VALUATION_INPUT_MAP` / `_QUALITY_INPUT_MAP` / `required_data_metrics` 改为由 registry 派生；保留原导出名以兼容调用方）
- Modify: `backend/screener/seeds.py`（`BUILTIN_METRICS` 改为由 registry 生成，字段与现有 48 条种子完全一致；`insert_builtin_seeds` 不变）
- Modify: `backend/screener/routes/runs.py`（`_DQ_METRICS` 改为从 registry 取数据质量关键指标集合）
- Test: `backend/tests/test_screener_registry.py`（新增：注册表与 `BUILTIN_METRICS`/`required_data_metrics` 一致性、无重复 key、每个 derived 指标有输入声明与计算函数）

**Interfaces:**
- Consumes: `market.domain.FinancialMetricEntry`、`screener.valuation` 现有计算函数
- Produces: `screener.registry.METRICS`（或等价只读映射）、`snapshot_fields()`、`metric_definitions()`、`derived_inputs(metric_key)`；既有常量名与返回结构保持兼容。

- [x] **Step 1:** 盘点现有指标散落点：`seeds.py::BUILTIN_METRICS`（48 条）、`screening.py::SNAPSHOT_FIELDS`、`valuation.py` 的指标集合与输入映射、`routes/runs.py::_DQ_METRICS`、`report.py` 标签、`service.py` 的加载指标集合；先写一致性测试固定现状（含 48 条种子快照对比），确保重构前后输出不变。
- [x] **Step 2:** 新建 `screener/registry.py`，定义指标元数据与派生依赖；把 `seeds.py` / `valuation.py` / `screening.py` / `routes/runs.py` 改为从 registry 派生，保留对外常量名。
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_screener_registry.py tests/test_screener_valuation.py tests/test_screener_screening.py tests/test_screener_metric_coverage.py tests/test_screener_presets_models.py -q`，期望全部通过。
- [x] **Step 4:** 核对内置种子无漂移：在 `alembic upgrade head` 后确认内置指标条数仍为 48、预设规则不变；对改动文件运行 ruff check + format --check。

---

### Task 2: 指标注册表——消费方与文档对齐

**Files:**
- Modify: `backend/screener/report.py`（指标中文标签/格式化从 registry 取，消除本地重复映射）
- Modify: `backend/screener/service.py`（`_JUDGE_SNAPSHOT_FIELDS` / 数据加载指标集合若与 registry 重复则改为派生；不改筛选与判定逻辑）
- Modify: `backend/screener/routes/presets.py`（`GET /screener/metrics` 改为从 registry/DB 一致来源输出，保持响应结构不变）
- Modify: `frontend/src/stores/api.ts`、`frontend/src/views/Screener.vue`（仅当指标展示仍存在前端本地中文映射时改为消费 `GET /screener/metrics`；否则确认无改动并记录）
- Modify: `README.md`、`backend/README.md`、`docs/ARCHITECTURE.md`（指标数统一按 registry 实际数量表述，不再出现 48/42/49 漂移）

**Interfaces:**
- Consumes: Task 1 的 `screener.registry`
- Produces: 指标相关展示/覆盖率/报告标签全部从单一来源派生；`GET /screener/metrics` 与 `GET /screener/data-quality` 行为不变。

- [x] **Step 1:** 运行 `git grep -n -E "name_cn|nameMap|metric.*label|48|42|49" -- backend/screener frontend/src README.md backend/README.md docs/ARCHITECTURE.md`，列出所有指标名称/数量重复点。
- [x] **Step 2:** 逐个改为 registry 派生；保持 API 响应字段与报告文本格式不变。
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_screener_presets_api.py tests/test_screener_report.py tests/test_screener_report_presets.py tests/test_screener_api.py -q`；前端 `cd frontend && npm run build`。
- [x] **Step 4:** 对改动文件运行 ruff check + format --check；文档 grep 确认指标数表述一致。

> 执行记录：`report.py` 无本地指标中文映射（仅预设/结果/期限标签），无需改动；前端 `Screener.vue` 已消费 `GET /screener/metrics`（无本地中文映射），无需改动；`service.py` 的 `_YJBB_METRICS`/`_MAIN_FINANCE_METRICS`/`_BS_CF_METRICS` 与 `_JUDGE_SNAPSHOT_FIELDS` 行情部分改为 registry 派生（`ingest_source` / `JUDGEMENT_SNAPSHOT_METRICS`），成员与原集合逐条一致；`GET /screener/metrics` 保持读 `metric_defs` 表并新增测试断言 DB 与注册表逐条一致。

---

### Task 3: 合并两套 akshare 子进程执行器

**Files:**
- Modify: `backend/market/akshare_executor.py`（统一子进程入口：`run_akshare` 负责 uv run、环境变量、代理清理、UTF-8、超时、错误日志；新增 `run_akshare_payload(code, timeout=..., env_args=...)` 或等价解析 `__R__:` JSON 的薄封装，统一异常/None 语义）
- Modify: `backend/screener/ingest.py`（删除本地 `_run_child` 实现，改为调用 `market.akshare_executor` 的统一入口；保留 `_AKSHARE_PROLOGUE` 或迁至共享位置供回测复用）
- Modify: `backend/screener/backtest_data.py`（`_run_child` / `_AKSHARE_PROLOGUE` 引用改为统一入口）
- Modify: `backend/tests/test_screener_ingest.py`、`backend/tests/test_screener_ingest_batch.py`、`backend/tests/test_screener_backtest_data.py`（同步 monkeypatch 点与异常断言）
- Test: `backend/tests/test_akshare_safety.py`、`backend/tests/test_market.py`（保持现有执行器安全/行为断言，必要时补充统一后 JSON 解析与失败用例）

**Interfaces:**
- Consumes: `core.config.settings.AKSHARE_MCP_DIR`、`market.akshare_executor` 现有 `build_akshare_env` / `to_float`
- Produces: 单一 akshare 子进程执行入口；`screener.ingest` 与 `market` 服务共用同一套超时、环境变量与错误语义；`_run_child` 不再保留独立 `subprocess.run` 实现。

- [x] **Step 1:** 依据各调用方/测试列出行为差异（stdout 返回 vs `__R__:` 解析；抛 `RuntimeError` vs 返回 `None`；超时/非零退出/缺目录处理），先补特征测试固定期望。
- [x] **Step 2:** 在 `market/akshare_executor.py` 提供统一入口与 JSON 解析封装；迁移 `ingest.py`、`backtest_data.py` 调用；删除重复实现。
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_akshare_safety.py tests/test_market.py tests/test_screener_ingest.py tests/test_screener_ingest_batch.py tests/test_screener_screening.py tests/test_screener_backtest_data.py -q`，期望全部通过。
- [x] **Step 4:** `git grep -n "subprocess.run" -- backend/market backend/screener` 确认 akshare 子进程执行只剩统一入口一处；对改动文件运行 ruff check + format --check。

> 执行记录：`market/akshare_executor.py::_run_subprocess` 是唯一子进程执行实现，`run_akshare`（stdout 或 None）与 `run_akshare_payload`（解析 `__R__:` JSON，失败抛 RuntimeError）共用；`AKSHARE_PROLOGUE` 迁至执行器，`screener/ingest.py` 以 `_AKSHARE_PROLOGUE` 别名兼容既有工具脚本；`ingest._run_child` 保留为委托统一入口的薄封装（工具脚本仍在用，无独立 subprocess 实现）；`backtest_data.py` 的指数/日线子进程改调 `run_akshare_payload` 与 `AKSHARE_PROLOGUE`，测试 monkeypatch 点同步到 `market.akshare_executor.run_akshare_payload`；新增 payload 解析/失败/未配置用例。

---

### Task 4: 数据管道顺序（日更 → freshness → 选股）

**Files:**
- Modify: `backend/core/market_sync.py`（`market_data_update` 完成后写入市场级 `data_freshness` 记录；失败/跳过分支分别记状态与错误信息，返回结构保持兼容或明确扩展）
- Modify: `backend/core/financial_sync.py`（`financial_data_update` 完成后写入财务级 `data_freshness` 记录；各数据族失败汇总为 error/stale）
- Modify: `backend/core/screener_schedule.py`（保留 `scheduled_screener_update` 可独立调用；确保可由统一管道在数据更新成功后触发）
- Modify: `backend/core/scheduler.py`（注册统一日更管道：行情日更 → 财务刷新 → 写 freshness → 选股；决定 `MARKET_DATA_SCHEDULE` / `FINANCIAL_DATA_SCHEDULE` / `SCREENER_SCHEDULE` 的兼容方式并更新注释）
- Modify: `backend/core/config.py`、`backend/.env.example`（如新增管道开关/默认值，经用户确认后同步）
- Modify: `backend/tests/test_market_sync.py`、`backend/tests/test_financial_sync.py`、`backend/tests/test_scheduler.py`（新增顺序与 freshness 断言）

**Interfaces:**
- Consumes: `market.service.shared.record_freshness` / `FreshnessService`、`core.screener_schedule.scheduled_screener_update`
- Produces: 一个按顺序执行的日更管道：`market_data_update()` → `financial_data_update()` → 记录 freshness（ok/error）→ `scheduled_screener_update()`；选股不再依赖独立 16:30 墙钟早于日更执行。

- [x] **Step 1:** 先与用户确认调度兼容策略：① 合并为单一 pipeline cron 任务（推荐，保留各子步骤函数与手动入口）；② 保留三个 cron 但将 screener 触发改为由日更完成后触发。把确认结果写入本计划。
- [x] **Step 2:** 实现 `data_freshness` 写入：明确市场级记录的 `ticker` / `data_type` 口径（如 `__MARKET__` + `prices` / `financials`），成功写 `ok` + `record_count`，失败写 `error` + `error_message`。
- [x] **Step 3:** 在 `core/scheduler.py` 接线顺序管道；保留 `run_job_now` / 手动触发能力；更新 `GET /api/v1/scheduler/status` 预期 job 列表与文档。
- [x] **Step 4:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_market_sync.py tests/test_financial_sync.py tests/test_scheduler.py tests/test_core.py -q`，期望全部通过（含新增顺序/freshness 用例）。
- [x] **Step 5:** 对改动文件运行 ruff check + format --check；确认 `.env.example` 与 `Settings` 一致。

> 执行记录（2026-12-23）：用户确认采用 ①（见计划顶部）。市场级 freshness 口径为 `ticker="__MARKET__"`，`data_type="prices"`（`market_data_update`）/`"financials"`（`financial_data_update`），常量 `MARKET_FRESHNESS_TICKER` 与 `error_message` 透传在 `market/service/shared.py`。行情日更：成功 `ok`+行数、`up_to_date` `ok`+0、`no_trading_date`/`empty_snapshot` `error`+原因、异常先落 `error` 再抛出。财务刷新：全 ok `ok`+总条数、任一数据族失败或报告期推算失败 `error`+失败摘要/已成功条数。新增 `core/data_pipeline.py::run_daily_pipeline`：行情日更 → 财务刷新 → 定时选股；行情异常/跳过时中止并抛错交调度审计（job_failed），财务单族失败已隔离不阻断选股。`core/scheduler.py` 只挂 `daily_pipeline`（`DAILY_PIPELINE_SCHEDULE`，默认工作日 18:00）与 `outcomes_backfill` 两个 cron；`core/config.py`/`.env.example` 用 `DAILY_PIPELINE_SCHEDULE` 替代原 `MARKET_DATA_SCHEDULE`/`FINANCIAL_DATA_SCHEDULE`/`SCREENER_SCHEDULE`；`api/app.py` 仍注册三个子步骤与 `daily_pipeline` 手动入口（`POST /api/v1/scheduler/run/{job_name}`）；`GET /screener/schedule` 的 `job` 指向 `daily_pipeline`、`schedule` 返回 `DAILY_PIPELINE_SCHEDULE`。验证：四文件定向 pytest 44 passed；`test_screener_api.py -k schedule` 3 passed；改动文件 ruff check + format --check 通过。

---

### Task 5: 文档同步与整批验证

**Files:**
- Modify: `README.md`、`USAGE.md`、`backend/README.md`、`docs/ARCHITECTURE.md`（指标注册表、akshare 执行器、调度管道与 freshness 说明同步；移除过时描述）
- Modify: `memory/ai-research-os-session.md`（快照更新：指标数、调度任务数、迁移 head、测试通过数）

- [x] **Step 1:** 按实际改动同步文档，通读检查 + grep 残留（旧执行器/旧调度顺序/指标数漂移）。
- [x] **Step 2:** 全量后端测试：`cd backend && .venv\Scripts\python -m pytest -q`，期望全部通过（历史 skipped 可保留）。
- [x] **Step 3:** 前端构建：`cd frontend && npm run build`，期望成功。
- [x] **Step 4:** 对全部改动后端文件运行 `ruff check` + `ruff format --check`；做最终 diff 自查。
- [x] **Step 5:** 汇报改动与验证结果；按项目规范拟提交信息给用户过目后提交（不推送）。

> 执行记录（2026-12-23）：文档已同步（指标注册表、统一 akshare 执行器、统一日更管道 `daily_pipeline` 与 `DAILY_PIPELINE_SCHEDULE` 替代关系、市场级 freshness 口径、2 个 cron job、测试数）；`git grep` 确认旧调度变量仅在「替代原…」说明处出现、无旧执行器/指标数漂移残留。全量后端 pytest 分块执行（单次超 600s 上限）：`test_screener_backtest_data.py` 33 passed（4:14）；分块一 21 文件 229 passed, 2 skipped（2:39）；分块二 20 文件 168 passed（5:16）；合计 **430 passed, 2 skipped**。另修复 `test_screener_presets_models.py::test_metric_def_insert_and_query` 残留 `test_metric_x` 污染 `metric_defs` 种子表的问题（新增的 `test_metric_defs_match_registry` 暴露，用例末尾删除该行）。前端 `npm run build` 成功（17.92s）。全部改动后端文件 ruff check + format --check 通过。Step 5 已提交 `简化第二批 :`（34 文件，+1614 / −706），未推送。

## 验证分层

- 代码：每 Task 定向 pytest + 最终全量 pytest + 前端 `npm run build` + 改动文件 ruff check/format。
- 语义不变：Task 1 前后内置指标/预设种子一致；Task 3 前后执行器行为特征测试一致；Task 4 新增顺序与 freshness 断言。
- 文档：通读检查 + grep 残留。
- 待确认项：Task 1 注册表对 `seeds.py` 的改造方式、Task 4 调度兼容策略（开工前确认）。
