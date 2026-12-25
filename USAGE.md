# AI Research OS 使用手册

> **Screener First, not AI First** — 数据与规则管筛选，全系统零 LLM、零嵌入模型、零向量库。

> 历次模块删减与优化记录见 [`memory/archive/ai-research-os-session-changelog.md`](memory/archive/ai-research-os-session-changelog.md)；现行状态见 [`memory/ai-research-os-session.md`](memory/ai-research-os-session.md)。本手册按现架构维护。

---

## 一、项目架构

详见 **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**（系统架构、模块清单、Screener 流水线、数据架构与已知缺口）。

技术栈摘要：前端 Vue 3 + Vite + TypeScript + Element Plus + TanStack Vue Query + ECharts；后端 FastAPI + SQLAlchemy 2.0 (async) + Pydantic v2 + Alembic；数据库 PostgreSQL 16 + Redis（:6380，仅作查询缓存；选股快照已改为本地表 `market.stock_snapshot`）；数据采集 A 股经 akshare 子进程直连（无外部数据库依赖），统一落 PostgreSQL（`market` schema）；docker-compose 仅含 PostgreSQL、Redis；全系统零 LLM、零 embedding。默认仅监听本机：后端 `127.0.0.1:8000`、PostgreSQL `127.0.0.1:5432`、Redis `127.0.0.1:6380`、前端 `localhost:5173`。

---

> **新环境从零部署？** 直接按下方「[全新环境从零就绪（首次部署必读）](#全新环境从零就绪首次部署必读)」顺序操作，包含依赖、`.env`、akshare 子进程环境、数据初始化与完备性验收。

## 二、服务启动与停止

### 全新环境从零就绪（首次部署必读）

> 适用场景：新机器 clone 仓库后，数据库为空、没有任何行情/财务/行业数据。若已有旧机器 PG 备份，可走「数据库备份与恢复」恢复，跳过本节的第 4 步（空库数据初始化）。

#### 0. 前置条件

| 依赖 | 要求 | 检查命令 |
|------|------|----------|
| Windows PowerShell | Windows 10/11（命令以 PowerShell 为例） | `$PSVersionTable.PSVersion` |
| Docker Desktop | 含 `docker compose`，已启动 | `docker compose version` |
| uv + Python | `uv` 在 PATH；后端 Python ≥3.12（推荐 3.13，缺失时 uv 会自动下载） | `uv --version` |
| Node.js + npm | Node 20+（前端 Vite 构建） | `node -v; npm -v` |
| 网络 | 可访问新浪 / 东财 / Tencent 数据源 | 浏览器或 `Invoke-WebRequest https://finance.sina.com.cn` |

#### 1. 生成并修改 `backend/.env`

```powershell
cd <仓库根目录>
Copy-Item backend\.env.example backend\.env
```

编辑 `backend/.env`，至少确认这三项（`.env.example` 的默认值不能直接用于新机器）：

```dotenv
DATABASE_URL=postgresql+asyncpg://airesearch:airesearch_dev@127.0.0.1:5432/airesearch
REDIS_URL=redis://127.0.0.1:6380/0
AKSHARE_MCP_DIR=<仓库绝对路径>\.akshare_mcp
```

- `127.0.0.1` 而非 `localhost`：避免 Windows 下 `localhost` 解析到 IPv6 `::1` 导致 Redis 查询缓存连接约 5 秒超时（选股读取本地快照表，不依赖 Redis）。
- `AKSHARE_MCP_DIR` 必须是**绝对路径**（后端从 `backend/` 目录启动，相对路径会找不到）。

#### 2. 准备 akshare 子进程 venv（一次性）

所有 A 股数据采集（全市场快照、财务、行业、上市日期、历史日线）都通过 `uv run --directory <AKSHARE_MCP_DIR> python ...` 在独立 venv 中执行。该目录已被 `.gitignore` 忽略，**新 clone 的仓库里没有**：

```powershell
cd <仓库根目录>
uv venv --python 3.11 .akshare_mcp\.venv
uv pip install --python .akshare_mcp\.venv\Scripts\python.exe "akshare==1.19.1"
uv run --directory .akshare_mcp python -c "import akshare; print(akshare.__version__)"
```

最后一条应打印版本号（当前验证版本 `akshare 1.19.1`）。若输出报错或提示找不到 `akshare`，先修好再往下做，否则后端所有数据接口都只会返回空。

> 不需要配置 `OPENAI_API_KEY` / Ollama / Qdrant 等，系统零 LLM、零 embedding。旧变量残留在 `.env` 中会被忽略。

#### 3. 启动服务并建表

先按下方「Step 2 — 安装后端依赖」创建 `backend\.venv`，并按「Step 4 — 启动前端」执行一次 `npm install`；然后双击根目录 `start-dev.cmd`（它会启动依赖栈、建表并起后端/前端，无需再手动跑 Step 1/3/4）。

- `start-dev.cmd` 会自动启动 PostgreSQL/Redis、等待 Postgres 健康、执行 `alembic upgrade head`（建表并灌入内置预设/指标种子）。
- 启动后先确认后端健康：

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
# 期望：status=ok
```

#### 4. 空库数据初始化（首次必须，一次性）

以下命令都在新的 PowerShell 窗口从仓库根目录执行；`backend/.venv` 已按 Step 2 创建。建议按顺序跑，不要跳步。

**(1) 证券列表与上市/退市日期 → `market.stock_listing`**

```powershell
cd <仓库根目录>\backend
.venv\Scripts\python.exe -X utf8 tools\ingest_listing_dates.py
# 期望末行：stock_listing 行数 / 有上市日期 / 有退市日期: (5xxx, 5xxx, xxx)
```

没有这一步：数据质量里 `prices.companies=0`、股票搜索为空、次新股/退市股过滤失效。

**(2) 行业分类 → `market.stock_industry`（新浪补全 + 申万一级覆盖为主）**

```powershell
cd <仓库根目录>\backend
$env:PYTHONPATH="."
$env:PG_HOST="127.0.0.1"; $env:PG_PORT="5432"; $env:PG_DB="airesearch"; $env:PG_USER="airesearch"; $env:PG_PASSWORD="airesearch_dev"
.venv\Scripts\python.exe -X utf8 scripts\ingest_industry_sina.py
.venv\Scripts\python.exe -X utf8 scripts\ingest_industry_sw.py
```

- `scripts\` 不在 `backend` 根目录，运行前必须 `$env:PYTHONPATH="."`（否则报 `ModuleNotFoundError: No module named 'market'`）。这两个脚本的数据库连接只读 `PG_*` 环境变量（默认 `localhost`），不读 `backend/.env` 的 `DATABASE_URL`，所以上面要显式设好并指向 `127.0.0.1`；仅对当前 PowerShell 窗口生效（如改过默认库名/密码，同步调整）。
- 必须按上面顺序执行：新浪先写入 `source=sina` 覆盖全部可得股票，申万一级 31 个行业再覆盖为 `source=sw`（含银行/非银金融），不在申万成分中的票保留新浪行业补缺。两个脚本均只依赖后端已有依赖（`httpx` / akshare 子进程），干净 venv 可直接运行。
- 正常跑完共约 5,000 行；用验收第 (e) 步 psql 确认 `industry_rows`。
- 没有这一步：`金融价值` / `银行价值` / `保险价值` 预设因 `sector=unknown` 筛不出候选，报告也无行业信息。

**(3) 全市场历史日线 → `market.stock_prices`（耗时最长，小时级）**

`daily_pipeline` 的行情日更只写「最近一个交易日」的全市场快照；数据质量要求单票 **≥200 根日线**，前瞻收益（1/3/6 月）和回测也需要历史价，因此首次必须整表重建：

```powershell
cd <仓库根目录>\backend
.venv\Scripts\python.exe -X utf8 tools\rebuild_price_table.py prepare
.venv\Scripts\python.exe -X utf8 tools\rebuild_price_table.py pull
.venv\Scripts\python.exe -X utf8 tools\rebuild_price_table.py build-indexes
.venv\Scripts\python.exe -X utf8 tools\rebuild_price_table.py verify --deep
.venv\Scripts\python.exe -X utf8 tools\rebuild_price_table.py swap --yes
```

- 默认从 `2010-01-01` 拉到今天、票池为 `pg ∪ akshare 当前上市清单`（空库以 akshare 清单为准）。`pull` 耗时较长，可开 3 个终端各跑一个分片（`--shard 0 --total 3` / `1/3` / `2/3`），再统一下一步。
- `verify` / `swap` 默认校验至少 800 万行、5,000 只票；不满足会拒绝切换。完成 `swap --yes` 后 `market.stock_prices` 才可用。
- 已有备份恢复的场景不需要重建：跳过本小节全部步骤。

**(4) 首次日更与财务数据（后台执行）**

后端保持运行，在任意窗口触发统一日更管道（行情快照 → 财务刷新 → 定时选股）：

```powershell
Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/v1/scheduler/run/daily_pipeline
# 返回 status=queued，后台执行
```

等待几分钟后查看结果：`GET /api/v1/scheduler/status` 的 `last_results` 出现 `daily_pipeline` 记录；或直接看选股页「数据质量」卡片。**选股前必须先有本地快照**：首次必须跑过至少一次行情日更（`POST /api/v1/scheduler/run/market_data_update` 或上述 `daily_pipeline`），把全市场快照写入 `market.stock_snapshot`；否则 `/screener` 开始筛选会报 `本地无全市场快照（market.stock_snapshot 为空）`。首次选股运行时仍会自动补最新报告期及 TTM 所需同期财务数据。

#### 5. 数据完备性验收

```powershell
# a) 后端健康：status=ok
Invoke-RestMethod http://127.0.0.1:8000/health

# b) 选股前置数据质量（首次冷调用可能 60~90 秒，之后几秒）
Invoke-RestMethod http://127.0.0.1:8000/api/v1/screener/data-quality

# c) 系统状态：调度器 + 定时预设 + 新鲜度摘要
Invoke-RestMethod http://127.0.0.1:8000/api/v1/system/status

# d) 智能选股可用性：直接触发一轮（或打开 http://localhost:5173/screener 点击「开始筛选」）
$ids = (Invoke-RestMethod http://127.0.0.1:8000/api/v1/screener/presets).presets |
  Where-Object is_active | ForEach-Object id
$body = @{ mode = "presets"; pool = "all"; preset_ids = $ids; combine = "union" } | ConvertTo-Json
Invoke-RestMethod -Method Post -ContentType "application/json" -Body $body http://127.0.0.1:8000/api/v1/screener/runs
# 返回 id/status，约 1–2 分钟后 GET /api/v1/screener/runs/{id} 查看状态与结论

# e) 可选：直接查表确认核心表都有数据
docker exec -e PGPASSWORD=airesearch_dev airesearch-postgres psql -U airesearch -d airesearch -c "SELECT (SELECT count(*) FROM market.stock_listing WHERE delist_date IS NULL) AS active_listing, (SELECT count(*) FROM market.stock_industry) AS industry_rows, (SELECT count(DISTINCT ticker) FROM market.stock_prices) AS price_tickers, (SELECT count(DISTINCT ticker) FROM market.financial_metrics) AS financial_tickers, (SELECT count(*) FROM market.stock_snapshot) AS snapshot_rows"
```

**合格标准（对照 `/api/v1/screener/data-quality`）**：

| 字段 | 合格值 | 说明 |
|------|--------|------|
| `warnings` | `[]` | 有条目按提示补数据；注意空库的覆盖盲区见下方 |
| `financial.period` | 最近报告期（如 `2026Q3`） | 非空才可初筛 |
| `financial.tickers` | 5,000+（本机实测 5,916） | 有财务数据的股票数 |
| `financial.metrics`（7 项） | 各项 `coverage` 较高（本机实测：roe 97.2%、revenue 98.6%、net_income 98.6%、operating_cash_flow 88.4%、total_assets 88.4%、roic 93.0%、fcff 93.0%） | 核心项应 ≥0.8 且均非 0 |
| `prices.companies` | 5,000+（本机实测 5,223） | 未退市 `stock_listing` 数量；为 0 说明第 (1) 步没跑 |
| `prices.tickers_with_200_bars` / `coverage` | `coverage ≥ 0.5` 不告警；正常应 90%+（本机实测 99.94%） | 每票 ≥200 根日线；偏低说明第 (3) 步未完成 |
| `prices.last_price_date` | 最近交易日（如 `2026-12-15`） | 为空说明没有行情数据 |

`/api/v1/system/status` 中应看到 `scheduler.running=true`、`scheduler.jobs` 含 `daily_pipeline` 与 `outcomes_backfill`；触发过日更后 `freshness` 出现 `prices` / `financials` 两项（`count` > 0，`newest_age_hours` 为最近更新距今小时数）。也可以在页面 `/system` 的「数据新鲜度」卡片核对；`GET /api/v1/market/freshness/dashboard` 的 `counts.error` 应为 0。

页面验收：打开 `http://localhost:5173/screener`，数据质量卡片无告警；「开始筛选」卡片默认勾选 7 套可勾选预设，点击「开始筛选」等待 1–2 分钟，报告生成且逐只结论正常（推荐 / 未通过 / 数据不足）。

#### 6. 冷启动注意点

- **空库盲区**：`stock_listing` 为空时 `prices.companies=0`，`data-quality` 不会报「行情覆盖偏低」（该告警仅在 `company_count > 0` 时判断），只报「财务指标库为空」。验收时务必看 `prices.companies` 是否 5,000+，不要只看 `warnings`。
- **行业无 API 告警**：`data-quality` 不检查 `stock_industry` 覆盖率；跑完第 (2) 步后可用上面的 psql 查询确认 `industry_rows` 约 5,000。
- **首次 data-quality 很慢**：冷查询曾观测约 75 秒，之后约 4 秒；不要误以为卡死。
- **Redis 超时**：日志出现 Redis 连接超时时，把 `.env` 的 `REDIS_URL` 改为 `127.0.0.1:6380` 并重启后端（仅影响查询缓存命中，不影响选股本地快照）。
- **选股报「本地无全市场快照」**：`market.stock_snapshot` 为空 → 先 `POST /api/v1/scheduler/run/market_data_update`（或等 18:00 `daily_pipeline`）再选股；快照被契约拒绝时看 `market.ingest_runs` 最近 `market_snapshot` 失败原因（`SELECT dataset, status, error_message FROM market.ingest_runs ORDER BY started_at DESC LIMIT 20;`）。
- **原始落盘占磁盘**：`backend/data/raw/` 默认保留 90 天（`RAW_RETENTION_DAYS`），可 `.venv\Scripts\python -X utf8 tools\prune_raw_landing.py --dry-run` 查看、去掉 `--dry-run` 实际清理；历史日线批量只写 `ingest_runs` 不落原始文件。
- **数据拉取全空**：优先检查 `.env` 的 `AKSHARE_MCP_DIR` 是否为绝对路径且指向第 2 步创建成功的 `.akshare_mcp`，以及日志中 `[akshare]` 前缀 warning。
- **能在页面看到的数据**：`/screener` 数据质量卡片（财务期/7 指标覆盖/行情覆盖/告警）、`/system` 数据新鲜度卡片；更细的 freshness 健康分级在 `GET /api/v1/market/freshness/dashboard`。

---

### Windows 一键启动（推荐）

双击项目根目录的 **`start-dev.cmd`**：自动启动依赖栈（docker compose）→ 等待 Postgres 健康 → 执行 `alembic upgrade head` → 启动后端 uvicorn（`127.0.0.1:8000`）和前端 vite（:5173），各在独立命令行窗口运行（关窗口即停该服务，依赖栈保持后台）。

> 首次使用前仍需完成下方 Step 2（安装后端依赖）、Step 4（安装前端依赖）并准备好 `backend/.env`；数据库迁移已包含在一键启动流程中。

### 启动顺序

#### Step 1 — 启动数据库基础设施

```bash
docker compose -f docker/docker-compose.yml up -d
```

验证启动成功:
```bash
docker compose -f docker/docker-compose.yml ps
```

应有 2 个容器: `airesearch-postgres` (healthy), `airesearch-redis` (healthy)。compose 默认把端口仅绑定到本机：`127.0.0.1:5432→5432`、`127.0.0.1:6380→6379`（不暴露到局域网）。

---

#### Step 2 — 安装后端依赖

> 推荐使用 `uv`（已安装），速度远快于 pip。首次使用需创建虚拟环境。

**方式 A — uv（推荐，Windows PowerShell）：**

```powershell
cd backend
uv venv --python 3.13 .venv
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
```

Linux / macOS 把 `.venv\Scripts\python.exe` 换成 `.venv/bin/python`。

**方式 B — pip（Windows PowerShell）：**

```powershell
cd backend
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

---

#### Step 3 — 启动后端

```powershell
cd backend
$env:PYTHONPATH = "."
.venv\Scripts\python.exe -X utf8 -m uvicorn api.app:app --reload --host 127.0.0.1 --port 8000
```

> **注意**:
> - 建议从 `backend/` 目录启动（`PYTHONPATH=.`）；`.env` 已固定从 `backend/.env` 绝对路径加载，不再依赖当前工作目录。
> - 默认只监听 `127.0.0.1`，且系统无认证，不要改成 `0.0.0.0` 暴露到公网/局域网。
> - Windows 必须带 `--reload`（否则 ProactorEventLoop 会触发 WinError 64 挂死）。
> - 后端入口已内置代理清理（`clean_proxy_env()`），一般无需再手动加 `ALL_PROXY= all_proxy=`；独立脚本直调适配器时仍需先调用 `clean_proxy_env()` 或清空代理变量。

**启动时行为**: 后端启动会依次执行:
1. 配置日志（root logger + `DATABASE_ECHO` 控制 SQL 日志）
2. 连接 PostgreSQL 验证（失败只记 `error`，`/health` 会转为 `503 degraded`，不阻止进程启动）
3. 启动 Scheduler（如已启用）
4. 关闭时优雅停止调度器、释放 Redis 缓存与数据库引擎

---

#### Step 4 — 启动前端

> 前端是基于 Vue 3 + Vite 的 SPA，需要在 `frontend/` 目录下操作。

```powershell
cd frontend

# 首次使用需安装依赖（.npmrc 已固化 legacy-peer-deps=true，不要删除）
npm install

# 启动开发服务器（默认端口 5173）
npm run dev
```

> **前端端口**: Vite 开发服务器默认运行在 **5173 端口**（不是 3000）。vite.config.ts 已配置 `/api` 代理到 `http://localhost:8000` 并重写为 `/api/v1`，`/health` 也同目标代理；可用 `VITE_API_PROXY_TARGET` 覆盖后端地址。

---

#### Step 5 — 配置（可选）

> **LLM / Embedding 配置均已退役**（2026-12-22）：`LLM_PROVIDER`、`OPENAI_*`、`OLLAMA_*`、`QDRANT_HOST/PORT`、`UPLOAD_DIR` 等变量已不再是应用依赖，无需配置；旧外部 MySQL 链路（`BACKTEST_MYSQL_URL`、`pymysql`）也已于 2026-12-24 移除，`.env` 中残留的旧变量会被忽略，可自行清理。

`backend/.env`（首次：`Copy-Item backend\.env.example backend\.env` 后按下方表格修改；至少把 `DATABASE_URL`/`REDIS_URL` 改为 `127.0.0.1`，并把 `AKSHARE_MCP_DIR` 改为本机 `.akshare_mcp` 绝对路径）常用项：

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `DATABASE_URL` | `postgresql+asyncpg://airesearch:airesearch_dev@127.0.0.1:5432/airesearch` | PostgreSQL 连接 |
| `DATABASE_ECHO` | `false` | `true` 时打印 SQL 日志（`sqlalchemy.engine=INFO`） |
| `REDIS_URL` | `redis://127.0.0.1:6380/0` | 建议用 `127.0.0.1`，避免本机 `localhost` 解析到 IPv6 `::1` 导致连接超时 |
| `AKSHARE_MCP_DIR` | 空（默认禁用子进程数据层） | 本机 akshare 子进程 venv 目录（新环境见「全新环境从零就绪」第 2 步创建 `.akshare_mcp\.venv`），填**绝对路径**，否则无法拉取任何 A 股数据 |
| `AKSHARE_CLOUD_MCP_URL` | 空（禁用云端兜底） | 可选云端 MCP 端点 |
| `SCHEDULER_ENABLED` | `true` | 是否启用 APScheduler |
| `DAILY_PIPELINE_SCHEDULE` | `0 18 * * 1-5` | 工作日晚 18:00 统一日更管道 |
| `OUTCOMES_BACKFILL_SCHEDULE` | `0 8 * * 1-5` | 工作日早 8:00 前瞻收益回填 |
| `SCREENER_SCHEDULE_PRESETS` | `financial,value` | 定时选股按 style_tag 运行，逗号分隔 |
| `CORS_ORIGINS` | `["http://localhost:5173"]` | 允许的前端源 |

> 完整配置项与含义见 [`backend/README.md`](backend/README.md)。

---

### 停止服务

```powershell
# 后端/前端：在各自命令行窗口按 Ctrl+C，或按端口停止
Get-NetTCPConnection -LocalPort 8000,5173 -State Listen -ErrorAction SilentlyContinue |
  ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }

# 停止依赖容器（保留数据）
docker compose -f docker/docker-compose.yml down

# 停止并清除数据卷 (完全重置)
docker compose -f docker/docker-compose.yml down -v
```

> 2026-11-26 七次简化后 Makefile 已清理，根目录脚本只剩 `start-dev.cmd`。

---

### 数据库备份与恢复

有两个备份脚本，用途不同：

| 脚本 | 用途 | 特点 |
|------|------|------|
| `backend/tools/backup_db.ps1` | **日常自动备份** | 容器内 pg_dump + gzip → `backups/`，保留最近 4 份，备份含 `--clean --if-exists` 可直接覆盖导入 |
| `backend/tools/backup_pg.ps1` | **跨机器迁移** | 整库备份/恢复两模式（`-Action Backup/Restore`），备份不含 `--clean`，恢复到空库；供把系统搬到另一台机器时使用 |

跑策略核心数据（行情/财务/行业/选股记录/前瞻收益 run_outcomes）**全在 PostgreSQL**，
迁移到新机器时只需恢复 PG，无需从 akshare 重新拉取历史数据。`stock_pledge` 表保留但 2026-12-23 起已停止刷新。

#### 1. 日常备份（backup_db.ps1）

```powershell
# 手动备份（依赖栈须在运行）
powershell -ExecutionPolicy Bypass -File backend\tools\backup_db.ps1
```

建议用 **Windows 任务计划程序**每日自动执行：操作 → 启动程序 `powershell.exe`，参数
`-ExecutionPolicy Bypass -File <仓库根目录>\backend\tools\backup_db.ps1`，每日一次（默认备份到仓库 `backups\`，保留最近 4 份）。

**恢复**（备份含 `--clean --if-exists`，直接覆盖式导入）：

```powershell
# 1) 拷入容器并解压 + 导入（容器内自带 gunzip/psql）
docker cp backups\airesearch_YYYYMMDD_HHMMSS.sql.gz airesearch-postgres:/tmp/restore.sql.gz
docker exec -e PGPASSWORD=airesearch_dev airesearch-postgres sh -c "gunzip -c /tmp/restore.sql.gz | psql -U airesearch -d airesearch"
# 2) 清理
docker exec airesearch-postgres rm /tmp/restore.sql.gz
```

#### 2. 跨机器迁移（backup_pg.ps1）

```powershell
# 旧机器：备份（默认存仓库 backups\，-BackupDir 可指定其他目录/盘符）
powershell -ExecutionPolicy Bypass -File backend\tools\backup_pg.ps1 -Action Backup
# → backups\airesearch_YYYYMMDD_HHMMSS.sql.gz（全库 gzip，实测约 780 MB）

# 新机器：先启动依赖栈，再恢复
docker compose -f docker/docker-compose.yml up -d
powershell -ExecutionPolicy Bypass -File backend\tools\backup_pg.ps1 -Action Restore -BackupDir D:\AIBackups\airesearch_YYYYMMDD_HHMMSS.sql.gz
# -BackupDir 传目录时：目录下只有一个 .sql.gz 自动识别，多个会让你选
```

**迁移后必做**：

1. `cd backend && $env:PYTHONPATH="." && .venv\Scripts\python.exe -m alembic upgrade head` —— 校准迁移版本（`start-dev.cmd` 也会自动执行）
2. 检查 `backend/.env` 中机器相关路径（`AKSHARE_MCP_DIR` 等）与 `REDIS_URL`（建议 `127.0.0.1:6380`），按新机器实际情况修改
3. 启动后端（用 `start-dev.cmd` 或按 Step 3 命令）

**迁移到新机器还需（非 PG 数据）**：

| 数据 | 位置 | 处理 |
|------|------|------|
| 选股报告/回测 JSON | `backend/screener/reports/` | 直接拷贝目录 |
| 本机配置 | `backend/.env` | 不随仓库提交，按新机器配置 |

> 备份只覆盖 PostgreSQL；Redis 仅缓存，无需备份。

---

## 三、访问地址

| 服务 | 地址 | 说明 |
|------|------|------|
| 前端首页 | http://localhost:5173 | Vue 3 + Vite SPA；`/` 自动跳转 `/screener`，另有 `/screener/runs/{run_id}`（候选明细）、`/screener/runs/{run_id}/report`（推荐报告）、`/market`、`/collect`（数据采集）、`/system`，未知路径显示 404 页 |
| 后端API | http://127.0.0.1:8000 | 默认仅监听本机 |
| 健康检查 | http://127.0.0.1:8000/health | DB 可用返回 200 `status=ok`；DB 不可用返回 503 `status=degraded` |
| API文档 | http://127.0.0.1:8000/docs | Swagger UI (交互式，`ENV=production` 时关闭) |
| ReDoc | http://127.0.0.1:8000/redoc | 替代文档 |
| PostgreSQL | 127.0.0.1:5432 | 用户:airesearch, 密码:airesearch_dev；容器端口仅绑定本机 |
| Redis | 127.0.0.1:6380 | 端口 6380 映射到容器 6379；仅绑定本机，仅作缓存 |

> 页面标题会随路由更新（如 `价值推荐清单 · AI 投研系统`）；侧边栏底部可切换暗黑/白天主题。

---

## 四、功能模块详解

### 4.1 智能选股首页 `/screener`

**访问地址**: http://localhost:5173 （首页即智能选股，2026-11-24 瘦身后）

全市场价值股筛选是系统的核心出口，详见下方「4.8 智能选股」。

---

### 4.2 公司中心（已退役，2026-12-22 彻底删除）

公司中心 API、前端页面、模块壳与 `company` schema 已全部删除；公司检索改查 `market.stock_listing`（`GET /api/v1/market/search`）。

---

### 4.3 市场中心 `/market`

功能：查询股票行情和财务数据（左侧边栏「行情」）。

> 美股（yfinance）支持已移除（2026-12-23 配置清理）；当前面向 A 股（6 位数字代码）。

**页面功能**：
- 股票搜索（代码/名称，300ms 防抖）+ 日/周/月 K 线（MA5/MA20、成交量、dataZoom）
- 最新收盘/最高/最低/均价摘要卡片与涨跌幅
- 营收趋势、净利润趋势柱状图（金额按「亿/万」展示，负值标红并带负号）
- 「刷新行情」按钮：手动触发该股票行情拉取入库（不再自动补采）

**A股数据** (6位数字代码, 如 `600519` 茅台):

无外部数据库依赖——akshare 子进程直连采集，结果落 PG 缓存（缓存未命中先返回空并后台补采）:
```
GET  /api/v1/market/prices/600519?limit=520            # 日K线（PG 缓存优先；未命中立即返回空并后台补采）
POST /api/v1/market/prices/600519/ingest               # 同步拉取并落库（前端「刷新行情」）
GET  /api/v1/market/search?query=茅台                   # 搜索股票（market.stock_listing）
GET  /api/v1/market/financials/600519                  # 财务指标（缓存未命中立即返回空并后台补采）
GET  /api/v1/market/freshness/dashboard                # 数据新鲜度总览与预警
```

> 行情/财务采集链：PG 缓存优先，未命中走 akshare 子进程（新浪/Eastmoney；A 股历史日线统一走 `market/price_history.py`），可配云端 MCP 兜底（`AKSHARE_CLOUD_MCP_URL`）。
> 行情/财务接口缓存未命中时立即返回空，由后台协程补采（两者都有 24h 负缓存，无数据票不会反复触发子进程），稍后重查即可看到入库数据；也可在行情页点「刷新行情」立即同步拉取。
> 数据新鲜度摘要见 `GET /api/v1/market/freshness/dashboard` 与系统聚合 `GET /api/v1/system/status`（调度 + 选股调度 + 新鲜度）；当日更采集失败时记为 `error`。
> 比率与估值分位端点、`/market/info`、`/market/profile/*` 已随七次简化删除（2026-11-26）；数据覆盖矩阵 `/market/freshness/coverage` 已随 2026-12-22 下线删除。

---

### 4.4 文档中心（已退役，2026-12-22）

`/documents` 前端页面、`document` 模块、上传/索引/状态 API 与 `document` schema 全部删除；相关工具归档至 `backend/tools/archive/`。

---

### 4.5 知识中心（已退役，2026-12-22）

`knowledge` 模块、Qdrant 向量库、BM25 检索与 embedding 依赖全部删除；审计意见/诉讼检查随之移除，事实检查仅保留财务类四项。相关工具归档至 `backend/tools/archive/`。

---

### 4.6 AI 能力（内嵌于各模块）

> **LLM / Embedding 已全面退役**：AI 中心（2026-11-24）、知识库问答（2026-11-26）、文档索引 embedding 与向量检索（2026-12-22）均已删除。系统全链路零 LLM、零 embedding。

### 共享组件

| 组件 | 用途 |
|------|------|
| StockSearch.vue | 可复用股票搜索下拉 (v-model, 300ms防抖, 键盘导航) |
| StockChart.vue | ECharts K 线图（`echarts/core` 按需引入；MA5/MA20/成交量/dataZoom） |
| FinancialBars.vue | 财务趋势柱状图（营收/净利润，单位亿/万、负值绝对值宽度与标红） |
| Sidebar.vue | 侧边栏导航（智能选股/行情/数据采集/系统状态 + 主题切换）；未知路由由 `views/NotFound.vue` 兜底 |

### 类型系统

前端视图使用 `src/stores/api.ts` 中手写的 TypeScript 接口。OpenAPI 类型生成管线已随七次简化删除（`openapi.json` 过时且无消费方，2026-11-26）。

---

### 4.7 数据采集 `/collect`

功能：把散落在 `backend/pipeline/`（调度任务）与 `backend/tools/`、`backend/scripts/` 的采集脚本集中展示与触发（左侧边栏「数据采集」）。任务注册表在 `backend/collect/registry.py`，只登记采集/入库/回补任务，前端不能传入任意命令或参数。

- **日更 / 调度任务**：统一日更管道（`daily_pipeline`）、行情日更（`market_data_update`）、财务数据刷新（`financial_data_update`），显示下次自动运行时间与最近一次结果
- **采集脚本**：证券列表与上市/退市日期、新浪行业分类、申万一级行业分类、申万行业分类历史、历史财务全量回补、TTM 报告期财务回补、红旗数据回填、回测报告期财务预补全、行情日更（脚本入口）；点击「运行」后用后端虚拟环境 Python 后台子进程执行，实时日志抽屉展示 stdout/stderr，可取消
- **手动脚本**：行情价表整表重建（`rebuild_price_table.py`，涉及换表）只展示分步命令与复制按钮，须在终端手动执行
- 长耗时任务启动前有确认弹窗；同一任务运行中不可重复启动（不同任务可并行）；运行记录持久化到 `core.collect_runs`（后端重启后仍可查历史运行与日志尾，详情 `output` 从 `log_tail` 恢复）；运行中日志内存实时缓冲最近 400 行，终态/关闭时写入限长 8000 字符日志尾；状态新增「已中断」（`interrupted`，启动残留或优雅关闭时标记）
- 应用启动自动收敛上次遗留的活跃选股 run（`failed`，原因「服务重启中断」）与残留采集 run（`interrupted`），无需手工执行复位脚本；优雅关闭会终止运行中的采集子进程并落 `interrupted`、取消后台任务、把残留活跃选股 run 落 `failed`（原因「服务关闭中断」）；`tools/reset_stuck_runs.py` 保留作手工兜底

**API**:
```
GET  /api/v1/collect/tasks                 # 分类 + 任务清单（含最近运行摘要、下次运行时间）
POST /api/v1/collect/tasks/{task_id}/run   # 后台启动 → 202 运行记录；运行中 409；手动脚本 422；未知 404
GET  /api/v1/collect/runs?limit=20         # 最近运行记录（不含日志）
GET  /api/v1/collect/runs/{run_id}         # 单次运行详情（含实时日志 output）
POST /api/v1/collect/runs/{run_id}/cancel  # 取消运行中的脚本（调度任务不可中断 → 409）
```

---

### 4.8 系统状态 `/system` 与调度

功能：查看调度器状态、定时任务与数据新鲜度（只读；手动触发通过 API 或选股页按钮）。

**定时任务** (需 `SCHEDULER_ENABLED=true` 才自动运行):
| 任务名 | 默认时间 | 功能 |
|--------|---------|------|
| `daily_pipeline` | 工作日 18:00 (`DAILY_PIPELINE_SCHEDULE`) | 统一日更管道：行情日更 → 财务刷新 → 写 freshness → 定时选股（默认 `financial,value`） |
| `outcomes_backfill` | 工作日 8:00 (`OUTCOMES_BACKFILL_SCHEDULE`) | 前瞻跟踪 outcome 回填（1/3/6 个月真实收益与超额） |

> 子步骤 `market_data_update` / `financial_data_update` / `screener_schedule` 不再各自挂 cron，仍可经 `POST /api/v1/scheduler/run/{job_name}` 手动触发；`outcomes_backfill` 同样可手动触发。同一任务正在运行时，手动触发返回 `409`（定时触发则跳过），不会并发重跑；错过触发后 5 分钟（`misfire_grace_time=300`）内仍允许补跑。

**API**:
```
GET  /api/v1/system/status              # 一次返回：scheduler + 选股调度 + freshness 摘要（系统页使用）
GET  /api/v1/scheduler/status           # 调度器运行状态、任务下次运行时间、last_results
POST /api/v1/scheduler/run/{job_name}   # 后台协程手动触发 → 202 {"status":"queued"}；未知 job 404；运行中 409
```
> `POST /api/v1/scheduler/run/{job_name}` 不再阻塞等待任务结束；完成后可在 `GET /api/v1/scheduler/status` 的 `last_results` 或后端日志查看结果。

---

### 4.9 智能选股 `/screener`（2026-10-24；2026-11-25 深判退役；2026-12-23 事实检查收敛为财务四项）

功能：预设标准库驱动的全市场选股，产出 **Markdown 价值推荐清单**。预设是唯一运行入口（freeform 模式已删除）。运行链路零 LLM，选股读取本地快照表 `market.stock_snapshot` 最近交易日（不再实时抓外网快照），通常 1–2 分钟；首次使用前须先跑过一次行情日更。同一时刻只允许一个进行中的运行。

**当前 8 套内置预设（只读）**（2026-12-25 P0 v9 三窗口回测证据重裁）：
- **可勾选（7 套，`is_active=true`）**：
  - 证据 `verified`（三窗口超额全正）：深度价值、金融价值、银行价值、高成长
  - 证据 `neutral`（三窗口方向不一致）：核心资产、周期反转、保险价值
- **已证伪/灰态不可勾选（1 套，`is_active=false`）**：质量价值 GARP（证据 `failed`，三窗口超额全负）；页面仍显示以便保留「已被数据否决」的信息
- 首次进入页面默认勾选全部「可勾选」的内置预设（当前为上述 7 套）。

**运行方式（预设模式）**：
1. 打开 `/screener`，选择股票池与预设（卡片展示规则摘要与证据徽标；灰态预设不可选）
2. 组合方式固定为 union（命中任一预设即进入候选，按命中数→得分→市值排序）；股票池可选 `all` / `main` / `chinext` / `star`（非法值 API 返回 422）
3. 点击「开始筛选」→ 前端每 3 秒轮询运行状态（`pending` 排队中 / `screening` 初筛中 / `completed` 已完成 / `failed` 失败）→ 完成后自动刷新报告、数据质量与历史运行
4. 默认候选上限 `candidate_limit=50`（可由预设规则覆盖），单行业上限 `SCREENER_MAX_PER_INDUSTRY=8`；股票池卫生过滤默认剔除 ST/*ST/退市、停牌/无行情、换手率 <0.05%、总市值 <10 亿的股票

**页面功能**：
- **开始筛选卡片**：股票池下拉、预设多选/全选/清空、触发按钮与当前运行状态（候选/推荐数）
- **数据质量卡片**：最新财务期与股票数、7 个关键指标覆盖率（`roe` / `revenue` / `net_income` / `operating_cash_flow` / `total_assets` / `roic` / `fcff`）、行情覆盖（≥200 根日线）与最新行情日期、告警。首次冷启动查询可能较慢（曾观测约 75 秒），随后约 4 秒。新环境空库请按「全新环境从零就绪」初始化并对照合格标准验收；注意 `prices.companies=0` 时不会触发行情覆盖告警，需同时确认公司数已 >0，且本卡片不检查行业表覆盖率
- **报告视图**：首页只保留一行「最新报告」入口（运行号/时间/候选与推荐数 +「查看最新报告」按钮，数据来自 `GET /api/v1/screener/latest-report` 与历史运行列表），点击进入独立报告页 `/screener/runs/{run_id}/report`；点击历史运行的「报告」也会进入该页（含返回清单与查看候选明细入口）。Markdown 报告包含：概览 → 推荐列表 → 逐股三段结构（量化筛选 → 事实检查 → 不推荐/存疑原因）→ 标准吻合度说明 → 附表（未通过标准 / 数据不足 / 判定失败（如有） / 因数据缺失被排除 / 股票池卫生过滤）。若同口径存在上一轮运行会附「较上一轮」对比；若前瞻跟踪已有到期 outcome，会附「历史命中率（同口径往轮推荐，前瞻跟踪）」1/3/6 个月跑赢比例、平均超额与平均收益。推荐股标注命中预设及回测证据分层（`verified` / `neutral` / `failed`）
- **定时任务卡片**：展示管道 cron、定时预设与下次运行时间，提供「立即运行定时选股」（后台执行，失败只写日志/历史，无推送）
- **历史运行**：表格展示时间/状态/候选/推荐，每行可查看「报告」（跳转独立页面 `/screener/runs/{run_id}/report`）与「明细」（跳转独立页面 `/screener/runs/{run_id}`）；表格底部分页（每页 10 / 20 / 50 条可选，默认 10 条，显示总条数），按 `limit`/`offset` 调用 `GET /api/v1/screener/runs` 服务端分页
- **候选结果明细页**（`/screener/runs/{run_id}`）：逐只展示代码/名称/结论标签（推荐 / 未通过 / 数据不足 / 判定失败）、行业、现价、理由或错误；运行未结束时每 3 秒轮询，完成后可跳转该运行的报告页

**判定规则**：确定性初筛（量化规则 + 行业隔离 + 候选截断）→ `fact_checks` 四项财务事实检查（现金覆盖 / 应收增速背离 / 存货增速背离 / 商誉占净资产；质押检查与审计意见/诉讼检查已下线）。金融口径（银行/保险/券商）不适用项返回 `exempt`（视同通过）而非 `not_found`；背离检查带小基数占比护栏（应收默认 <5%、存货默认 <10% 总资产不判，阈值可由检查项 `ratio_floor` 覆盖）。判定合成：任一事实 fail → `reject`；否则任一 not_found → `insufficient`；其余 → `recommend`。运行明细中「置信度」列与 `confidence` 字段已删除（迁移 `d5c1a9b3e7f2`）。

**API**：
```
GET  /api/v1/screener/metrics                    # 标准化指标（估值/质量/因子/银行保险）
GET  /api/v1/screener/presets                    # 预设列表（默认 include_inactive=true，返回全部含已证伪；只读）
POST /api/v1/screener/runs                       # Body: {"mode":"presets","pool":"all","preset_ids":[...],"combine":"union"}
                                                 # 201 {id,status,criteria_hash,mode,combine}；已有运行 409；非法字段/不存在预设 422
GET  /api/v1/screener/runs?limit=50&offset=0     # 运行历史（最新在前；limit 1..200，返回 total/limit/offset/runs）
                                                 # report_path 返回相对 backend/ 路径，如 screener/reports/2026-12-24-xxxxxxxx.md
GET  /api/v1/screener/runs/{id}                  # 运行详情（含逐只确定性判定；不存在 404）
GET  /api/v1/screener/runs/{id}/report           # Markdown 报告
GET  /api/v1/screener/latest-report              # 最近一次 completed 运行的报告（无则 404）
GET  /api/v1/screener/schedule                   # 定时快照（管道 cron/预设/下次运行）
POST /api/v1/screener/schedule/run               # 后台立即运行一轮定时选股 → 202 {"status":"queued"}；已在运行 409
GET  /api/v1/screener/data-quality               # 财务期/指标覆盖/行情覆盖与告警
```

> **2026-11-25 已删除的端点**：`POST /runs/{id}/cancel`（运行取消）、`/runs/{id}/portfolio*` 与 `/portfolios/*`（组合/再平衡）、`/runs/{id}/performance*`（表现跟踪/快照）、`/backtests*`（回测交互路由——回测脚本 `backend/tools/run_backtest_queue.py` 直调纯函数）、`GET /runs/{id}/diff`（变化日报）、`GET /runs/{id}/export`（CSV 导出）、`POST /runs/{id}/watchlist`（自选推送）。
> **2026-11-26 七次简化已删除**：`GET /scheduler/tasks` 与 `POST /scheduler/tasks/{id}/retry`（持久任务队列退役，后台改协程直跑）；`GET /events*`（事件查询 API）；`POST /market/profile/{ticker}/ingest`、`GET /market/info/{ticker}`、`GET /market/stock-profile/{ticker}`（概况摄取链）；`GET /market/ratios*`（比率与估值分位）。
> **2026-12-22 已删除**：`GET /companies`、`/documents*`、`/knowledge*`、`GET /market/freshness/coverage`（覆盖矩阵）。

> 全流程通常 1–2 分钟（全市场快照 + 财务补采 + 事实检查确定性判定，无 LLM 调用）。报告落 `backend/screener/reports/YYYY-MM-DD-<run_id前8>.md`。
>
> **数据来源**：业绩报表（`stock_yjbb_em`）提供 ROE/毛利率/净利率/EPS/营收与净利同比；资产负债表与现金流（`stock_zcfz_em`/`stock_xjll_em`）提供规模、负债率与经营现金流；流动/速动比率与三项周转率来自东财 F10 主要指标（`RPT_F10_FINANCE_MAINFINADATA`）。缺失指标会在初筛前按需补采。
>
> ⚠️ **数据时效**：筛选基于最近入库的行情与财务数据，报告概览会标注「财务数据截至 YYYYQn」与「快照时间：本地快照（交易日 YYYY-MM-DD）」。行情日更与财务刷新由统一日更管道 `daily_pipeline` 在工作日 18:00 依次执行（`DAILY_PIPELINE_SCHEDULE`），完成后自动触发定时选股；成功/失败均写市场级 `data_freshness`（`__MARKET__`）。行情日更解析全市场快照后经数据契约校验（`market/contracts.py`）、原始落盘与 `market.ingest_runs` 审计，同事务写 `stock_prices` 与 `stock_snapshot`；空响应/行数不足/契约拒绝不会发布消费表，并记 freshness `error`，同日重跑会重抓并覆盖纠正当日 bar。也可随时用「数据质量」卡片或 `GET /api/v1/screener/data-quality` 检查覆盖与告警。

---

## 五~九、后端开发详情

> 数据库/迁移/种子数据、API 参考、配置与 .env、MCP 工具等后端单侧内容已移至 **[`backend/README.md`](backend/README.md)**。

---

## 十、常见问题

### Q: 后端启动后 `/health` 返回 503 `degraded`
说明数据库不可用。先确认 Docker 容器健康（`start-dev.cmd` 会等待 Postgres healthy 后再迁移/启动）:
```powershell
docker compose -f docker/docker-compose.yml ps
Invoke-RestMethod http://127.0.0.1:8000/health
```
再检查 `backend/.env` 的 `DATABASE_URL` 和 `docker logs airesearch-postgres`。注意错误处理健康检查路径是根路径 `/health`（不是 `/api/v1/health`）。

### Q: 智能选股失败「本地无全市场快照（market.stock_snapshot 为空）」
选股不再实时抓外网，而是读取行情日更写入的本地快照。先运行一次行情日更：
`Invoke-RestMethod -Method Post http://127.0.0.1:8000/api/v1/scheduler/run/market_data_update`（或等 18:00 `daily_pipeline`），确认 `market.stock_snapshot` 有行后再触发选股。若行情日更被拒绝，查 `market.ingest_runs` 最近 `dataset='market_snapshot'` 行的 `status/error_message`；常见原因是快照残缺（行数不足/字段覆盖率低）或外网无法访问。原始落盘默认保留 90 天，清理用 `tools/prune_raw_landing.py --dry-run` / `--days 30`。

### Q: 后端重启后选股/采集运行状态变「失败（服务重启中断）」或「已中断」
这是正常的启动恢复：上次进程遗留的 `pending` / `screening` 选股运行会标为 `failed`（原因「服务重启中断」，释放并发触发锁），残留 `running` 采集运行标为 `interrupted`；两者都会写 `core.event_log` 审计。直接重新触发即可，无需手工删表；`tools/reset_stuck_runs.py --apply` 仅作为兜底工具保留。

### Q: Redis 连接超时
把 `backend/.env` 中 `REDIS_URL` 改为 `redis://127.0.0.1:6380/0` 后重启后端即可。Redis 只作查询缓存，故障不会阻塞选股（快照来自本地表），无需备份。

### Q: 新环境启动后所有数据都是空的 / 日志提示 `AKSHARE_MCP_DIR not configured`
说明 akshare 子进程数据层不可用。按「全新环境从零就绪」完成：① 创建 `.akshare_mcp\.venv` 并安装 akshare；② 在 `backend/.env` 用**绝对路径**配置 `AKSHARE_MCP_DIR`；③ 依次跑证券列表、行业、历史日线脚本。注意日常 `daily_pipeline` 只更新最近交易日快照，不会补全空库的历史行情。

### Q: 智能选股页「金融价值 / 银行价值 / 保险价值」筛不出候选
通常是 `market.stock_industry` 为空导致 `sector=unknown`，金融/银行/保险行业范围过滤把所有股票排除。按「全新环境从零就绪」第 4 步 (2) 在 `backend` 目录设 `$env:PYTHONPATH="."` 与 `PG_*`，依次运行 `scripts\ingest_industry_sina.py`（新浪补全）和 `scripts\ingest_industry_sw.py`（申万覆盖为主），再用 psql 确认 `market.stock_industry` 有约 5,000 行。

### Q: 数据质量卡片显示行情覆盖 0 却没有任何告警
空库时 `market.stock_listing` 为空 → `prices.companies=0`，`data-quality` 只在 `company_count > 0` 时判断「行情覆盖偏低」，所以只会出现「财务指标库为空」。请同时检查 `prices.companies` 是否为 5,000+，并完成证券列表与历史日线初始化；也不要只看 `warnings` 判断就绪。

### Q: A股数据无法获取
A 股采集走 akshare 子进程直连（无外部数据库依赖）。排查：
1. `AKSHARE_MCP_DIR` 默认空（未配置时子进程层禁用），需在 `backend/.env` 用绝对路径指向本机 `.akshare_mcp` 目录（新环境创建与验证见「全新环境从零就绪」第 2 步），并确保 `uv` 命令可用（子进程用 `uv run --directory ...` 执行）
2. 网络可访问 Tencent/Sina/Eastmoney 数据源；可配 `AKSHARE_CLOUD_MCP_URL` 作为云端兜底（留空禁用）
3. 失败时看后端日志中 `[akshare]` 前缀 warning（含各层失败原因）；行情/财务缓存未命中时接口会先返回空并后台补采，稍后重查即可

### Q: 前端页面空白
1. 检查后端: `Invoke-RestMethod http://127.0.0.1:8000/health`（应返回 `status=ok`）
2. 确认打开的是 `http://localhost:5173`；访问未知路径会显示 404 兜底页
3. 清除浏览器缓存（Ctrl+Shift+R）后重启前端

### Q: SOCKS 代理环境变量干扰
后端入口 `api/app.py` 会在导入任何 httpx 依赖前自动执行 `clean_proxy_env()`（清除 `ALL_PROXY/HTTP(S)_PROXY` 等并设置 `no_proxy=localhost,127.0.0.0/8,::1`），直接用 uvicorn 启动通常无需手动加前缀。独立脚本直接调用适配器时，需在脚本入口调用 `clean_proxy_env()` 或清空代理环境变量。

### Q: 如何完全重置项目
```powershell
# 1. 停止所有服务（关闭 uvicorn/vite 窗口，或按端口停止；并删除数据卷）
docker compose -f docker/docker-compose.yml down -v
Get-NetTCPConnection -LocalPort 8000,5173 -State Listen -ErrorAction SilentlyContinue |
  ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }

# 2. 重新安装前端依赖
cd frontend
Remove-Item -Recurse -Force node_modules
npm install

# 3. 重新启动（一键脚本会自动等 Postgres 健康并执行迁移）
cd ..
.\start-dev.cmd
```
需要手动迁移时：`cd backend && $env:PYTHONPATH="." && .venv\Scripts\python.exe -m alembic upgrade head`。

### Q: Docker镜像拉取失败
```powershell
# 检查Docker代理配置
docker info | Select-String -Pattern proxy

# 如需绕过代理拉取（compose 仍使用历史镜像名 pgvector/pgvector:pg16，实际只用普通 PostgreSQL，不依赖 pgvector 扩展）
docker pull pgvector/pgvector:pg16
```

---

## 十一、价值筛选标准流程 (实践指南)

```
┌─────────────────────────────────────────────────────────────┐
│  1. 确保数据底座就绪                                        │
│     数据质量卡片或 GET /api/v1/screener/data-quality        │
│     （行情覆盖 / 财务期 / 关键指标覆盖）                    │
└─────────────────────────┬───────────────────────────────────┘
                          ↓
┌─────────────────────────────────────────────────────────────┐
│  2. 运行筛选                                                │
│     POST /api/v1/screener/runs                              │
│     Body: {"mode": "presets", "pool": "all",                │
│            "preset_ids": [...], "combine": "union"}         │
│     仅可勾选 is_active=true 预设（1 个已证伪预设灰态）      │
│     （工作日 18:00 日更管道完成后也会定时自动运行）        │
└─────────────────────────┬───────────────────────────────────┘
                          ↓
┌─────────────────────────────────────────────────────────────┐
│  3. 看报告与判定                                            │
│     报告落 backend/screener/reports/                        │
│     GET /api/v1/screener/latest-report 取最新报告           │
│     GET /api/v1/screener/runs?limit=50&offset=0 看历史      │
│     逐只确定性结论：推荐/未通过/数据不足（逐股三段结构）    │
└─────────────────────────┬───────────────────────────────────┘
                          ↓
┌─────────────────────────────────────────────────────────────┐
│  4. 跟踪                                                    │
│     历史运行表查看历轮报告/明细；报告含「较上一轮」对比     │
│     与「历史命中率」（outcomes_backfill 回填 1/3/6 月收益） │
│     （公司中心已退役，自选维护功能随之删除）                │
└─────────────────────────────────────────────────────────────┘
```

---

## 十二、代码目录结构

详见 **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)**（§3 模块清单 / §6 前端架构）、[backend/README.md](backend/README.md) 与 [frontend/README.md](frontend/README.md)。

---

## 十三、完整操作工作流 (Walkthrough)

以下从零开始的端到端操作流程，适用于新用户快速上手：

### Step 1 — 准备股票数据

> 公司中心已退役（2026-12-22 彻底删除），无需手动创建公司——股票池与数据来自市场中心采集（akshare 全市场快照/公告）。

### Step 2 — 查看行情

**页面：** 左侧边栏 → 行情（`/market`）

1. 在搜索框输入股票代码或名称（如 `601398`、`工商银行`）
2. 切换日K/周K/月K，查看 MA5/MA20、成交量与缩放；上方显示最新收盘/最高/最低/均价摘要
3. 下方查看营收趋势、净利润趋势（金额按亿/万展示）；更多财务指标可查询 `GET /api/v1/market/financials/{ticker}`
4. 若无行情数据，点图表右上角「刷新行情」拉取入库后重查

### Step 3 — 运行智能选股（核心）

**页面：** 左侧边栏 → 智能选股（访问 `/` 会自动跳转 `/screener`）

1. 「数据质量」卡片确认行情/财务覆盖无告警（首次加载可能较慢）；确认已跑过行情日更（本地快照存在）
2. 选择股票池（默认全市场）与预设：首次进入默认勾选 7 套可勾选预设；灰态的 1 套已证伪预设（质量价值 GARP）不可勾选
3. 点击「开始筛选」→ 等待约 1–2 分钟（本地快照 + 财务补采 + 事实检查确定性判定，无 LLM 调用）
4. 完成后查看推荐报告（含逐股量化筛选/事实检查/不推荐或存疑原因）与历史运行中的「明细」
5. 回测验证用离线脚本 `backend/tools/run_backtest_queue.py`（只读本地 PG，结果落 JSON；历史日线缺失可用 `backend/tools/rebuild_price_table.py` 重建）。v9 三窗口（`--tag v9main` / `v9w2015` / `v9w2018`，`--end 2026-12-15 --skip-financial`）已完成并通过 `verify_backtest_acceptance.py` 门槛 1–5，预设证据见上；汇总可用 `summarize_backtest.py --tag ...` 重建

### Step 4 — 跟踪与行动

- 历史运行表：查看历轮报告/明细（逐只确定性判定）
- 报告尾部（数据满足时）含「较上一轮」新增/移出/连续推荐对比，以及「历史命中率」1/3/6 个月跑赢基准比例、平均超额与平均收益
- 前瞻收益由 `outcomes_backfill` 工作日 8:00 自动回填（也可用 `POST /api/v1/scheduler/run/outcomes_backfill` 手动触发）

---

*本文档随项目迭代更新. 最后更新: 2026-12-25*
