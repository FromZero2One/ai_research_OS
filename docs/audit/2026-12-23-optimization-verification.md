# 优化项核实清单（2026-12-23）

> 来源：`docs/audit/2026-12-22-value-investing-architecture-review.md` §六（全仓可优化项）  
> 方法：对照当前代码库（`backend/`、`frontend/`、`docker/`）逐项核实，区分「仍未完成」、「文档与代码不符」、以及「S4 计划已覆盖」。  
> 产出给用户：供 S4 后续优化批次决定优先级与执行顺序。

---

## 一、仍未完成（建议按优先级处理）

### P0 — 安全与数据可信（建议优先）

| # | 优化项 | 代码证据 | 所属计划 |
|---|---|---|---|
| P0-1 | 价格口径未统一：`market/service/price_service.py` 补采仍用腾讯 `stock_zh_a_hist_tx`（无 `adjusted_close`/`outstanding_share`，`amount` 当 `volume`），与回测主口径（新浪 raw+hfq+流通股本）不一致 | `backend/market/service/price_service.py:70` `ak.stock_zh_a_hist_tx(...)` | S4 Task 2 |
| P0-2 | `market.stock_prices` 缺 `source` / `adj_type` 列，无法显式标记价格来源与复权口径 | `backend/market/models.py`（StockPrice 字段）中未见 `source`、`adj_type`；`price_staging.py` 仅在 `COPY_COLUMNS` 出现 | S4 Task 2 |
| P0-3 | `backend/main.py` 默认 host `0.0.0.0`，暴露面过大 | `backend/main.py:11` `host="0.0.0.0"` | S4 Task 4 |
| P0-4 | Docker Compose 端口发布到 `0.0.0.0`，未绑 `127.0.0.1`；镜像仍用 `pgvector/pgvector:pg16`（项目已无向量依赖） | `docker/docker-compose.yml:16` `5432:5432`、`:36` `6380:6379`、`:3` 镜像 | S4 Task 4 |
| P0-5 | `core/logging.py` 把 `sqlalchemy.engine` 降到 WARNING，导致 `DATABASE_ECHO=true` 失效；未显式配置 root logger | `backend/core/logging.py:46` | S4 Task 4 |
| P0-6 | 关闭流程 `shutdown(wait=False)` 不等待任务；`RedisCache.close()` 定义后无调用方 | `backend/core/scheduler.py:170`；`backend/core/adapters/cache.py:44-47` 仅定义无调用 | S4 Task 4 |

### P1 — 回测可信度与预设证据（S4 Task 1 已覆盖，待恢复）

| # | 优化项 | 代码证据 | 状态 |
|---|---|---|---|
| P1-1 | 回测需重跑 8 预设 × 3 窗口（tag `v8main`/`v8w2015`/`v8w2018`），并按 6 项验收门槛校验 | `backend/tools/verify_backtest_acceptance.py`（已新增，门槛 1–5 只读） | Step 1–2 完成，Step 3 因财务补拉 bug 已修复但回测未重跑（已记录进度） |
| P1-2 | 按 v8 结果重裁 `PRESET_EVIDENCE`、`is_active`、`SCREENER_SCHEDULE_PRESETS` | `backend/screener/seeds.py`、`backend/core/config.py` | Step 5，待 v8 报告出来后执行 |

### P2 — 架构与可维护性（S4 后建议）

| # | 优化项 | 代码证据 | 建议 |
|---|---|---|---|
| P2-1 | `run_screener` 巨型函数未拆分（约 250 行，承担触发→初筛→判定→报告全流程） | `backend/screener/service.py:474` 开始 | 建议拆分为更小函数，便于测试 |
| P2-2 | `build_report` 巨型函数未拆分（约 270 行，生成 Markdown 报告） | `backend/screener/report.py:152` 开始 | 建议拆分 |
| P2-3 | core 反向依赖 screener / market：`core/container.py`、`core/data_pipeline.py` 导入 market 层，违反 `market → screener` 单向依赖 | `backend/core/container.py:22,75`；`backend/core/data_pipeline.py:14` | 架构债，建议重构 |
| P2-4 | 行情快照双轨：`core.market_sync` 与 `market/service/price_service.py` 并存 | `backend/core/data_pipeline.py:14`、`backend/api/app.py:80`、`backend/tools/run_market_sync.py:5` | 建议统一取数入口 |
| P2-5 | `/runs` 固定 `limit(50)` 无分页；`get_run` 返回绝对 `report_path` | `backend/screener/routes/runs.py:165,213` | 建议加分页与前端友好路径 |
| P2-6 | `get_container` 用 `async for get_db()` 包装，异常回滚分支难触发 | `backend/core/database.py:60-68` | 建议直接 `Depends(get_db)` |

### P3 — 前端缺陷（S4 Task 3 已覆盖）

| # | 优化项 | 代码证据 | 状态 |
|---|---|---|---|
| P3-1 | `echarts` 全量引入（非按需） | `frontend/src/components/StockChart.vue:3` `import * as echarts from 'echarts'` | S4 Task 3 |
| P3-2 | `Market.vue` `operating_margin` 死卡片（后端不存在该指标） | `frontend/src/views/Market.vue:43` | S4 Task 3 |
| P3-3 | `api.ts` `headers` 可被 `...options` 覆盖；`useRunScreenerSchedule` 声明 `task_id/task_key`；未支持 `signal`/超时 | `frontend/src/stores/api.ts:33,193` | S4 Task 3 |
| P3-4 | 路由无 404 兜底/页面标题；`CommandPalette` 缺 dialog 语义/焦点陷阱；`index.html` 主题值未校验 | `frontend/src/router/index.ts`、`frontend/src/components/CommandPalette.vue`、`frontend/index.html` | S4 Task 3 |

### P4 — 运维与文档

| # | 优化项 | 代码证据 | 状态 |
|---|---|---|---|
| P4-1 | `start-dev.cmd` 不等 PG 健康检查、不提示/执行迁移；文档主推 Windows 一键启动但命令多为 Bash 写法 | `backend/start-dev.cmd` | S4 Task 4 |
| P4-2 | 备份恢复文档不可执行：`USAGE.md` 路径宿主机/容器不一致；`backup_db.ps1` 注释与 `.sql.gz` 不一致；`backup_pg.ps1` 硬编码 `E:\Project\ai_research_OS\backups` | `backend/tools/backup_db.ps1`、`backup_pg.ps1` | S4 Task 4 |
| P4-3 | `conftest.py` 创建无用的 `akshare` schema（测试库每次多建） | `backend/tests/conftest.py:79-85` | 建议清理 |
| P4-4 | `alembic/env.py` URL 含 `%` 可能触发 ConfigParser 插值错误；`config.py` 默认 `/home/wsm/...` | `backend/alembic/env.py`、`backend/core/config.py` | 建议修复 |
| P4-5 | 本机 `.env` 可能仍留 `LLM_PROVIDER/OPENAI_*/SECRET_KEY` 等旧变量（未入库，手工清理） | 环境变量，非代码 | 外置待办 |

---

## 二、文档与代码不符（无需按原文处理）

以下项在审计文档中列为「剩余」，但结合代码后发现描述不准确，不应按原文执行：

| # | 文档说法 | 代码实际 | 处理建议 |
|---|---|---|---|
| D1 | `presets.py` `include_inactive=True` 导致过滤分支不可达 | service 层 `list_presets(include_inactive=False)` 分支**可达**（`backend/screener/presets.py:23`）；只是路由默认 `True` | 仅路由默认可调，无需改 service |
| D2 | screener 越权写 market schema | `run_screener` 仅**读** market 财务，写入 screener 表；未发现越权写入 | 可忽略，或指已废弃路径 |
| D3 | `core/background.py`、`core/market_sync.py`、`market/service/freshness_service.py` 等是残留注释/死代码 | 它们是**活代码**：`core/data_pipeline.py`、`api/app.py:80`、`tools/run_market_sync.py` 仍在用 `core.market_sync`；`conftest.py:173` monkeypatch `core.background.spawn_bg`；`freshness_service` 被 container/routes 使用 | 不可删，如需清理须先确认调用方 |
| D4 | 死配置 `ConfigurationError`/`DocumentParsingError`/`AuthenticationError`/`AuthorizationError` 生产零引用 | `ConfigurationError`/`DocumentParsingError` 确实仅定义无引用（可删）；但 `AuthenticationError`/`AuthorizationError` 在 `api/app.py:35-36,161-169` 有 handler 引用，不可删 | 只删前两个 |
| D5 | `RedisCache` 大部分方法无调用方 | 入口 `create_cache()` 在 `backend/screener/screening.py:129-131` 被调用；具体方法调用方未全查，并非完全无用 | 需逐方法确认再删 |
| D6 | 前端 `StockSearch` 卸载未清防抖定时器 | `frontend/src/components/StockSearch.vue:46` 已有 `clearTimeout(debounceTimer)`，防抖清理已部分存在 | 文档过时，无需按原文处理 |
| D7 | `api.ts` ticker 未 `encodeURIComponent` | `frontend/src/stores/api.ts:113` `useStockSearch` 中已有 `encodeURIComponent(q)` | 部分已修，需确认其余调用处 |

---

## 三、S4 计划已覆盖但尚未完成（跟踪用）

| # | 优化项 | S4 步骤 | 当前状态 |
|---|---|---|---|
| S4-T1-1 | 数据基线预检（stock_prices/financial_metrics 等） | Step 1 | ✅ 已完成（2026-12-23） |
| S4-T1-2 | 补可审计字段 `candidate_count` + 验收脚本 | Step 2 | ✅ 已完成（73 passed，ruff 通过） |
| S4-T1-3 | 重跑 3 窗口回测（`--skip-financial`） | Step 3 | ⏸️ 已暂停，恢复步骤见计划文件 Step 3 |
| S4-T1-4 | 汇总与验收门槛 1–5 | Step 4 | ⏸️ 待 Step 3 完成 |
| S4-T1-5 | 证据重裁与 `is_active`/`SCREENER_SCHEDULE_PRESETS` | Step 5 | ⏸️ 待 v8 报告 |
| S4-T1-6 | 测试与文档更新 | Step 6–7 | ⏸️ 待 Step 5 |

---

## 四、建议执行顺序（S4 收尾后）

1. **先完成 S4 内未完成项**：恢复财务补拉（2025Q3/2026Q2）→ 重跑三个窗口回测 → 验收门槛 1–5 → 证据重裁 → Task 2 价格口径统一 → Task 3 前端 → Task 4 运维。
2. **接着处理 P2 架构债**：拆分 `run_screener`/`build_report`、统一行情取数入口、修正 core→screener 反向依赖。
3. **最后处理 P3/P4 零碎项**：清理 `conftest.py` 无用 schema、修复 `alembic.env.py` URL `%`、补足缺失测试（`_percentile`、`float_market_cap`、`RedisCache` 坏 JSON 等）。

---

> 提醒：历史提交中仍有外部 MySQL 旧密码需轮换，属外置待办，不在代码优化范围内。
