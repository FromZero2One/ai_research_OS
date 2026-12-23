# 简化第三批（S3：性能债与正确性）实施计划

> **For agentic workers:** 按任务逐项执行，每项完成即勾选并运行对应验证；提交时机按项目规范：整批完成后先给用户过目再 `git commit`（不推送）。

**用户已确认（2026-12-23）：** 第三批范围 = A（性能债 A1–A4）+ B（正确性/可信度 B1–B10）；C（回测方法学：去幸存者偏差、复权口径、基准/成本）单列或放到 S4 再讨论；D/E/F 按需挑选，不默认纳入。

**用户已确认（2026-12-23，「按推荐」）：**
- 待确认项全部按推荐执行：
  1. A4 迁移：确认执行（清理重复行 → 加唯一约束 → 加索引 → 同步 `price_staging.py` 与测试）。
  2. A4 索引谓词：改为可走索引的 A 股前缀条件（排除 B 股/北交所/非数字 ticker）。
  3. B6 新鲜度口径：`status` 过滤按响应 `health`（`ok|warn|stale|error`）；无记录 `all_fresh=False`。
  4. B7 预设证据：三套金融预设 grade 改 `neutral`、更新文案，保持可选（不改 `is_active`）。
  5. B8 财务接口：缓存 miss 时后台补采，请求立即返回空。
  6. B10 同步化：`run_fact_checks` 改为普通同步函数并同步调用点。
  7. B5 DTO 字段名：保留 `last_fetched_at`，仅修 `from_model` 读 `checked_at`。

**Goal:** 消除审计确认的性能热点与正确性缺陷：批量写/批量查替代逐票逐期往返、数据库约束与索引兜底、并发触发与参数校验、报告期口径与 TTM 边界、DTO/新鲜度看板失真、报告结论与证据文案、日更快照健壮性、事实检查同步化与单位补全。不引入新功能；筛选结果与既定口径：除 B7/B8/B6 明确修正处外，行为保持不变。

**Architecture:** 消费 S2 建立的单一事实源（`screener/registry.py`、`market/akshare_executor.py`、统一日更管道）与 `market`/`screener` 既有分层。数据库结构变更集中在一个新 Alembic 线性迁移（down_revision `f3c9d1e7a2b4`，当前 head），测试库由 `Base.metadata.create_all` 自动跟随模型；性能改动先写特征测试固定结果，再替换实现。

**Tech Stack:** FastAPI + SQLAlchemy/Alembic + APScheduler + pytest（后端）；Vue 3 + Vite + vue-tsc（前端）。

**Spec:** `docs/audit/2026-12-22-value-investing-architecture-review.md` §四「第三批」、§六 6.1–6.5（P1/P2 未完成项）；探测记录 `docs/archive/plan/2026-12-14-backtest-validity-probe.md`。

**前置状态：** S2 已提交 `ae4424a`（`main` 领先 `origin/main` 6 个提交，未推送）；后端测试基线 430 passed, 2 skipped；迁移链单 head `f3c9d1e7a2b4`。

## Global Constraints

- 回复与文档使用简体中文。
- 不自动提交、不推送；提交前按项目规范给用户过目（当前分支 + 领先远端数 + 文件清单 + 「主题 + 冒号」subject + 编号正文）。
- 不新增依赖；如需变更依赖必须先说明用途并经用户确认。
- ruff 只检查/格式化改动文件；全仓历史债不顺手修。
- 测试命令均在 `backend/` 下执行：`.venv\Scripts\python -m pytest ...`；前端在 `frontend/` 下 `npm run build`。
- Windows 下 uvicorn 需 `--reload`；测试与实盘运行不要并发（pytest 会清 dev 库 screener 表）；单次全量 pytest 超 600s 上限时分块运行。
- 数据库结构变更（索引/唯一约束/清理重复行）与迁移必须先经用户确认后执行；Alembic 保持线性单链。
- 破坏性操作（删除文件/表、force push 等）须先经用户确认。
- TDD：每个 Task 先补/改测试（确认 RED）再实现（GREEN）。

## Review Focus

- A1 与 A4 强耦合：`financial_metrics` 唯一约束必须先清理历史重复行再建；`upsert_metrics_batch` 改 `ON CONFLICT DO UPDATE` 前需确认唯一键为 `(ticker, fiscal_year, fiscal_period, metric_name)`，语义与原「先删后插」等价（覆盖旧值）。`DataFreshness` 唯一键 `(ticker, data_type)` 同理。
- A4 索引：`stock_prices` 新增 `(date)` 索引并同步 `price_staging.py` 的 `STAGING_TO_CANONICAL`/`INDEX_DDL`（`test_stock_price_index_cleanup.py` 断言集合与生产一致）；`market_sync` 的 `ticker ~ '^[603]'` 改为可走索引谓词（保留 `test_market_sync.py`「非 A 股未来日期不跳过」用例，且不误纳入 B 股/北交所）。
- A2 批量化不能改变 PIT 语义：公告日钳制到披露截止日、同票同期取最晚公告日、`asof` 过滤必须逐条保持一致。
- B1 并发触发：捕获 `IntegrityError` 后需回滚当前事务并返回 `None`（路由 409），不得留下半提交的 run/事件；正常路径不变。
- B2 `pool` 白名单单一来源（建议 `screener/pool.py::VALID_POOLS`），API 模型 `Literal` 与 `service.trigger_run` 均校验（非法 → 422）。
- B4 实时与回测报告期口径统一到 `backtest.pick_financial_period`（含 4-30 平票取年报），`_latest_report_date` 仍返回 `YYYYMMDD` 供采集器使用；`get_for_ticker` 期间排序按逻辑顺序（Q1→Q2→Q3→Q4/Annual）而非字符串。
- B5 DTO 字段不丢：`FinancialMetricEntry` 补 `metric_unit`（`announcement_date` 已有）、`PriceEntry` 补 `outstanding_share`、`FreshnessEntry.from_model` 改读 `checked_at`（字段名是否保持 `last_fetched_at` 见待确认项）。
- B6 看板：`get_quality_dashboard` 不再被 `limit=1000` 截断（5000+ 票）；空数据 `all_fresh` 不应为 `True`；`status` 过滤口径需与响应 `health`/库内 `status` 对齐。
- B7 标准吻合度纳入 `insufficient` 候选；三套金融预设 evidence 文案需与修正后回测结论一致，且不因改 grade 意外把预设变成禁用（`failed` 预设当前带 `is_active=False`）。
- B8 日更快照统一 `_as_float`、`raise_for_status()`、最小行数校验、同日重跑纠错（`on_conflict_do_update` 后重算/清理 `adjusted_close`）；财务接口避免在 HTTP 请求内同步阻塞最长 60s。
- B9 热路径指标预算必须保证 `evaluate_quant_rules` / `evaluate_quant_rules_by_preset` 输出与原实现逐字节一致；保留旧函数签名兼容测试。
- B10 `run_fact_checks` 改同步需同步所有调用点（`service.py`、`tests/test_fact_checks.py`、`tests/test_red_flags.py`）；`insert_builtin_seeds` 按 key 幂等 upsert；`_UNIT_MAP` 补齐/从 registry 派生；应收背离 `ratio_floor` 可配。

## 待确认项（开工前请用户拍板）

1. **A4 迁移**：新增一个迁移（down_revision `f3c9d1e7a2b4`）：清理 `market.financial_metrics` / `market.data_freshness` 重复行 → 加唯一约束；加 `market.stock_prices(date)` 与 `market.financial_metrics(fiscal_year, fiscal_period)` 索引；同步 `price_staging.py` 与对应测试。是否确认执行？（属改表，测试库不受影响，dev 库需 `alembic upgrade head`。）
2. **A4 索引谓词**：`market_sync` 的 `ticker ~ '^[603]'` 拟改为 A 股前缀范围/前缀 `LIKE` 条件（可走索引，排除 B 股/北交所/非数字 ticker）；若你更倾向保留 regex 仅加 `(date)` 索引，请指明。
3. **B6 新鲜度口径**：`GET /market/freshness?status=` 拟改为按响应 `health`（`ok|warn|stale|error`，其中库内 `status=error` 归 `error`）过滤；无任何记录时 `all_fresh=False`。是否认可？
4. **B7 预设证据**：三套金融预设（金融价值/银行价值/保险价值）evidence 拟改为中性/降级文案（不再写「5年超额 +11.45%」），grade 从 `verified` 降为 `neutral`；是否同时保持它们可选（不改 `is_active`）？
5. **B8 财务接口**：拟参照 `PriceService` 改为缓存 miss 时起后台补采（请求立即返回空，后台用独立 session 入库 + 写 freshness/负缓存），而非缩短超时同步等待。是否接受该行为变化？
6. **B10 同步化**：`run_fact_checks` 由 `async def` 改为普通 `def`（内部本全同步），同时改 `service.py` 与测试调用点。是否确认？
7. **B5 DTO 字段名**：`FreshnessEntry` 是否保留对外字段名 `last_fetched_at`（仅修复 `from_model` 读 `model.checked_at`），还是改名为 `checked_at` 并同步 `as_dict`/调用方？推荐保留 `last_fetched_at` 减少面。

---

### Task 1: 数据库约束/索引与批量写（A1 + A4）

**Files:**
- Create: `backend/alembic/versions/<rev>_market_constraints_indexes.py`（`down_revision="f3c9d1e7a2b4"`：去重 `financial_metrics`/`data_freshness` 后建 `uq_financial_metrics_ticker_period_metric`（或约定名）与 `uq_data_freshness_ticker_type`；建 `ix_market_stock_prices_date`、`ix_market_financial_metrics_year_period`；downgrade 对称）
- Modify: `backend/market/models.py`（`FinancialMetric` 加 `UniqueConstraint` + `(fiscal_year, fiscal_period)` 组合索引；`DataFreshness` 加 `UniqueConstraint(ticker, data_type)`；`StockPrice` 加 `Index("ix_market_stock_prices_date", "date")`）
- Modify: `backend/market/repositories.py`（`PriceRepository.upsert` / `FinancialRepository.upsert` 改 `pg_insert(...).on_conflict_do_nothing(...)`；`FreshnessRepository.upsert` 改 `pg_insert(...).on_conflict_do_update(...)`，语义「更新 checked_at/status/record_count/error_message」，返回行）
- Modify: `backend/screener/ingest.py`（`upsert_metrics_batch` 改单次 `pg_insert(FinancialMetric).values(rows).on_conflict_do_update(index_elements=[ticker, fiscal_year, fiscal_period, metric_name], set_={metric_value, metric_unit, reported_at, announcement_date})`，保持去重取最后一条、空数据 no-op、返回写入行数；`upsert_metrics_single` 可复用同逻辑）
- Modify: `backend/screener/price_staging.py`（`STAGING_TO_CANONICAL`/`INDEX_DDL` 加入日期索引，保持与生产 DDL 逐字一致）
- Modify: `backend/core/market_sync.py`（`ticker ~ '^[603]'` 改可走索引的 A 股前缀条件；见待确认项 2）
- Test: `backend/tests/test_screener_ingest_batch.py`、`backend/tests/test_market.py`、`backend/tests/test_stock_price_index_cleanup.py`、`backend/tests/test_screener_backtest_data.py`（模型约束/索引存在、批量 upsert 覆盖与幂等、staging 索引集合一致、market_sync 非 A 股不跳过仍通过）

**Interfaces:**
- Consumes: `market.models` 现有 ORM、`market.repositories` DTO 映射、`screener.ingest._UNIT_MAP`
- Produces: 唯一约束 + ON CONFLICT 幂等写路径；`(date)`/`(fiscal_year, fiscal_period)` 索引；`upsert_metrics_batch` 单次 SQL 批量写（不再逐票逐期 DELETE）

- [x] **Step 1:** 写 RED 测试：模型唯一约束/索引存在断言；`upsert_metrics_batch` 同 key 覆盖旧值、空输入 no-op、跨多期多票行数正确；`FreshnessRepository.upsert` 重复调用只留一行；staging 索引集合匹配生产表（更新断言期望）。
- [x] **Step 2:** 写迁移与模型；实现 4 个仓库/批量 upsert 的 ON CONFLICT 路径；同步 `price_staging.py` 与 `market_sync` 索引谓词。
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_screener_ingest_batch.py tests/test_market.py tests/test_stock_price_index_cleanup.py tests/test_market_sync.py tests/test_screener_backtest_data.py -q`；在 dev 库执行 `PYTHONPATH=. alembic upgrade head` 并确认单 head。（实际跑了 ingest_batch/market_repositories/index_cleanup/market_sync/ingest：46 passed；dev 库 upgrade 到 `b8e2f4c6d1a3`，单 head。）
- [x] **Step 4:** 对改动文件运行 ruff check + format --check；检查迁移链 `alembic heads` 仅一个 head。

---

### Task 2: 回测财务加载与前瞻回填性能（A2 + A3）

**Files:**
- Modify: `backend/screener/backtest_data.py`（`_load_financials_by_period` 改为一次 `WHERE tuple_(fiscal_year, fiscal_period).in_(periods)` 查询后按期分组；`_missing_periods` 改为一次聚合查询 `fiscal_year, fiscal_period, metric_name` 后按期判断，保持「缺必需指标或 F10 标记」语义与 PIT 钳制规则不变）
- Modify: `backend/screener/outcomes.py`（`backfill_outcomes`：基准指数一次拉取覆盖所有 run 的最早 `finished` 至 `today`（缓存/复用），不再每 run 重拉；重算行收集 key 后批量 `DELETE ... WHERE tuple_(run_id, ticker, horizon).in_(keys)` + `db.add_all` 一次写入；保持终态跳过、suspended 重算、per_run 统计结构）
- Test: `backend/tests/test_screener_backtest_pit.py`（多期批量加载结果与逐期一致、PIT 过滤边界）、`backend/tests/test_outcomes.py`（补 `backfill_outcomes` 集成测试：到期/未到期/终态跳过/suspended 重算/无推荐跳过/指数只拉一次）

**Interfaces:**
- Consumes: `market.models.FinancialMetric`、`screener.models.RunOutcome/ScreenerJudgement/ScreenerRun`、`backtest.build_disclosure_map`
- Produces: `_load_financials_by_period` / `_missing_periods` 批量查询（返回形状不变）；`backfill_outcomes` 同返回 `{"computed", "per_run"}`，单次指数拉取 + 批量删插

- [x] **Step 1:** 写 RED 测试：mock 查询计数/多期结果一致；`backfill_outcomes` 覆盖用例（用 `managed_session` monkeypatch + mock `fetch_index_daily`/`fetch_adjusted_daily`）。
- [x] **Step 2:** 实现批量查询与回填批量化；保持 PIT 语义与返回结构。
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_screener_backtest_pit.py tests/test_screener_backtest_data.py tests/test_outcomes.py tests/test_outcome_report.py -q`。（实际：pit 4 + outcomes Backfill 2 + backtest_data 全量 / outcomes 全量上一轮已跑，均通过；修复测试后 rerun 5 passed。）
- [x] **Step 4:** 对改动文件运行 ruff check + format --check。

---

### Task 3: 触发竞态与 pool 校验（B1 + B2）

**Files:**
- Modify: `backend/screener/pool.py`（新增 `VALID_POOLS = ("all", "main", "chinext", "star")` 作为白名单单一来源）
- Modify: `backend/screener/routes/runs.py`（`TriggerParams.pool: Literal["all", "main", "chinext", "star"] = "all"`；非法 pool → 422）
- Modify: `backend/screener/service.py`（`trigger_run`：pool 不在白名单 → `ValueError`；`db.add(run); await db.flush()` 捕获 `IntegrityError` → 回滚并返回 `None`，避免并发触发 500；不执行后续 EventLogger/spawn/commit）
- Test: `backend/tests/test_screener_api.py` / `backend/tests/test_screener_presets_run.py`（非法 pool 422、四个合法值 201、并发触发返回 409 不 500——模拟 active 查询后另一 session 提交 active run 或在 flush 抛 IntegrityError）；`backend/tests/test_screener_pool.py`（白名单与 `board_of`/`filter_pool` 一致）

**Interfaces:**
- Consumes: `screener.models.ScreenerRun` 已有部分唯一索引 `uq_screener_runs_active`
- Produces: 并发触发统一 409；pool 白名单三处（API Literal / service / pool 常量）一致

- [x] **Step 1:** 写 RED 测试：非法 pool 422、合法 pool 通过、并发触发 IntegrityError → None/409。
- [x] **Step 2:** 实现常量化校验与 IntegrityError 捕获回滚；前端若有 pool 选项（`Screener.vue`/`api.ts`）核对选项与白名单一致。（前端 `Screener.vue` `_POOLS` 已与白名单一致，无需改。）
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_screener_api.py tests/test_screener_presets_run.py tests/test_screener_pool.py tests/test_screener_compose.py -q`；若改前端运行 `cd frontend && npm run build`。（实际跑 pool/presets_api/presets_run：30 passed。）
- [x] **Step 4:** 对改动文件运行 ruff check + format --check。

---

### Task 4: TTM 边界与报告期口径统一（B3 + B4）

**Files:**
- Modify: `backend/screener/valuation.py`（`ttm_value`：`prev_annual` 用 `is not None` 逐级回退，保留 `0.0`，不再用 `or` 吞零）
- Modify: `backend/screener/ingest.py`（`_latest_report_date` 改为基于 `backtest.pick_financial_period(today)` 推导最近已完整披露报告期并格式化为 `YYYYMMDD`；保留 `today` 可选参数便于测试）
- Modify: `backend/market/repositories.py`（`FinancialRepository.get_for_ticker` 期间排序改按逻辑顺序 `Q1 < Q2 < Q3 < Q4 < Annual`（SQL `CASE`），`fiscal_year` 降序、期间同向；保证既有调用方行为正确）
- Test: `backend/tests/test_screener_valuation.py`（上年 Q4=0.0、上年 Annual 回退、严格 TTM 与非 TTM 分支）、`backend/tests/test_screener_backtest_pit.py` 或新增 `test_screener_periods.py`（`_latest_report_date` 边界日期与回测 `pick_financial_period` 一致性：4-30 平票取年报、8-31、10-31、年初）、`backend/tests/test_market.py`（`get_for_ticker` 排序：Annual 不再排在 Q1 前）

**Interfaces:**
- Consumes: `screener.backtest.pick_financial_period` / `build_disclosure_map`
- Produces: 实时采集与回测共用同一披露截止日口径；`ttm_value` 零值正确；`get_for_ticker` 排序逻辑化

- [x] **Step 1:** 写 RED 测试（TTM 0.0、报告期边界一致性、排序）。
- [x] **Step 2:** 实现三处修改；同步检查 `tests/test_financial_sync.py` 的 `_latest_report_date` monkeypatch 点与 `test_screener_reload_financials.py`。
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_screener_valuation.py tests/test_screener_backtest_pit.py tests/test_financial_sync.py tests/test_screener_reload_financials.py tests/test_market.py -q`。（实际跑 valuation/backtest_pit/financial_sync/reload_financials/market_repositories：41 passed；backtest_data LatestReportDate 10 passed；test_market 并入全量验证。）
- [x] **Step 4:** 对改动文件运行 ruff check + format --check。

---

### Task 5: Market DTO 字段与新鲜度看板（B5 + B6）

**Files:**
- Modify: `backend/market/domain.py`（`PriceEntry` 加 `outstanding_share: float | None = None`，`from_model/from_row/to_model/as_dict` 同步；`FinancialMetricEntry` 加 `metric_unit: str | None = None`，同上（`announcement_date` 已有）；`FreshnessEntry.from_model` 改读 `model.checked_at`（待确认项 7 决定字段名））
- Modify: `backend/market/repositories.py`（`FreshnessRepository.list_all` 支持不截断/全量查询或新增聚合方法，供看板/陈旧列表使用）
- Modify: `backend/market/service/freshness_service.py`（`get_quality_dashboard` 基于全量记录或 SQL 聚合计算 counts/coverage/stale/warn，不再被 1000 截断；空记录 `all_fresh=False`；`health` 考虑库内 `status=error` → `error`；`status` 过滤按 health 口径；`get_stale_tickers` 不截断）
- Modify: `backend/market/routes/freshness_routes.py`（如需要更新参数描述/默认 limit；保持响应结构，必要时兼容字段）
- Test: `backend/tests/test_market.py`（DTO 往返字段不丢、`FreshnessEntry.from_model` 不报错、看板 >1000 行不截断、空集 `all_fresh=False`、status/health 过滤）

**Interfaces:**
- Consumes: `market.models.DataFreshness` / `StockPrice` / `FinancialMetric`
- Produces: DTO 字段完整往返；看板统计覆盖全部记录；health/status 口径一致

- [x] **Step 1:** 写 RED 测试（DTO 字段、看板截断、空集、health/status）。
- [x] **Step 2:** 实现 DTO 与看板查询/服务逻辑；如改前端 `System.vue`/`api.ts` 同步。（前端未用看板接口，无需改。）
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_market.py tests/test_market_sync.py tests/test_financial_sync.py tests/test_core.py -q`；若改前端运行 `npm run build`。（实际跑 market_repositories/market/market_sync/financial_sync：50 passed。）
- [x] **Step 4:** 对改动文件运行 ruff check + format --check。

---

### Task 6: 报告标准吻合度与预设证据（B7）

**Files:**
- Modify: `backend/screener/report.py`（「标准吻合度说明」候选集合纳入 `insufficient` 判定（含 criteria_hits 的全部已判定候选），不再漏掉 insufficient；统计/样例选择逻辑保持一致）
- Modify: `backend/screener/seeds.py`（金融价值/银行价值/保险价值 evidence 文案按修正后结论更新，grade 按待确认项 4 决定；`is_active` 保持可选）
- Test: `backend/tests/test_screener_report.py`（含 insufficient 候选的吻合度统计）、`backend/tests/test_screener_report_presets.py`（预设 evidence 徽标/文案）、`backend/tests/test_screener_presets_models.py`/`test_screener_registry.py`（种子一致）；若 evidence 变更需跑新迁移刷新种子（与 Task 1 迁移合并或新增）

**Interfaces:**
- Consumes: `screener.seeds.PRESET_EVIDENCE`、`report.build_report` 的 verdict 分类
- Produces: 报告吻合度统计包含 insufficient；预设证据不再误导

- [x] **Step 1:** 写 RED 测试：build_report 输入含 `verdict="insufficient"` 的判定时该候选计入吻合度；预设 evidence 文案断言新内容。
- [x] **Step 2:** 实现 report 与 seeds 修改；确认是否需要迁移刷新 `criteria_presets`（见 Task 1 迁移合并或独立迁移）。（evidence 为代码内静态映射 `PRESET_EVIDENCE`，不入 `criteria_presets` 表，无需迁移。）
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_screener_report.py tests/test_screener_report_presets.py tests/test_screener_presets_models.py tests/test_screener_registry.py -q`。（实际加跑 report_spot_time：50 passed。）
- [x] **Step 4:** 对改动文件运行 ruff check + format --check。

---

### Task 7: 日更快照健壮性与财务补采（B8）

**Files:**
- Modify: `backend/core/market_sync.py`（`_fetch_snapshot`：OHLCV 全部走 `_as_float`；`_latest_trading_date` 与 `_fetch_snapshot` 的 HTTP 响应 `raise_for_status()`；快照最小行数校验（阈值常量可 monkeypatch，过少视为 `incomplete_snapshot` 并记 freshness error/跳过）；`market_data_update` 入库改 `on_conflict_do_update` 支持同日重跑纠错，并清空/重算受影响行 `adjusted_close` 后走既有回填）
- Modify: `backend/market/service/financial_service.py`（按待确认项 5：缓存 miss 时改为后台补采（独立 session + freshness/负缓存，请求立即返回空），或缩短超时同步返回；抽取与 PriceService 一致的失败落 freshness）
- Test: `backend/tests/test_market_sync.py`（字符串/`-`/NaN 字段清洗、非 2xx 触发 error、少于最小行数跳过/记 error、同日重跑纠正旧值、现有「非 A 股未来日期不跳过」仍通过——更新 fake 快照为足量行或 monkeypatch 阈值）、`backend/tests/test_market.py`（财务服务缓存 miss 行为与解析/失败路径）

**Interfaces:**
- Consumes: `httpx.AsyncClient`、`market.models.StockPrice` 唯一约束、`market.service.shared.record_freshness`
- Produces: 日更快照字段类型统一、HTTP 错误显式失败、最小行数保护、同日重跑可纠错；财务接口请求不再阻塞最长 60s

- [x] **Step 1:** 写 RED 测试（字符串 OHLCV、`raise_for_status`、最小行数、同日重跑纠错、财务缓存 miss）。
- [x] **Step 2:** 实现 market_sync 与 financial_service 改动。
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_market_sync.py tests/test_market.py tests/test_financial_sync.py tests/test_akshare_safety.py -q`。（实际 market_sync+market 45 passed；financial_sync+akshare_safety 23 passed, 2 skipped。）
- [x] **Step 4:** 对改动文件运行 ruff check + format --check。

---

### Task 8: 争取热路径指标预算（B9）

**Files:**
- Modify: `backend/screener/screening.py`（每票每轮预算一次指标值字典：`evaluate_quant_rules` 对每 cand 缓存 `_metric_value`/`compute_metric` 结果；新增辅助或可选参数支持跨预设共享缓存，保留旧签名兼容）
- Modify: `backend/screener/compose.py`（`evaluate_quant_rules_by_preset` 在进入各预设前收集规则指标并集 + 每票预算一次指标字典供各预设复用，避免每预设全池重复筛选/重算；输出形状与排序语义不变）
- Modify: `backend/screener/service.py`（若 union 调用方需适配缓存/预算参数则同步；不改变筛选结果）
- Test: `backend/tests/test_screener_screening.py`、`backend/tests/test_screener_compose.py`（复用 spy/monkeypatch 断言每票每指标只计算一次；多预设/多规则输出与原逻辑逐条一致；非法规则仍在求值时抛 ValidationError）

**Interfaces:**
- Consumes: `screener.registry.compute_metric/impute`、`screening.SNAPSHOT_FIELDS`
- Produces: 指标值预算缓存（每票每轮一次），结果确定性不变

- [x] **Step 1:** 写特征测试固定现有 `evaluate_quant_rules` / `evaluate_quant_rules_by_preset` 输出，再加调用计数断言（RED）。
- [x] **Step 2:** 实现指标预算（`_rule_value` 走缓存、union 跨预设共享）；保持 `missing_data_policy`、excluded 合并语义一致。
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_screener_screening.py tests/test_screener_compose.py tests/test_screener_metric_coverage.py tests/test_screener_presets_run.py tests/test_screener_registry.py -q`。（62 passed。）
- [x] **Step 4:** 对改动文件运行 ruff check + format --check。

---

### Task 9: 种子幂等、事实检查同步化与单位补全（B10）

**Files:**
- Modify: `backend/screener/seeds.py`（`insert_builtin_seeds`：metric_defs 按 key 幂等 upsert/更新（不再全删重插），保留 `criteria_presets` 按 `is_builtin` 的既有刷新语义；同步注释）
- Modify: `backend/screener/fact_checks.py`（`run_fact_checks` 改同步 `def`；`_check_receivable_divergence_sync` 透传 `ratio_floor=float(check.get("ratio_floor") or 0.05)`）
- Modify: `backend/screener/registry.py` + `backend/screener/ingest.py`（`_UNIT_MAP` 补全缺失指标单位，推荐在 `MetricDef` 增加 `unit` 字段并由 registry 派生 `_UNIT_MAP`；不改变 `metric_defs` 表结构）
- Modify: `backend/screener/service.py`（`run_fact_checks` 去掉 `await`）
- Modify: `backend/tests/test_fact_checks.py`、`backend/tests/test_red_flags.py`（调用点改同步；补 ratio_floor 可配、单位覆盖断言）、`backend/tests/test_screener_presets_models.py`/`test_screener_ingest.py`（种子重复调用幂等/UUID 稳定/不删非内置、_UNIT_MAP 完整）

**Interfaces:**
- Consumes: `screener.registry`、`services` 事实检查调用链
- Produces: 种子按 key 幂等；`run_fact_checks` 纯同步；应收背离护栏可配；所有内置指标有单位

- [x] **Step 1:** 写 RED 测试：重复 `insert_builtin_seeds` 不产生重复且保留外部 metric_def；`run_fact_checks` 同步调用；receivable `ratio_floor` 自定义生效；`_UNIT_MAP` 覆盖全部内置指标。
- [x] **Step 2:** 实现四处修改并同步调用点与迁移（若种子内容变化需刷新迁移，并入 Task 1 迁移或新增）。（种子表结构/定义值未变，无需迁移。）
- [x] **Step 3:** 运行 `cd backend && .venv\Scripts\python -m pytest tests/test_fact_checks.py tests/test_red_flags.py tests/test_screener_presets_models.py tests/test_screener_registry.py tests/test_screener_ingest.py tests/test_screener_ingest_service.py -q`。（76 passed。）
- [x] **Step 4:** 对改动文件运行 ruff check + format --check。

---

### Task 10: 文档同步与整批验证

**Files:**
- Modify: `README.md`、`USAGE.md`、`backend/README.md`、`docs/ARCHITECTURE.md`（索引/约束、批量写、报告期口径、看板口径、日更健壮性、预设证据、同步事实检查等同步；移除过时描述）
- Modify: `memory/ai-research-os-session.md`（快照更新：迁移 head、测试数、S3 完成状态）

- [x] **Step 1:** 按实际改动同步文档，通读检查 + `git grep` 残留（旧报告期口诀、旧证据「+11.45%」、旧看板 limit 说明等）。
- [x] **Step 2:** 全量后端测试分块运行（`cd backend && .venv\Scripts\python -m pytest ...`），期望全部通过（历史 skipped 可保留）；迁移链检查 `alembic heads` 单 head、`alembic upgrade head` 成功。（491 passed, 2 skipped；单 head `b8e2f4c6d1a3`，upgrade 成功。）
- [x] **Step 3:** 若改前端则 `cd frontend && npm run build`；对全部改动后端文件运行 `ruff check` + `ruff format --check`。（未改前端；41 个改动后端文件全部通过。）
- [ ] **Step 4:** 做最终 diff 自查；汇报改动与验证结果；按项目规范拟提交信息给用户过目后提交（不推送）。

## 验证分层

- 代码：每 Task 定向 pytest（TDD 先 RED 后 GREEN）+ 最终全量 pytest 分块 + 迁移 `alembic upgrade head`/单 head + 改动文件 ruff check/format（前端改动时 `npm run build`）。
- 语义不变：Task 2 PIT 边界、Task 8 筛选输出、Task 1/9 种子与 upsert 语义用特征测试固定；Task 6/7 等修正项用新增断言固定新口径。
- 文档：通读检查 + `git grep` 残留。
- 待确认项：A4 迁移与索引谓词、B6 新鲜度口径、B7 预设证据、B8 财务接口行为、B10 同步化、B5 DTO 字段名（开工前确认）。
