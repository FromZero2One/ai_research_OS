# 架构简化与优化方案（2026-12-24）

> 本文档整理自 2026-12-24 架构审视结论，作为本轮「功能清理 / 结构简化」工作底稿。
> **约定**：本阶段用户明确「测试与回测暂时不做」，因此本轮优先完成功能与结构改动，验证以通读、grep、定向构建/静态检查为主；测试与三窗口回测待后续恢复。
> 工作区状态：WP-D 改动（`registry.py` / `valuation.py` / `ingest.py` / `seeds.py` / `service.py` / `backtest_data.py` / `run_backtest_queue.py` / 测试 / 迁移 `c4f7a2d9e1b6`）尚未提交，`v8main` 报告处于新旧混合状态，不能用于证据重裁。

---

## 一、背景与目标

项目当前核心能力为 **Market（行情与财务数据）** + **Screener（确定性选股）** + 轻量运维调度，前端 3 个页面（选股 / 行情 / 系统）。

主要问题不是代码量，而是：

1. **同一能力存在多条并行实现**（价格采集至少 5 条路径）；
2. **前后端存在重复链路**（Market 自动补采、System 多次健康检查）；
3. **历史遗留模型与概念未清理**（零 LLM 后仍保留深判字段/状态，退役的大宗 API 未收敛）；
4. **分层边界漂移**（`core` 反向依赖 `market` 与 `screener`，编排逻辑放在基础设施层）；
5. **运维/配置/安全边界不完整**（health 恒 ok、调度阻塞、备份文档与脚本不一致等）。

**目标**：在不扩页面、不改核心选股逻辑的前提下，收敛入口、删除重复与历史包袱、明确模块边界，让「一层只做一件事，同一能力只有一个入口」。

**非目标 / 边界**：
- 不新增依赖（Element Plus 按需引入需另行确认）。
- 不做产品方法论改造（S5 的历史估值分位、报告备忘录、预设收敛等另行排期）。
- 不顺手全仓修 ruff 历史债；只对改动文件运行 ruff。
- 本轮不跑测试与回测；改动后是否补测试由用户后续确认。

---

## 二、目标架构

```
前端（保持 3 个页面）
  Screener（选股 + 报告）   Market（行情 + 财务）   System（状态）
        │  api.ts（/api/v1）
        ▼
API 层（FastAPI routes / 请求校验 / 错误映射）
        │
应用编排层（建议新增）：定时管道 + 手动触发 + 任务状态
        │
领域模块（依赖只向上）
  market   → 行情/财务数据唯一入口（采集、入库、查询、freshness）
  screener → 指标注册表 + 估值/质量计算 + 选股 + 报告 + 前瞻跟踪
        │
基础设施 core：数据库 / 配置 / 日志 / 异常 / akshare 执行器 / 调度器
CLI tools：只保留运维必需脚本
```

**设计原则（deep module / 删除测试）**：
- 一个能力只保留一个对外入口；删掉模块后复杂度若随之消失，说明此前是透传层。
- 只有一个实现的协议层属于假想接缝，不保留两套并存方式。
- 接口尽量小、参数尽量少，把复杂度藏进实现内部。

---

## 三、简化 / 删除清单（按收益与风险排序）

### 1. 价格采集与口径合并（最高收益，P0）

**现状（多轨并行）**：
- `backend/core/market_sync.py`（约 345 行）：日更快照补采，写市场级 freshness。
- `backend/market/service/price_service.py`（约 216 行）：实时补采仍用腾讯 `stock_zh_a_hist_tx`（`price_service.py:70`），不复权、无 `adjusted_close`/`outstanding_share`，`amount` 当 `volume`；缓存未命中时后台补采（`price_service.py:118`）。
- `backend/screener/backtest_data.py`（约 763 行）：新浪日线 raw+hfq+流通股本、外部 MySQL 历史拉取、财务按期补拉与 TTM 切片。
- `backend/screener/price_staging.py`（约 568 行）：批量导入/重建价表。
- `backend/tools/`：`rebuild_price_table.py`、`pull_daily_sina.py`、`parallel_daily_pull.py`、`pull_daily_verbose.py`、`ingest_main_board_batch.py` 等脚本。
- `market.stock_prices` 缺 `source` / `adj_type` 显式标记列。

**动作**：
- [ ] 在 `market` 下收敛为**单一价格采集模块**，对外暴露少量接口（查价、补单票、批量同步），内部隐藏新浪/akshare/重试/清洗细节。
- [ ] 统一口径为「新浪 raw（不复权）+ hfq 因子（乘法后复权）+ 流通股本」；`price_service` 实时补采切到同一实现。
- [ ] 视确认结果删除旧外部 MySQL 链路：`BACKTEST_MYSQL_URL`、`pymysql`、`fetch_daily_from_mysql` 及其依赖脚本/探针（历史价表已由新浪重建）。
- [ ] `price_staging.py` 若仅服务于一次性重建，合并进批量同步入口，不再单独维护。
- [ ] 增加 `market.stock_prices.source` / `adj_type`（如需迁移，先经用户确认；`down_revision` 接当前 head `c4f7a2d9e1b6`，保持单 head）。
- [ ] 保留 `screener/backtest_data.py` 中纯财务 PIT/TTM 切片与回测数据准备职责，价格部分改为调用 `market` 共享模块（保持 `market → screener` 依赖方向）。

**风险**：价格口径影响实时行情、选股市值与回测/前瞻跟踪；改动后需复核 `run_outcomes` 与 `backtest_data` 的基准/复权语义。

---

### 2. 前端精简与缺陷修复（P1）

| # | 项目 | 现状证据 | 动作 |
|---|---|---|---|
| FE1 | Market 自动补采重复 | 后端 `GET /prices/{ticker}` 已后台补采（`price_service.py:118`）；前端 `Market.vue:11,23-27` 又自动 `POST /ingest`，并用 `autoIngested` 防重复且失败后本次会话不再重试 | 删除自动调用与 `autoIngested` / `useIngestPrices` 自动链；保留显式「刷新/补采」按钮（可重试、有错误提示） |
| FE2 | System 页重复请求与失败态 | `System.vue:5-11` 同时用 `useSchedulerStatus()` 与 `useHealth('/scheduler/status')`、`useHealth('/screener/schedule')`；失败仍显示「已停止」；`:span="6"` 留白 | 后端新增单一聚合端点（如 `GET /api/v1/system/status`：调度 + 数据新鲜度 + 选股调度），前端只请求一次；删除 `useHealth` 拼接用法 |
| FE3 | 深判遗留概念 | `ScreenerJudgement` 仍有 `confidence`（恒 None）、状态 `judging`（历史阶段）、前端 `Screener.vue:168,178` 仍展示「深判」标签 | 模型/接口/前端统一收敛为「候选结果」：`verdict` + `criteria_hits` + `snapshot`；去掉 `confidence`、`judging` |
| FE4 | `Screener.vue` 过大 | 457 行，触发/列表/明细/报告混在一个文件 | 拆为触发面板 / 运行列表 / 运行明细（报告+候选表）子组件，行为不变 |
| FE5 | `CommandPalette` 性价比低 | 仅 3 个路由配 147 行全局命令面板，仍缺 dialog 语义/焦点陷阱；`CommandPalette.vue:46-52` | **待确认**：倾向删除，导航放 Sidebar/顶部；若强依赖键盘跳转则保留并修无障碍 |
| FE6 | 图表/展示缺陷 | `StockChart.vue:68` 成交量颜色用倒序前 `props.prices[i]`；`FinancialBars.vue:16,32` label 无年份、`metric_value` null 未处理、负值宽度为负、A 股「元」显示 `$B` | 按项修复；`Market.vue:43` 的 `operating_margin` 死卡片删除 |
| FE7 | `api.ts` 类型与请求细节 | `api.ts:31-34` `headers` 被 `...options` 覆盖；`:193` `useRunScreenerSchedule` 声明 `task_id/task_key`（需核对后端实际返回）；缺 `AbortSignal`/超时；`ScreenerJudgement` 缺 `recommend` | 与后端返回对齐，修正类型与合并顺序，补取消/超时 |
| FE8 | 路由/无障碍/主题 | `router/index.ts` 无 404 兜底与页面标题；`index.html:9` 主题值未校验 | 补 404 路由、`afterEach` 标题、主题白名单校验 |
| FE9 | 按需打包 | `StockChart.vue:3` `import * as echarts from 'echarts'` 全量引入 | echarts 按需引入（零新依赖）；Element Plus 按需引入需新增依赖，**待确认** |
| FE10 | 前端 README 过时 | 仍有 `src/types/`、`npm run gen`、`vue-echarts` 等旧描述 | 同步现有结构与命令 |

> 已核实无需处理：`StockSearch.vue:46` 已有 `clearTimeout`；`api.ts:113` 搜索已 `encodeURIComponent`；其余 ticker 拼接处逐处检查后再定。

---

### 3. 后端模型与编排层清理（P1/P2）

**3.1 `core` 去业务化**
- 现状：`core/market_sync.py`、`core/financial_sync.py`、`core/screener_schedule.py`、`core/data_pipeline.py` 同时导入 `market` 与 `screener`，破坏单向依赖。
- 动作：将上述编排模块移到应用编排层（建议新建 `backend/pipeline/`，或 `backend/jobs/`）；`core/` 只保留数据库、配置、日志、异常、akshare 执行器、APScheduler 封装。
- [ ] 迁移模块并更新 `api/app.py` 注册与工具引用，保留原函数名与行为。

**3.2 DI / 协议层二选一**
- 现状：`core/interfaces.py`（Protocol）+ `core/container.py` 懒加载容器，每个服务只有一个实现；路由中 `market/*`、`screener/runs.py` 用 `Depends(get_container)`，其他路由又直接用 `get_db`。
- 动作：建议**去掉 `Protocol`**（单实现假想接缝），保留容器并统一路由服务获取方式；或直接删容器改依赖具体服务函数。不要两套并存。

**3.3 数据模型历史包袱**
- `ScreenerRun`：`mode` 实际固定 `presets`、`combine_mode` 固定 `union`、`pool_override` 与 `rules` 旧字段可收敛（保留兼容读或迁移）。
- `ScreenerJudgement`：删 `confidence`，`judging` 状态退役（与 FE3 同步；数据库保留迁移，不回写历史报告）。
- `outcomes`：目前仅报告命中率段落 + 定时回填，无独立页面/API；保留后台定时但不再扩张；`verify_outcomes_e2e.py` 可归档。

**3.4 API 面收敛**
- `market/routes/freshness_routes.py` 的 5 个端点（`/freshness`、`/freshness/stats`、`/freshness/stale`、`/freshness/dashboard`、`/freshness/{ticker}`）前端未使用；建议只保留 1 个摘要端点供 System 聚合使用，其余删除或仅留服务层。
- `screener/routes/presets.py:36` 默认 `include_inactive=True` 使 service 过滤分支不可达；按产品语义修正默认值或删无效分支。
- 保留：`/screener/metrics`、`/screener/presets`、`/screener/data-quality`、运行/报告/调度端点（前端有实际调用）。

---

### 4. 运维 / 配置 / 安全可靠性（P1）

| # | 项目 | 证据 | 动作 |
|---|---|---|---|
| OPS1 | 默认绑定不安全 | `backend/main.py:11` `host="0.0.0.0"`；`docker/docker-compose.yml:16,36` 端口发布到 `0.0.0.0` | 默认改 `127.0.0.1`；compose 绑 `127.0.0.1:5432:5432`、`127.0.0.1:6380:6379`；镜像暂不换（注释说明） |
| OPS2 | 手动调度阻塞/绕过并发保护 | `scheduler_routes.py:21` 直接 `await run_job_now`；`scheduler.py:138-151` 未设 `misfire_grace_time` | 手动触发改后台任务并共享并发保护；`add_job` 补 `misfire_grace_time` |
| OPS3 | 优雅关闭缺失 | `scheduler.py:170` `shutdown(wait=False)`；`core/adapters/cache.py:44` `close()` 无调用方 | 关闭时合理 `wait` 并释放 Redis 客户端 |
| OPS4 | 可观测性不足 | `api/app.py:64-66` DB 失败仅 warning 仍启动；`:202-209` `/health` 恒 `ok`；`:127-129` 请求日志无状态码/耗时；无通用 500 handler | `/health` 检查 DB；通用结构化 500；请求日志加状态码/耗时 |
| OPS5 | 日志配置 | `core/logging.py:46` 强制 `sqlalchemy.engine` WARNING，令 `DATABASE_ECHO=true` 失效；未显式配置 root logger | 仅在关闭 echo 时压制；显式配置 root logger |
| OPS6 | 备份文档与脚本不一致 | `backup_db.ps1:9` 注释写 `.sql` 实为 `.sql.gz`；`backup_pg.ps1:29` 硬编码 `E:\Project\ai_research_OS\backups`；`USAGE.md:152-155` 恢复路径宿主机/容器混用 | 备份目录参数化/相对路径；注释与文档统一可执行命令 |
| OPS7 | `start-dev.cmd` 缺健康等待/迁移提示 | `start-dev.cmd:5-8` 直接 `up -d` 后启动后端 | 等 PG 健康检查、提示/执行 `alembic upgrade head` |
| OPS8 | 配置小坑 | `core/config.py:12` `env_file=".env"` 相对 CWD、`:35` 默认 `/home/wsm/...`；`alembic/env.py` URL 含 `%` 插值风险 | 固定 `.env` 相对文件路径、清理硬编码路径、URL `%` 转义 |

---

### 5. 工具目录与死代码清理（P2）

- **`backend/tools/` 只保留运维必需**：
  - 保留：`backfill_financial_history.py`、`backfill_red_flag_data.py`、价格同步/重建合并后的入口、`run_backtest_queue.py` + `summarize_backtest.py` + `verify_backtest_acceptance.py`、`backup_*.ps1`、`reset_stuck_runs.py`、`_db.py`。
  - 归档/删除：`probe_*.py`（结论已留档）、`pull_daily_sina.py`、`parallel_daily_pull.py`、`pull_daily_verbose.py`、`ingest_main_board_batch.py`、`verify_outcomes_e2e.py`、`show_run.py` 等（删除前先确认无引用，归档放 `tools/archive/`）。
- **死代码/残留**：
  - `core/exceptions.py` 的 `ConfigurationError`、`DocumentParsingError` 生产零引用可删（`AuthenticationError`/`AuthorizationError` 在 `api/app.py` 有 handler，保留）。
  - `tests/conftest.py:83` 无用 `akshare` schema 创建；`tests/test_screener_api.py:191` `"knowledge" not in data` 守卫；`tools/run_market_sync.py` 未做 `sys.path` 处理。
  - `show_run.py` 硬编码 run_id 并打印已退役 `confidence`（随工具归档一并处理）。

---

## 四、优化但不删除（结构性改进）

| 模块 | 建议 |
|---|---|
| `screener/service.py`（675 行，`run_screener:489` 约 300 行） | 拆为「加载数据 → 规则初筛 → 事实检查 → 落库 → 报告」五段函数，对外接口不变 |
| `screener/report.py`（403 行，`build_report:152` 约 315 行） | 按章节拆小函数，输出格式与测试断言保持不变 |
| `tools/run_backtest_queue.py`（679 行） | 拆为「数据预取 / 组合回测核心 / CLI」；支持单命令多窗口（回测暂停期间可延后） |
| `screener/backtest_data.py`（763 行） | 价格适配部分移入 `market`，保留 PIT 切片与财务补拉 |
| `core/scheduler.py` | 手动触发非阻塞、并发保护、misfire、优雅关闭（见 OPS2/OPS3） |
| `screener/routes/runs.py` | `/runs` 固定 `limit(50)` 无分页、`get_run` 返回绝对 `report_path`；后续加 limit/offset 与相对路径 |
| `core/database.py:60` | `get_container` 用 `async for get_db()` 包装导致异常回滚分支难触发，建议直接 `Depends(get_db)` 或明确容器事务语义 |

---

## 五、明确保留（不建议删）

- `screener/registry.py` 指标注册表：已是单一事实源，继续作为中心。
- `screener/valuation.py`、`fact_checks.py`、`periods.py`、`screener/backtest.py`：边界清楚。
- 8 套内置预设：属于数据配置而非代码复杂度（银行/保险有专属指标）；是否收敛为 4 类风格属于产品决策（S5），本轮不动。
- Alembic 迁移链、Docker 依赖：保留，不 squash。
- `screener/report.py` 报告能力：核心产出，只拆内部不改能力。
- 历史报告文件（v6/v7/v8 系列）：保留为基线，不覆盖/不删除。

---

## 六、实施阶段与步骤

> 说明：测试与回测暂停期间，每步验证方式为「改动文件 ruff check + format（Python）/ `npm run build`（前端）/ 通读 + grep」；不运行 pytest、不运行回测三窗口。

### Phase 1：数据与价格入口（P0）
- [ ] Step 1.1 只读盘点 `price_service`、`market_sync`、`price_staging`、`backtest_data`、相关 tools 的调用链，确认可复用边界与旧 MySQL 去留。
- [ ] Step 1.2 设计并实现 `market` 下统一价格采集模块（新浪 raw+hfq+流通股本；对外小接口）。
- [ ] Step 1.3 `price_service` 切换到统一模块；如需 `source`/`adj_type` 列先确认再写迁移并 `alembic upgrade head` 确认单 head（当前 head `c4f7a2d9e1b6`）。
- [ ] Step 1.4 前端 Market 删除自动补采重复链，保留显式刷新按钮与错误重试。
- [ ] Step 1.5 尝试确认 `BACKTEST_MYSQL_URL` 去留；如删除，同步 `config.py` / `.env.example` / `pyproject.toml` / tools。

### Phase 2：前端精简与缺陷修复（P1）
- [ ] Step 2.1 逐项确认 §3.2 表格缺陷位置与后端字段（尤其 `useRunScreenerSchedule` 返回结构）。
- [ ] Step 2.2 新增后端聚合状态端点（System 页一次请求）；前端 System 切到聚合端点并修失败态/布局。
- [ ] Step 2.3 修 `StockChart` 成交量颜色、`FinancialBars` label/null/负值/单位、`Market` 死卡片。
- [ ] Step 2.4 清理深判遗留展示与 `Screener.vue` 拆分。
- [ ] Step 2.5 `api.ts` 类型/请求合并/取消超时修正；路由 404 与标题；主题值校验；`echarts` 按需引入；同步 README。
- [ ] Step 2.6 `cd frontend && npm run build` 通过。

### Phase 3：后端模型与编排（P1/P2）
- [ ] Step 3.1 将 `core/{market_sync,financial_sync,screener_schedule,data_pipeline}.py` 迁入应用编排层并更新引用。
- [ ] Step 3.2 DI/协议二选一（建议删 `Protocol`、保留容器或统一直接注入），保证路由获取方式一致。
- [ ] Step 3.3 `ScreenerJudgement` / `ScreenerRun` 历史字段清理（先确认 API 兼容与前端字段后再改；DB 变更需确认迁移）。
- [ ] Step 3.4 freshness 端点收敛为 1 个摘要；修正 `/presets` `include_inactive` 默认语义。
- [ ] Step 3.5 `run_screener` / `build_report` 内部拆分，接口与输出不变。

### Phase 4：运维 / 配置 / 安全（P1）
- [ ] Step 4.1 默认绑定 `127.0.0.1`（`main.py`、compose 端口）；注释说明镜像不换。
- [ ] Step 4.2 调度手动触发非阻塞 + 并发保护、`misfire_grace_time`、优雅关闭与 Redis 释放。
- [ ] Step 4.3 `/health` 检查 DB、通用 500、请求日志补状态码/耗时、修 `DATABASE_ECHO` 与 root logger。
- [ ] Step 4.4 备份脚本/文档/`start-dev.cmd`/配置路径与 `%` 转义修正。

### Phase 5：工具与死代码清理（P2）
- [ ] Step 5.1 确认引用后归档/删除一次性工具；更新 `backend/tools/README.md`。
- [ ] Step 5.2 删除 `ConfigurationError`/`DocumentParsingError`、清理 `conftest.py` 无用 schema、`knowledge` 守卫、`run_market_sync.py` 路径处理。
- [ ] Step 5.3 通读 + grep 确认无遗留引用；改动文件 ruff check + format。

---

## 七、待确认项（实现前需拍板）

1. **旧 MySQL 链路**：`BACKTEST_MYSQL_URL` 相关代码/依赖是否全部删除？（历史价表已由新浪重建，倾向删除）
2. **CommandPalette**：是否删除全局命令面板（仅 3 个路由）？
3. **Element Plus 按需引入**：需要新增 `unplugin-vue-components` 等依赖，是否允许？
4. **扣非（D8 路线①）**：实时链路是否单开落地（本轮或下一轮）？
5. **数据库迁移确认**：`stock_prices.source/adj_type` 与清理 `ScreenerJudgement.confidence`/状态如需迁移，须先经确认后在 dev 库执行。
6. **外置待办**：外部 MySQL 旧密码轮换、本机 `backend/.env` 旧变量清理（不在代码内处理，仅提醒）。

---

## 八、风险与回退

- 价格口径统一影响面最大：涉及实时行情、选股市值/估值、回测与前瞻跟踪；改动时保持旧路径可回退（先保留旧函数入口/开关，确认后再删）。
- 模型/API 字段清理影响前端与历史报告展示：先改前端读取与接口 DTO，再删字段/列；历史数据不重写。
- 本轮不跑测试/回测：代码改动完成后如需验收，按既有计划恢复定向 pytest 与三窗口回测（另开时机，不在本轮内混做）。

---

## 九、执行优先级（2026-12-24 用户确认：简化 / 删除 / 合并优先，优化靠后）

排序原则：**先删多余（零行为变化）→ 再合并重复入口 → 再清历史模型/接口 → 最后做可靠性优化与结构调整**。
本阶段仍不跑测试与回测；每批验证方式：改动文件 ruff check + format、前端 `npm run build`、通读 + grep。删除/归档文件前须经用户逐项确认。

### 批次 0：基线收口（先做，避免和清理混在一起）
- [x] 确认 WP-D 未提交改动如何处理（建议先作为独立提交 checkpoint；提交信息需按规范给用户过目）。
  - 2026-12-24 已完成：`d5a7dc7 S4 Task 1 WP-D 财务口径 TTM 归一与归母 PB：`。
- [x] 确认本轮不做回测/测试的边界写入计划；保留混合 `v8main` 报告不动。
- [x] 清理仓库外临时文件（`%TEMP%` 下回测/回补日志与临时脚本），不动仓库文件。

### 批次 1：纯删除（零行为变化，最低风险）
- [x] 删除后端死代码：`ConfigurationError`、`DocumentParsingError`（同步其定义引用；保留 `AuthenticationError`/`AuthorizationError`）。
- [x] 清理测试/工具残留：`tests/conftest.py` 无用 `akshare` schema、`tests/test_screener_api.py` `knowledge` 守卫、`tools/run_market_sync.py` 路径处理。
- [x] 归档一次性工具（移入 `tools/archive/` 或删除，先确认）：`probe_*.py`、`pull_daily_sina.py`、`parallel_daily_pull.py`、`pull_daily_verbose.py`、`ingest_main_board_batch.py`、`verify_outcomes_e2e.py`、`show_run.py`；更新 `tools/README.md`。（用户确认直接删除）
- [x] 删除无调用 API：`freshness_routes.py` 中未被前端使用的 4 个端点（保留 `/freshness/dashboard` 摘要供后续 System 聚合）。
- [x] **待确认**：删除 `frontend/src/components/CommandPalette.vue`（3 路由无需全局命令面板）及其挂载/快捷键入口；同步 README。（用户确认删除；同时删除 `useHealth`）
- [x] 删除 `Market.vue` `operating_margin` 死卡片与对应 computed。
- [x] 删除 `System.vue` 中重复的 `useHealth` 调用与快捷键提示卡片（仅保留调度状态展示；聚合端点放批次 2）。
- 记录：2026-12-24 已完成；`rebuild_price_table.py` 因原来复用 `pull_daily_sina`，已内联票池解析/进度条函数避免悬空依赖；改动后端文件 ruff check + format --check 通过；`cd frontend && npm run build` 通过。

### 批次 2：合并重复入口（行为保持，中等风险）
- [x] **价格采集合并（最大项）**：新增 `market/price_history.py`（新浪 raw + hfq + 流通股本唯一采集/解析/落库入口；`fetch_ticker_history` 供实时单票补采、`fetch_daily_from_sina` 供批量/重建）与 `market/price_snapshot.py`（日更快照采集与复权回填）；`price_service` 切到共享实现（并补 `PriceRepository.upsert` 写入 `outstanding_share`），`pipeline/market_sync` 只做编排，`backtest_data` 复用并 re-export，`rebuild_price_table` 直接调用共享入口；腾讯 A 股取数模板删除。
- [x] **删除旧外部 MySQL 链路**（用户确认）：移除 `BACKTEST_MYSQL_URL`、`pymysql` 依赖（pyproject / uv.lock / .env.example）、`fetch_daily_from_mysql` / `_fetch_daily_sync` / URL 解析、`run_backtest_queue --pull-daily`；同步文档与测试（删除 MySQL 用例）。
- [x] **Market 自动补采去重**：删除前端 `autoIngested` + 自动调用 `useIngestPrices`，改为 K 线图区显式「刷新行情」按钮（loading/可重试；后端 GET 仍后台补采）。
- [x] **System 状态聚合**：新增 `core/system_routes.py` → `GET /api/v1/system/status`（调度 + 选股调度 + 数据新鲜度），前端 `useSystemStatus` 单次请求；删除 `useSchedulerStatus` 与 `useHealth` 残留；System 页展示调度/定时预设/新鲜度摘要。
- [x] **编排模块搬迁**：`core/{market_sync,financial_sync,screener_schedule,data_pipeline}.py` → `backend/pipeline/`（git mv 保留历史）；更新 `api/app.py`、路由、工具与测试引用；`core` 只留基础设施。
- [x] **DI 收口**：删除 `core/interfaces.py` 单实现 Protocol；`Container` 改用具体 service 类型，`screener/routes/runs.py` 与 `presets.py` 统一改走 `Depends(get_container)` + `container.session`。
- [x] **freshness 收敛**：只保留 `/market/freshness/dashboard` 摘要端点（批次 1 已删其余端点）；service 内部查询方法保留（dashboard 依赖）。
- 记录：2026-12-24 完成；后端改动文件 ruff check + format --check 通过；`cd frontend && npm run build` 通过（25.94s）；`python -c "import api.app, pipeline.*, market.price_history, market.price_snapshot, screener.backtest_data"` 导入通过；按约定未跑 pytest 与回测。

### 批次 3：清历史业务模型与接口（删/并需确认迁移）
- [x] `ScreenerJudgement`：删 `confidence`、`judging` 状态、前端「深判」展示；统一为「候选结果」；迁移 `d5c1a9b3e7f2` 已确认并执行（drop confidence 列 + `uq_screener_runs_active` 谓词收敛为 pending/screening），`alembic current/heads` 均为 `d5c1a9b3e7f2`；保留 `recommend`/`verdict`（报告与轮次对比依赖），前端类型补 `recommend`。
- [x] `ScreenerRun`：评估后保留 `mode`/`preset_ids`/`combine_mode`/`pool_override`（当前运行逻辑与 v1 兼容测试依赖，非死字段；不做删列）。
- [x] `/presets` `include_inactive`：评估后保留路由默认 `True`（v4-T5 要求已证伪预设灰态可见），不删过滤分支。
- [x] `outcomes`：保留后台数据与报告段落，不扩张；`verify_outcomes_e2e.py` 已随批次 1 删除。
- [x] 前端 `Screener.vue` 拆分为 `components/screener/`：`ScreenerTrigger.vue` / `ScreenerRunTable.vue` / `ScreenerCandidateDetail.vue` / `labels.ts`（纯结构移动，行为不变）。
- [x] `api.ts` 类型与后端返回值对齐（去 `confidence`、补 `recommend`）、修正 `headers` 合并顺序（`Headers` 合并，options 不再覆盖 Content-Type）。
- 记录：2026-12-24 完成；后端改动文件 ruff check + format --check 通过；导入冒烟通过；`cd frontend && npm run build` 通过（22.60s）；按约定未跑 pytest 与回测。

### 批次 4：优化靠后（可靠性/安全/性能/文档）
- [x] 安全边界：`main.py` 默认 `127.0.0.1`；`docker/docker-compose.yml` 端口绑 `127.0.0.1:5432` / `127.0.0.1:6380`（镜像不换仅注释说明）。
- [x] 调度：手动触发改 `submit_job` 后台协程（202，非法 job 404、同 job 运行中 409，与定时共享 `_running_jobs` 并发保护）；`add_job` 补 `misfire_grace_time=300`；`shutdown(wait=True)`；lifespan 关闭时释放 `RedisCache`。
- [x] 可观测：`/health` 检 DB 并返回 503 degraded；新增通用 500 结构化 handler；请求日志带状态码与耗时；`logging.py` 显式 root logger 且 `DATABASE_ECHO=true` 时 `sqlalchemy.engine` 保持 INFO。
- [x] 运维脚本/文档：`backup_db.ps1` 恢复注释改为可执行 `docker cp + gunzip + psql`；`backup_pg.ps1` 默认备份目录改为仓库相对 `backups/`；`start-dev.cmd` 等待 Postgres 健康并自动执行 `alembic upgrade head`；同步 `USAGE.md`/`README.md`/`backend/README.md`（默认监听 `127.0.0.1`、恢复命令、一键启动说明）。
- [x] 配置：`config.py` `env_file` 固定为 `backend/.env` 绝对路径、`AKSHARE_MCP_DIR` 默认改为空；`alembic/env.py` URL `%` 转义为 `%%`。
- [ ] 结构优化：`get_container` 改 `Depends(get_db)` 直接返回容器；`/runs` 支持 `limit/offset` 分页与 `total`、`report_path` 返回相对 `backend/` 路径已完成；**`run_screener` / `build_report` 大函数拆分暂缓**（不跑测试无法可靠验证大段行为迁移，待测试恢复后另做）。
- [x] 前端修复与优化：`StockChart` 成交量颜色改用排序后 `sorted` 数据；`FinancialBars` label 带年份、null 安全、负值按绝对值宽度并按负值着色+负号格式、单位改「亿/万」不再 `$B`；路由新增 404 兜底与页面标题；`index.html` 主题白名单校验；`echarts` 改为按需引入（Market 分包 1047KB→556KB，gzip 348KB→187KB；Element Plus 按需仍待新增依赖确认）。
- [x] 文档同步：`backend/README.md`、`USAGE.md`、`docs/ARCHITECTURE.md`、`README.md`、`memory/ai-research-os-session.md`、本计划已同步（audit 核实清单为历史快照不改写）。
- 记录：2026-12-24 完成；后端改动文件 ruff check + format --check 通过；导入冒烟通过；`cd frontend && npm run build` 通过（21.11s）；按约定未跑 pytest 与回测。

### 执行建议
先做 **批次 0 + 批次 1**（可在一轮内完成，净删除文件/代码且零行为变化），确认无问题后再进入 **批次 2**（价格入口合并是最大收益项），批次 3 涉及模型/迁移需逐项确认，批次 4 全部靠后。
