# backend/tools

数据采集与运维工具，用于 AI Research OS 项目。归档脚本在 `archive/`（不参与 lint，仅作历史参考）。

## 文件

| 文件 | 说明 |
|------|------|
| `ingest_main_board_batch.py` | 分批采集主板股票行情（从 `market.stock_listing` 取未退市且本地 <200 根日线的 60/00 票；支持 `--shard i/n` 分片并行） |
| `run_backtest_queue.py` | 依次为内置预设跑回测（直调 `screener/backtest.py` 纯函数，结果落 `screener/reports/backtest-{preset}-{date}.json`） |
| `prefill_periods.py` | 预补全回测所需报告期的财务数据（yjbb + 资产负债表 + 现金流 + F10），并验证完整性 |
| `backfill_financial_history.py` / `backfill_red_flag_data.py` | 财务历史回补 / 红旗与分红数据回填 |
| `rebuild_price_table.py` | 本地行情价表整表重建 |
| `pull_daily_sina.py` / `parallel_daily_pull.py` / `pull_daily_verbose.py` | 新浪日线拉取相关脚本 |
| `ingest_industry_history.py` / `ingest_listing_dates.py` | 申万行业历史 / 上市退市日期入库 |
| `run_market_sync.py` | 手动触发市场数据同步 |
| `run_presets_live.py` | 按预设排队跑**实时选股**（规避 409，轮询并打印判定分布与推荐） |
| `list_presets.py` | 列出全部预设的量化规则与检查项 |
| `run_status.py` / `show_run.py` | 最近选股运行状态 / 指定运行详情（直连 PG） |
| `reset_stuck_runs.py` | 复位崩溃残留的 running 运行（`--apply`） |
| `verify_red_flags.py` | 验证财务红旗事实检查（应收/存货/商誉等） |
| `verify_outcomes_e2e.py` | 前瞻跟踪 run_outcomes 端到端校验 |
| `summarize_backtest.py` / `recompute_v6_annualized.py` | 回测结果汇总 / 年化重算 |
| `probe_*.py` | 数据质量探针（财务字段 / 本地行情质量 / 票池污染 / 复权基准） |
| `backup_db.ps1` / `backup_pg.ps1` | PostgreSQL 日常备份 / 跨机器迁移备份恢复 |
| `backup_legacy_screener_tables.py` | 备份 screener 遗留表到 `backups/legacy_screener_tables_*.json` |
| `main_board_stocks.csv` | 全市场主板股票列表（沪市 600/601/603/605 + 深市 000，2,111 只） |
| `_db.py` | 公共连接模块 |

> `archive/` 子目录保留历史排查与已下线知识库工具：`fetch_cninfo_reports.py`、`upload_reports.py`、`index_pending_parallel.py`、`check_kb_hit.py`、`kb_status.py`、`check_pending_docs.py`、`reembed.py` 等（随 2026-12-22 文档/知识库下线归档），以及更早的覆盖统计、任务队列状态、深判置信度分布、回测汇总、自选入库等（`check_coverage.py`、`check_tasks.py`、`check_pg_activity.py`、`check_universe.py`、`confidence_dist.py`、`final_report.py`、`show_judgement.py`、`show_holdings.py`、`ingest_recommended.py`、`rule_sensitivity.py` 等）；`_db.py` 另有副本供归档脚本使用。

## 使用说明

### 前置条件

1. 后端服务已启动（`http://localhost:8000`）
2. PostgreSQL 已启动且可连接（默认 `localhost:5432/airesearch`）
3. `backend/.venv` 已安装依赖（含 `psycopg2`）

### 环境变量

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `SCREENER_BACKEND_URL` | `http://localhost:8000` | 后端 API 地址 |
| `PG_HOST` | `localhost` | PostgreSQL 主机 |
| `PG_PORT` | `5432` | PostgreSQL 端口 |
| `PG_DB` | `airesearch` | 数据库名 |
| `PG_USER` | `airesearch` | 用户名 |
| `PG_PASSWORD` | `airesearch_dev` | 密码 |
| `INGEST_PROGRESS_FILE` | `./ingest_progress.csv` | 进度记录文件路径 |

### 命令

```powershell
# 从 backend 目录运行，每次采集前 10 只
cd backend
.venv\Scripts\python tools\ingest_main_board_batch.py --limit 10

# 采集全部待采集股票（会自动跳过已有数据的，支持中断恢复）
.venv\Scripts\python tools\ingest_main_board_batch.py

# 并行采集：3 个进程分片（各用独立进度文件 ingest_progress_shard{i}.csv，任务不重叠）
.venv\Scripts\python tools\ingest_main_board_batch.py --shard 0 --num-shards 3
.venv\Scripts\python tools\ingest_main_board_batch.py --shard 1 --num-shards 3
.venv\Scripts\python tools\ingest_main_board_batch.py --shard 2 --num-shards 3
```

### 主板股票列表来源

`main_board_stocks.csv` 通过 akshare 新浪源获取，包含 2,111 只主板股票（沪市主板 600/601/603/605 前缀，深市主板 000 前缀），已按 `pure_code`（纯 6 位代码）和 `板块` 分类。采集脚本的待采集清单改从 `market.stock_listing` 读取（未退市、本地价表 <200 行），不再依赖 company 表。

## 选股相关工具

```powershell
# 跑预设（可只跑指定预设；不带参数跑高成长/深度价值/金融价值）
.venv\Scripts\python tools\run_presets_live.py
.venv\Scripts\python tools\run_presets_live.py 9df4fd6f-b15e-4db2-a43c-048e09be1f36

# 查运行状态（直连 PG）
.venv\Scripts\python tools\run_status.py 3
.venv\Scripts\python tools\show_run.py <run_id>

# 预设标准审计（只读查看；改写脚本已移入 archive/）
.venv\Scripts\python tools\list_presets.py
```

- 运行卡在 `running`（后端崩溃/热重载导致）：`tools\reset_stuck_runs.py --apply` 复位运行行（任务队列已退役）。
- 2026-11-25 深判退役：选股链路零 LLM（确定性初筛 + fact_checks），单轮 ≤2 分钟。
- 2026-12-22 三模块下线：事实检查仅剩财务类（现金覆盖/应收背离/存货背离/商誉）；2026-12-23 S1 简化后质押检查下线，fact_checks 共四项。
- 回测直调纯函数：`tools\run_backtest_queue.py` 依次跑各预设，结果写
  `screener/reports/backtest-{preset}-{date}.json`（summary/yearly/holdings 字段）。
