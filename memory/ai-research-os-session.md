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

## 现行快照（2026-12-23 更新）

> 2026-10-25 及更早的完成度/下一步/复盘/环境快照已移入 `memory/archive/ai-research-os-session-2026-10-snapshot.md`（已过时，仅供回溯）。

### 定位与架构
- 个人价值投资清单生成器（单用户本地、无认证）；FastAPI `:8000` + Vue 3/Vite `:5173`；PostgreSQL 多 schema（`market`/`core`/`screener`）+ Redis `:6380`；**全系统零 LLM、零 embedding、零向量库**（2026-12-22 起）。
- 核心链路：presets 触发 → `pool` 卫生过滤 → 确定性初筛（48 指标由 `screener/registry.py` 单一注册表派生，行业隔离 + 单行业上限）→ `fact_checks`（财务四项：cash_coverage/receivable_divergence/inventory_divergence/goodwill_ratio，三态 verdict）→ 三段 Markdown 报告。
- 调度 2 个 cron job：`daily_pipeline`（统一日更管道：行情日更 → 财务刷新 → 写市场级 `data_freshness` → 定时选股，默认 `financial,value`，工作日 18:00）/ `outcomes_backfill`（工作日 8:00）；子步骤 `market_data_update` / `financial_data_update` / `screener_schedule` 保留手动入口。
- 2026-12-23 S1 简化：删除质押快照链路与质押检查、行业相对排名、非 union 组合、`earnings_yield_spread`；清理死代码/未用依赖/配置/仓库垃圾；`_PERIOD_RANK` 收敛到 `screener/periods.py`。
- 2026-12-23 S2 去重与统一：指标注册表 `screener/registry.py` 单一事实源；合并两套 akshare 子进程执行器到 `market/akshare_executor.py`（`run_akshare_payload` 解析 `__R__:` JSON）；统一日更管道（`core/data_pipeline.py`）替代三个错序 cron，市场级 freshness 口径 `ticker=__MARKET__` / `data_type=prices|financials`。计划见 `docs/plan/2026-12-23-simplification-batch2.md`。

### 数据与迁移现状（2026-12-16 完成）
- `market.stock_prices`：13,817,300 行 / 5,279 只（含 57 只退市票），2010-01-04 ~ 2026-12-11；`close` 不复权 / `adjusted_close` 后复权 / `outstanding_share` 流通股本。
- 回测口径：双口径结算、覆盖率闸门 90%、起始日闸门 2010-09-01、基准 H00300 全收益、逐日流通股本市值、总市值 = close × PIT 总股本（`net_income/eps` 反推）、卫生过滤（停牌/低换手/小市值/次新/退市）、行业历史 `stock_industry_history`（12,944 条，`industry_on(rdate)`）。
- 迁移 head：`f3c9d1e7a2b4`（45 版本线性链；2026-12-23 S1 刷新内置种子：移除 `pledge_ratio` 与 `earnings_yield_spread`）；4 张 screener 遗留表 2026-12-22 以迁移删除，删前备份 `backups/legacy_screener_tables_*.json`；历史遗留表备份 `backups/legacy_tables_20261216.json`。
- 年报知识库：已随 2026-12-22 下线删除（原 103 份 / 55,135 切片）。

### 环境要点（本机 Windows）
- 启动：`start-dev.cmd`（docker + 后端 + 前端）；后端必须带 `--reload`（Windows Proactor 事件循环 WinError 64）。
- 测试：`cd backend && .venv\Scripts\python -m pytest -q`；conftest 自动建 `airesearch_test` 库并拒绝开发库，无 Qdrant/embedding 依赖；**测试与实盘运行不要并发**（2026-12-23 S2 后：430 passed, 2 skipped）。
- 前端类型检查闸门：`cd frontend && npm run build`（vue-tsc -b）。
- ruff 只对改动文件跑（全仓历史债勿动）。

### 已知缺口（ARCHITECTURE §9）
1. 历史 ST 过滤缺失（akshare 无带日期沪市曾用名）
2. 2013 年前旧行业代码未映射（88.7% 有行业名，回退当前行业轻微前视）
3. A+H 流通市值低估 10~20%（已拍板接受）
4. 估值规则分位数化（硬编码绝对阈值；原 `industry_ranking` 模块已在 S1 删除，可基于 `market.stock_industry` + 财务数据自行计算）
5. **数据源单点**：财务依赖东财；akshare 子进程已统一入口（`market/akshare_executor.py`）并带超时（默认 60s，重任务 300~420s），但数据源仍为单点，失败由上层降级/记 freshness error

### 下一步候选
- **WP-F**：用修复后的可信口径重跑 8 套预设回测，重裁 `PRESET_EVIDENCE` 与定时默认预设。
- 历史 ST 过滤 + 退市票覆盖核对（详见 ARCHITECTURE §9）。
- 第三批性能债（audit 2026-12-22）：`upsert_metrics_batch` 逐期 DELETE、回测财务全表扫描、`backfill_outcomes` 重复拉指数。

## 相关文档
- **启动命令** → [`USAGE.md`](../USAGE.md)「服务启动与停止」
- **架构与配置** → [`docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md)、[`backend/README.md`](../backend/README.md)
