---
name: ai-research-os-session
description: AI Research OS 进度快照 — 完成度、已知限制、下一步、机器环境
metadata:
  type: project
---

# AI Research OS — 进度快照

## 位置
`E:\Project\ai_research_OS\`（Windows；旧机器路径 /home/wsm/codes/... 已废弃）

## 变更日志

> 2026-12-22 及更早的完整变更日志已移至 `memory/archive/ai-research-os-session-changelog.md`（最新记录在文件顶部）；本文件只保留现行快照。

## 现行快照（2026-12-25 更新）

> 2026-10-25 及更早的完成度/下一步/复盘/环境快照已移入 `memory/archive/ai-research-os-session-2026-10-snapshot.md`（已过时，仅供回溯）。

### 定位与架构
- 个人价值投资清单生成器（单用户本地、无认证）；FastAPI `:8000` + Vue 3/Vite `:5173`；PostgreSQL 多 schema（`market`/`core`/`screener`）+ Redis `:6380`；**全系统零 LLM、零 embedding、零向量库**（2026-12-22 起）。
- 核心链路：presets 触发 → `pool` 卫生过滤 → 确定性初筛（48 条种子指标 / 注册表 51 条，由 `screener/registry.py` 单一注册表派生，行业隔离 + 单行业上限）→ `fact_checks`（财务四项：cash_coverage/receivable_divergence/inventory_divergence/goodwill_ratio，三态 verdict）→ 三段 Markdown 报告。
- 调度 2 个 cron job：`daily_pipeline`（统一日更管道：行情日更 → 财务刷新 → 写市场级 `data_freshness` → 定时选股，默认 `financial,value`，工作日 18:00）/ `outcomes_backfill`（工作日 8:00）；子步骤 `market_data_update` / `financial_data_update` / `screener_schedule` 保留手动入口。
- 2026-12-23 S1 简化：删除质押快照链路与质押检查、行业相对排名、非 union 组合、`earnings_yield_spread`；清理死代码/未用依赖/配置/仓库垃圾；`_PERIOD_RANK` 收敛到 `screener/periods.py`。
- 2026-12-23 S2 去重与统一：指标注册表 `screener/registry.py` 单一事实源；合并两套 akshare 子进程执行器到 `market/akshare_executor.py`（`run_akshare_payload` 解析 `__R__:` JSON）；统一日更管道（`core/data_pipeline.py`）替代三个错序 cron，市场级 freshness 口径 `ticker=__MARKET__` / `data_type=prices|financials`。计划见 `docs/plan/2026-12-23-simplification-batch2.md`。
- 2026-12-23 S3 性能债与正确性（A+B）：迁移 `b8e2f4c6d1a3` 清理重复行后加 `market.financial_metrics` / `market.data_freshness` 唯一约束及 `stock_prices(date)` / `financial_metrics(year,period)` 索引，批量写改 `ON CONFLICT DO UPDATE`；回测财务按报告期批量查、`outcomes_backfill` 批量删写；freshness 看板不截断、`status` 按 health（`ok|warn|stale|error`）过滤、无记录 `all_fresh=false`；日更快照清洗/最小行数/同日重跑纠错、ticker 前缀走索引；财务接口缓存 miss 后台补采 + 24h 负缓存；三套金融预设证据降为 neutral；`run_fact_checks` 同步化、应收/存货护栏 `ratio_floor` 可配、`insert_builtin_seeds` 按 key 幂等 upsert、`_UNIT_MAP` 由 registry 派生、同轮跨预设共享指标计算缓存。计划见 `docs/plan/2026-12-23-simplification-batch3.md`。
- 2026-12-24 WP-D（Q6 TTM / Q11 归母 PB）：提交 `d5a7dc7`（新增 `roe_ttm`/`roic_ttm`/`fcf_yield_ttm`/`pe_adj`；`pb = 不复权价 / bvps`；`bvps`/F10 历史补拉；回测 TTM 切片合并财务；迁移 `c4f7a2d9e1b6` 刷新种子）；历史 `bvps` 已回补 444,286 行 / 87 期（2005Q1–2026Q3）。
- 2026-12-24 架构简化（计划 `docs/plan/2026-12-24-architecture-simplification.md`，测试与回测按用户要求暂停）：第一/二/三批提交 `79cea7e` / `24e68c7` / `f7381f5`，批次 4 提交 `5e581a5`（删除死代码与一次性工具、CommandPalette；新增 `market/price_history.py` 与 `market/price_snapshot.py` 统一价格入口并删除旧 MySQL 链路；`core/{market_sync,financial_sync,screener_schedule,data_pipeline}` 迁至 `pipeline/`；删 `core/interfaces.py`；新增 `GET /system/status`；迁移 `d5c1a9b3e7f2` 删 `ScreenerJudgement.confidence` + 收敛 active run 索引；Screener 页拆分组件；批次 4：安全绑定/调度非阻塞+并发保护/健康检查/日志/运维脚本/配置/前端图表与 echarts 按需引入）。
- 2026-12-25 P0 质量闸门恢复与优化（计划 `docs/plan/2026-12-25-p0-quality-gate-and-optimization.md`）：新增本地质量闸门 `backend/tools/run_quality_gate.ps1`（fast/full 两档，唯一验证入口，无 CI）；全量 pytest 基线 **535 passed, 2 skipped**（2026-12-25 收口闸门实测 12:22；P0-2 时为 534，P0-5 新增 1 条证据重裁用例）；`frontend npm run build` 修复（`src/stores/api.ts` 的 `useList`/`useGet` 查询键类型改为 `readonly unknown[]`）；三窗口回测 `v9main`/`v9w2015`/`v9w2018`（`--end 2026-12-15 --skip-financial`，各 8/8 预设，共 24 份 JSON，旧 `v8*` 保留未覆盖）；`verify_backtest_acceptance.py` 硬门槛 1/2/3/5 全 PASS（门槛 4 信息项 312 条）；证据重裁落库：verified = 深度价值/金融价值/银行价值/高成长，neutral = 保险价值/核心资产/周期反转，failed = 质量价值 GARP（`is_active=False`）；迁移 `a9b8c7d6e5f4` 幂等刷新内置种子（核心资产、高成长恢复启用）；`SCREENER_SCHEDULE_PRESETS` 维持 `financial,value`；汇总 `backend/screener/reports/summary-v9main-v9w2015-v9w2018.md`（gitignore）。
- 2026-12-25 P1-1 数据源解耦与数据契约（计划 `docs/plan/2026-12-25-p1-1-data-source-decoupling.md`）：迁移 `b7e4c2a9d1f6` 给 `market.stock_prices` 加 `source`/`adj_type` 溯源列；迁移 `c4e8f2a1b9d3` 新增 `market.ingest_runs`（采集审计）与 `market.stock_snapshot`（本地快照，uq(trade_date,ticker)）；新增 `market/contracts.py` 纯函数契约、`market/raw_landing.py` 原始落盘（`backend/data/raw/` 默认保留 90 天 + `tools/prune_raw_landing.py`）、`market/ingest_log.py`；财务 6 数据集接入原始落盘 + 契约 + 审计；`market/price_history.py` 批级记 `ingest_runs`；行情日更同事务写 `stock_prices` + `stock_snapshot` 并接契约/raw/审计；选股删除 `_SPOT_CODE`/外网抓取/Redis 快照缓存，改读 `market.stock_snapshot` 最近交易日（无快照抛 `DataSourceError` 指引 `market_data_update`），离线等价测试 `tests/test_screener_offline.py`；新增 `market/sources/` 适配器接缝（`SourcePayload`/`SinaSnapshotAdapter`/`SOURCE_PRIORITY`/`fetch_with_fallback`）。全量基线 **589 passed, 2 skipped**（full 953.64s / 15:53；fast 280 passed / 2 skipped / 309 deselected）；提交 `4698a0e`/`5010dfb`/`cb5495c`/`87e733a`（最终文档提交待过目，未推送）。
- 2026-12-25 P1-2 运行态持久化与重启恢复（计划 `docs/plan/2026-12-25-p1-2-runtime-persistence.md`）：迁移 `e9a3c5d7b1f2` 新增 `core.collect_runs`（run_id 主键 / task_id / task_name / kind / status / 时间 / duration_ms / exit_code / error_message / log_tail ≤8000 字符 / output_truncated）；`collect/models.py` + `store.py` + `runner.py` 异步化写穿（start 插 running、终态同事务更新 + `collect.completed|failed|cancelled|interrupted` event_log；内存仅实时 output/进程句柄）；`screener/recovery.py` 启动收敛 `pending/screening → failed`（写 `screener.failed`、释放 `uq_screener_runs_active`）；`core/background.py` 新增 `active_count`/`cancel_all(timeout)`；`api/app.py` lifespan 启动恢复 + 关闭顺序（stop_scheduler → collect.runner.shutdown 杀子进程/interrupted → background.cancel_all → fail_active_runs「服务关闭中断」→ cache/engine）；前端 `CollectRunStatus` 增 `interrupted`；`tools/reset_stuck_runs.py` 保留兜底。测试：`test_collect_store`/`test_collect_api`/`test_collect_shutdown`/`test_screener_recovery`/`test_lifecycle` + `test_core` background；全量基线 fast 闸门 280 passed / 2 skipped / 328 deselected（14.85s）；ruff 16 文件 PASS；前端 build PASS；full 全量闸门后台运行中（用户指示先提交推送，结果待补记）；定向测试全部通过。

### 数据与迁移现状（2026-12-25 更新）
- `market.stock_prices`：13,817,300 行 / 5,279 只（含 57 只退市票），2010-01-04 ~ 2026-12-15；`close` 不复权 / `adjusted_close` 后复权 / `outstanding_share` 流通股本 / `source='sina'` / `adj_type='raw+hfq'`（P1-1 溯源列）；核查 `close<=0`=0、`adjusted_close` 为空=0。`market.ingest_runs` / `market.stock_snapshot` 已建表（快照表需先跑一次行情日更填充）。
- `market.financial_metrics`：87 个「年度+期次」组合（2005–2026）；2025Q3 / 2026Q2 已补齐至 35 指标；`bvps` 已回补 444,286 行 / 87 期（2005Q1–2026Q3）；`stock_industry_history` 12,944 条 / `stock_listing` 5,594 条。
- 回测口径：双口径结算、覆盖率闸门 90%、起始日闸门 2010-09-01、基准 H00300 全收益、逐日流通股本市值、总市值 = close × PIT 总股本（`net_income/eps` 反推）、卫生过滤（停牌/低换手/小市值/次新/退市）、行业历史 `stock_industry_history`（12,944 条，`industry_on(rdate)`）。
- 迁移 head：`e9a3c5d7b1f2`（线性单链 52 版本；2026-12-25 P1-2 新增 `core.collect_runs`；上一节点 `c4e8f2a1b9d3`；2026-12-25 P1-1 迁移 2 新增 `market.ingest_runs` + `market.stock_snapshot`；上一节点 `b7e4c2a9d1f6` P1-1 迁移 1 `stock_prices` 加 `source`/`adj_type`；再上 `a9b8c7d6e5f4` P0 v9 证据重裁刷新内置种子——核心资产/高成长恢复启用、质量价值 GARP 保持禁用；再上 `d5c1a9b3e7f2` 删 `ScreenerJudgement.confidence` + 收敛 `uq_screener_runs_active` 谓词、`c4f7a2d9e1b6` WP-D 种子刷新、`b8e2f4c6d1a3` S3 市场约束与索引）；4 张 screener 遗留表 2026-12-22 以迁移删除，删前备份 `backups/legacy_screener_tables_*.json`；历史遗留表备份 `backups/legacy_tables_20261216.json`。
- 年报知识库：已随 2026-12-22 下线删除（原 103 份 / 55,135 切片）。

### 环境要点（本机 Windows）
- 启动：`start-dev.cmd`（docker → 等 Postgres 健康 → `alembic upgrade head` → 后端 :8000 + 前端 :5173）；后端默认仅监听 `127.0.0.1`，必须带 `--reload`（Windows Proactor 事件循环 WinError 64）。
- 测试：优先用本地质量闸门 `powershell -NoProfile -File backend\tools\run_quality_gate.ps1 -Mode fast|full`（改动文件 ruff + pytest，full 另含前端 build）；也可 `cd backend && .venv\Scripts\python -m pytest -q`；conftest 自动建 `airesearch_test` 库并拒绝开发库，无 Qdrant/embedding 依赖；**测试与实盘运行不要并发**，也**禁止并发运行多个 pytest**（共享测试库会互相 TRUNCATE/种子冲突）；全量基线 **589 passed, 2 skipped**（2026-12-25 P1-1 收口）；P1-2 fast 280 passed / 2 skipped / 328 deselected（2026-12-25；full 全量闸门运行中，结果待补记）。
- 前端类型检查闸门：`cd frontend && npm run build`（vue-tsc -b）。
- ruff 只对改动文件跑（全仓历史债勿动）。

### 已知缺口（ARCHITECTURE §9）
1. 历史 ST 过滤缺失（akshare 无带日期沪市曾用名）
2. 2013 年前旧行业代码未映射（88.7% 有行业名，回退当前行业轻微前视）
3. A+H 流通市值低估 10~20%（已拍板接受）
4. 估值规则分位数化（硬编码绝对阈值；原 `industry_ranking` 模块已在 S1 删除，可基于 `market.stock_industry` + 财务数据自行计算）
5. **数据源单点**：已有适配器接缝（`market/sources/`）+ 契约闸门 + raw landing/`ingest_runs` 审计，但真实源仍为新浪（快照/日线）+ 东财（财务），无第二真实源；失败由上层降级/记 freshness error + `ingest_runs`；akshare 子进程统一入口 `market/akshare_executor.py` 并带超时（默认 60s，重任务 300~420s）

### 下一步候选
- **P1-1 已完成**（本地提交 `4698a0e`/`5010dfb`/`cb5495c`/`87e733a`/`1ab450d`）。
- **P1-2 已完成**（本地提交 + 按用户指示推送；最终文档/验收提交见 git log）。
- **下一步 P1-3 可观测与 API 契约**（进入前先出详细计划并请用户确认范围）。
- 延后项（P2）：`run_screener` / `build_report` 大函数拆分（先补黄金测试）、估值分位化与已知缺口、文档单一源治理、前端契约与打包、mypy 扩面（详见 `docs/plan/2026-12-25-p0-quality-gate-and-optimization.md` §6）。
- 历史 ST 过滤 + 退市票覆盖核对（详见 ARCHITECTURE §9；数据源不可得则明确降级声明）。
- 外部待办：轮换历史提交中的旧外部 MySQL 密码；清理本机 `.env` 旧变量（未入库）；Element Plus 按需引入需新增依赖另行确认。

## 相关文档
- **启动命令** → [`USAGE.md`](../USAGE.md)「服务启动与停止」
- **架构与配置** → [`docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md)、[`backend/README.md`](../backend/README.md)
