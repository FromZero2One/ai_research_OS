# AI Research OS 使用手册

> **Screener First, not AI First** — 数据与规则管筛选，全系统零 LLM、零嵌入模型、零向量库。

> **2026-11-24 一次瘦身**：研究中心、投资组合、AI 中心（Prompt 模板）、仪表盘四个模块代码删除（表保留）。
> **2026-11-25 二/三次简化**：组合/再平衡、表现跟踪、回测交互路由、freeform、运行取消、近似命中、LLM 深判、日报 Webhook、CSV/自选端点删除；事实检查确定性化；预设只读。
> **2026-11-26 六/七次简化**：知识库问答、公司中心 CRUD、持久任务队列、事件查询、比率估值分位、覆盖矩阵定性维度等退役。
> **2026-12-22 公司/文档/知识库下线**：删除 `company` / `document` / `knowledge` 三模块代码与 schema、审计意见/诉讼检查、数据覆盖矩阵；移除 Qdrant 容器、embedding/Ollama 依赖与相关配置；知识库工具归档至 `backend/tools/archive/`。本手册已按现架构更新。

---

## 一、项目架构

```
┌──────────────────────────────────────────────┐
│  前端: Vue 3 + Vite (localhost:5173)         │
│  后端: FastAPI (localhost:8000)              │
│  API文档: localhost:8000/docs (Swagger UI)   │
└──────────────────────────────────────────────┘
              ↓
┌──────────────────────────────────────────────┐
│  PostgreSQL 16 ← 行情/财务/行业/选股数据      │
│  Redis         ← 缓存（:6380）                │
└──────────────────────────────────────────────┘
              ↓ 数据采集（子进程直连）
┌──────────────────────────────────────────────┐
│  akshare (A股: Tencent/Sina/Eastmoney)       │
│  yfinance (美股，需代理)                     │
└──────────────────────────────────────────────┘
```

> **数据源说明**: A 股数据经 akshare 子进程直连采集（无外部数据库依赖），统一落 PostgreSQL（`market` schema）；docker-compose 仅包含 PostgreSQL、Redis。

### 核心技术栈

| 层级 | 技术 |
|------|------|
| 前端 | Vue 3, Vite, TypeScript, Element Plus, TanStack Vue Query, ECharts |
| 后端 | FastAPI, SQLAlchemy 2.0 (async), Pydantic v2, Alembic |
| 数据库 | PostgreSQL 16, Redis |
| AI | 无（全系统零 LLM、零 embedding） |
| 基础设施 | Docker Compose |

---

## 二、服务启动与停止

### Windows 一键启动（推荐）

双击项目根目录的 **`start-dev.cmd`**：自动启动依赖栈（docker compose）、后端 uvicorn（:8000）和前端 vite（:5173），各在独立命令行窗口运行（关窗口即停该服务，依赖栈保持后台）。

> 首次使用前仍需完成下方 Step 2（安装依赖）、Step 4（迁移）一次性初始化。

### 启动顺序

#### Step 1 — 启动数据库基础设施

```bash
docker compose -f docker/docker-compose.yml up -d
```

验证启动成功:
```bash
docker compose -f docker/docker-compose.yml ps
```

应有 2 个容器: `airesearch-postgres` (healthy), `airesearch-redis` (healthy)。

---

#### Step 2 — 安装后端依赖

> 推荐使用 `uv`（已安装），速度远快于 pip。首次使用需创建虚拟环境。

**方式 A — uv（推荐）：**

```bash
cd backend
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python -e ".[dev]"
```

**方式 B — pip：**

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

---

#### Step 3 — 启动后端

> **注意**: 必须从 `backend/` 目录启动 uvicorn，否则 `.env` 文件不会被加载。

```bash
cd backend
ALL_PROXY= all_proxy= PYTHONPATH=. .venv/bin/python -m uvicorn api.app:app --reload --host 0.0.0.0 --port 8000
```

> **SOCKS 代理注意事项**: 如果你本地启用了 SOCKS 代理（如 Clash），需要 `ALL_PROXY= all_proxy=` 前缀来绕过代理连接本地 PostgreSQL/Redis。Windows 必须带 `--reload`（否则 ProactorEventLoop 会触发 WinError 64 挂死）。

**启动时行为**: 后端启动会依次执行:
1. 连接 PostgreSQL 验证
2. 启动 Scheduler（如已启用）

---

#### Step 4 — 启动前端

> 前端是基于 Vue 3 + Vite 的 SPA，需要在 `frontend/` 目录下操作。

```bash
cd frontend

# 首次使用需安装依赖
npm install

# 启动开发服务器（默认端口 5173）
npm run dev
```

> **前端端口**: Vite 开发服务器默认运行在 **5173 端口**（不是 3000）。vite.config.ts 已配置 `/api` 代理到 `localhost:8000`（自动加 `/v1` 前缀），无需额外配置。

---

#### Step 5 — 配置（可选）

> **LLM / Embedding 配置均已退役**（2026-12-22）：`LLM_PROVIDER`、`OPENAI_*`、`OLLAMA_*`、`QDRANT_HOST/PORT`、`UPLOAD_DIR` 等变量已不再是应用依赖，无需配置；`.env.example` 仅保留数据库、Redis、外部数据源与调度配置。

---

### 停止服务

```bash
# 停止后端 (Ctrl+C 或 kill)
kill $(lsof -ti:8000) 2>/dev/null

# 停止前端 (Ctrl+C 或 kill)
kill $(lsof -ti:5173) 2>/dev/null

# 停止所有数据库容器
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

跑策略核心数据（行情/财务/行业/质押/选股记录/前瞻收益 run_outcomes）**全在 PostgreSQL**，
迁移到新机器时只需恢复 PG，无需从 akshare 重新拉取历史数据。

#### 1. 日常备份（backup_db.ps1）

```powershell
# 手动备份（依赖栈须在运行）
powershell -ExecutionPolicy Bypass -File backend\tools\backup_db.ps1
```

建议用 **Windows 任务计划程序**每日自动执行：操作 → 启动程序 `powershell.exe`，参数
`-ExecutionPolicy Bypass -File E:\Project\ai_research_OS\backend\tools\backup_db.ps1`，每日一次。

**恢复**（备份含 `--clean --if-exists`，直接覆盖式导入）：

```powershell
# 1) 解压（容器内自带 gunzip，宿主机没有 gzip）
docker exec -i airesearch-postgres sh -c "gunzip > /tmp/restore.sql" < backups\airesearch_YYYYMMDD_HHMMSS.sql.gz
# 2) 导入
docker exec -i airesearch-postgres psql -U airesearch -d airesearch < backups\restore.sql   # 不行则改用：
docker cp backups\restore.sql airesearch-postgres:/tmp/restore.sql
docker exec airesearch-postgres psql -U airesearch -d airesearch -f /tmp/restore.sql
# 3) 清理
docker exec airesearch-postgres rm /tmp/restore.sql
```

#### 2. 跨机器迁移（backup_pg.ps1）

```powershell
# 旧机器：备份（默认存 backups\，-BackupDir 可指定其他目录/盘符）
powershell -ExecutionPolicy Bypass -File backend\tools\backup_pg.ps1 -Action Backup
# → backups\airesearch_YYYYMMDD_HHMMSS.sql.gz（全库 gzip，实测约 780 MB）

# 新机器：先启动依赖栈，再恢复
docker compose -f docker/docker-compose.yml up -d
powershell -ExecutionPolicy Bypass -File backend\tools\backup_pg.ps1 -Action Restore -BackupDir D:\AIBackups\airesearch_YYYYMMDD_HHMMSS.sql.gz
# -BackupDir 传目录时：目录下只有一个 .sql.gz 自动识别，多个会让你选
```

**迁移后必做**：

1. `cd backend && PYTHONPATH=. alembic upgrade head` —— 校准迁移版本
2. 检查 `backend/.env` 中机器相关路径（`AKSHARE_MCP_DIR`、`BACKTEST_MYSQL_URL` 等；`BACKTEST_MYSQL_URL` 仅 `--pull-daily` 可选），按新机器实际情况修改
3. 启动后端（Windows 注意加代理清理前缀或直接用 `start-dev.cmd`）

**迁移到新机器还需（非 PG 数据）**：

| 数据 | 位置 | 处理 |
|------|------|------|
| 选股报告/回测 JSON | `backend/screener/reports/` | 直接拷贝目录 |

> 备份只覆盖 PostgreSQL；Redis 仅缓存，无需备份。

---

## 三、访问地址

| 服务 | 地址 | 说明 |
|------|------|------|
| 前端首页 | http://localhost:5173 | Vue 3 + Vite SPA (默认端口) |
| 后端API | http://localhost:8000 | — |
| API文档 | http://localhost:8000/docs | Swagger UI (交互式) |
| ReDoc | http://localhost:8000/redoc | 替代文档 |
| PostgreSQL | localhost:5432 | 用户:airesearch, 密码:airesearch_dev |
| Redis | localhost:6380 | (端口6380映射到容器6379) |

---

## 四、功能模块详解

### 4.1 智能选股首页 `/screener`

**访问地址**: http://localhost:5173 （首页即智能选股，2026-11-24 瘦身后）

全市场价值股筛选是系统的核心出口，详见下方「4.6 智能选股」。

---

### 4.2 公司中心（已退役，2026-12-22 彻底删除）

公司中心 API、前端页面、模块壳与 `company` schema 已全部删除；公司检索改查 `market.stock_listing`（`GET /api/v1/market/search`）。

---

### 4.3 市场中心 `/market`

功能:查询股票行情和财务数据。

**美股数据** (字母代码, 如 `AAPL`):

需要先采集数据到本地数据库:
```
POST /api/v1/market/prices/AAPL/ingest?provider=yfinance  # 采集1年数据到PG
GET  /api/v1/market/prices/AAPL                            # 查询采集的数据
```

**A股数据** (6位数字代码, 如 `600519` 茅台):

无需任何外部数据库——akshare 子进程直连采集，首次查询自动拉取并落 PG 缓存:
```
GET /api/v1/market/prices/600519       # 日K线数据（PG 缓存 → akshare 直连）
GET /api/v1/market/search?query=茅台    # 搜索股票（market.stock_listing）
GET /api/v1/market/financials/600519   # 财务指标(EPS/营收/ROE等, 财务摘要直连)
```

> 行情/财务采集链：PG 缓存优先，未命中走 akshare 子进程（Tencent/Sina/Eastmoney），可配云端 MCP 兜底（`AKSHARE_CLOUD_MCP_URL`）。
> 比率与估值分位端点、`/market/info`、`/market/profile/*` 已随七次简化删除（2026-11-26）；数据覆盖矩阵 `/market/freshness/coverage` 已随 2026-12-22 下线删除。

---

### 4.4 文档中心（已退役，2026-12-22）

`/documents` 前端页面、`document` 模块、上传/索引/状态 API 与 `document` schema 全部删除；相关工具归档至 `backend/tools/archive/`。

---

### 4.5 知识中心（已退役，2026-12-22）

`knowledge` 模块、Qdrant 向量库、BM25 检索与 embedding 依赖全部删除；审计意见/诉讼检查随之移除，事实检查仅保留财务类五项。相关工具归档至 `backend/tools/archive/`。

---

### 4.6 AI 能力（内嵌于各模块）

> **LLM / Embedding 已全面退役**：AI 中心（2026-11-24）、知识库问答（2026-11-26）、文档索引 embedding 与向量检索（2026-12-22）均已删除。系统全链路零 LLM、零 embedding。

### 共享组件

| 组件 | 用途 |
|------|------|
| StockSearch.vue | 可复用股票搜索下拉 (v-model, 300ms防抖, 键盘导航) |
| StockChart.vue | ECharts K 线图 (MA5/MA20/成交量/dataZoom) |
| CommandPalette.vue | ⌘K 全局命令面板 |
| Sidebar.vue | 侧边栏导航 |

### 类型系统

前端视图使用 `src/stores/api.ts` 中手写的 TypeScript 接口。OpenAPI 类型生成管线已随七次简化删除（`openapi.json` 过时且无消费方，2026-11-26）。

---

### 4.7 调度中心 `/system`

功能:查看调度器状态、定时任务状态与手动触发。

**定时任务** (需 `SCHEDULER_ENABLED=true` 才自动运行):
| 任务名 | 默认时间 | 功能 |
|--------|---------|------|
| `market_data_update` | 工作日 2:00 | 更新市场数据 |
| `financial_data_update` | 工作日 3:15 | 刷新全市场财务三表 |
| `screener_schedule` | 工作日 16:30 | 定时选股（默认 financial,value） |
| `outcomes_backfill` | 工作日 8:00 | 前瞻跟踪 outcome 回填 |

**查看调度器状态**:
```
GET /api/v1/scheduler/status            # 调度器状态(运行中/停止)
```

---

### 4.8 智能选股 `/screener`（2026-10-24；2026-11-25 深判退役；2026-12-22 事实检查收敛为财务五项）

功能：预设标准库驱动的全市场选股，产出**Markdown 价值推荐清单（三段报告：量化筛选 → 事实检查 → 不推荐/存疑原因）**。预设是唯一运行入口（freeform 模式已删除）。运行链路零 LLM，单轮 ≤2 分钟。

**运行方式（预设模式）**：
1. 打开 `/screener`，多选预设（8 套内置：核心资产/高成长/深度价值/质量价值GARP/周期反转 + 金融价值/银行价值/保险价值，只读；首次进入默认勾选全部内置预设）
2. 选组合方式：union（命中任一）/ intersection（全部命中）/ flatten（合并规则）
3. 触发运行 → 报告中每只推荐股标注命中预设

**预设管理**：内置与自建预设均只读（2026-11-25 起预设只读化，规则改动走代码/种子脚本），前端可查看规则明细。

**页面功能**：
- **数据质量卡片**：最新财务期、7 个关键指标覆盖、行情覆盖与告警（知识库字段已删除）。
- **定时任务卡片**：cron/预设/下次运行，可后台「立即运行定时选股」。
- **报告视图**：最新报告指针 `GET /api/v1/screener/latest-report`；报告为三段结构——量化筛选（数值 + 行业分位）→ 事实检查 → 不推荐/存疑原因（fact_checks not_found 项 + 缺数据项）；尾部附「较上一轮」轮次对比（新增/移出/连续推荐）与「历史前瞻命中率」段（近轮推荐 1/3/6 个月真实收益与超额，2026-12-02 起），预设标注证据分层 grade 徽标（verified/neutral/failed）与回测证据行。
- **历史运行**：按状态筛选；每行支持 报告/明细。
**运行明细**：逐只确定性判定结论（推荐/未通过/数据不足）、理由（量化命中 + fact_checks 结果）、行业、价格（「置信度」列已随 confidence 退役删除）。fact_checks 共五项确定性财务检查（现金覆盖/大股东质押/应收增速背离/存货增速背离/商誉占比；审计意见/诉讼已随知识库下线删除），金融口径（银行/保险/券商）不适用项返回 exempt（视同通过）而非 not_found；背离检查带小基数占比护栏（应收 <5%/存货 <10% 总资产不判，防同比失真误报）。

**API**：
```
GET  /api/v1/screener/metrics              # 标准化指标（估值/质量/因子/银行保险）
GET  /api/v1/screener/presets              # 预设列表（含内置，只读）
POST /api/v1/screener/runs                 # Body: {"mode": "presets", "pool": "all", "preset_ids": [...], "combine": "union"}
GET  /api/v1/screener/runs/{id}            # 运行详情（含逐只确定性判定，历史运行仍可查）
GET  /api/v1/screener/latest-report        # 最近一次 completed 运行的报告指针（404 优雅降级）
GET  /api/v1/screener/runs/{id}/report     # Markdown 报告
GET  /api/v1/screener/schedule              # 定时快照（cron/预设/下次运行）
POST /api/v1/screener/schedule/run          # 后台立即运行一轮定时选股（协程直跑，已在运行时 409）
GET  /api/v1/screener/data-quality          # 财务期/指标覆盖/行情覆盖与告警
```

> **2026-11-25 已删除的端点**：`POST /runs/{id}/cancel`（运行取消）、`/runs/{id}/portfolio*` 与 `/portfolios/*`（组合/再平衡）、`/runs/{id}/performance*`（表现跟踪/快照）、`/backtests*`（回测交互路由——回测脚本 `backend/tools/run_backtest_queue.py` 直调纯函数）、`GET /runs/{id}/diff`（变化日报）、`GET /runs/{id}/export`（CSV 导出）、`POST /runs/{id}/watchlist`（自选推送）。
> **2026-11-26 七次简化已删除**：`GET /scheduler/tasks` 与 `POST /scheduler/tasks/{id}/retry`（持久任务队列退役，后台改协程直跑）；`GET /events*`（事件查询 API）；`POST /market/profile/{ticker}/ingest`、`GET /market/info/{ticker}`、`GET /market/stock-profile/{ticker}`（概况摄取链）；`GET /market/ratios*`（比率与估值分位）。
> **2026-12-22 已删除**：`GET /companies`、`/documents*`、`/knowledge*`、`GET /market/freshness/coverage`（覆盖矩阵）。

> 全流程约 ≤2 分钟（全市场快照 + 财务补采 + 事实检查确定性判定，无 LLM 调用）。报告落 `backend/screener/reports/`。
>
> **数据来源**：业绩报表（`stock_yjbb_em`）提供 ROE/毛利率/净利率/EPS/营收与净利同比；资产负债表与现金流（`stock_zcfz_em`/`stock_xjll_em`）提供规模、负债率与经营现金流；流动/速动比率与三项周转率来自东财 F10 主要指标（`RPT_F10_FINANCE_MAINFINADATA`）。缺失指标会在初筛前按需补采。
>
> ⚠️ **数据时效**：筛选基于最近入库的财务数据，报告概览会标注「财务数据截至 YYYYQn」。财务数据由 `financial_data_update` 在工作日 3:15 自动刷新；定时选股在工作日 16:30。也可随时用「数据质量」卡片或 `GET /api/v1/screener/data-quality` 检查覆盖与告警。

---

## 五~九、后端开发详情

> 数据库/迁移/种子数据、API 参考、配置与 .env、MCP 工具等后端单侧内容已移至 **[`backend/README.md`](backend/README.md)**。

---

## 十、常见问题

### Q: 后端启动后立刻503错误
确认 Docker 容器健康:
```bash
docker compose -f docker/docker-compose.yml ps
```

### Q: A股数据无法获取
A 股采集走 akshare 子进程直连（无外部数据库依赖）。排查两点：
1. akshare 子进程 venv 存在且 `AKSHARE_MCP_DIR` 配置正确
2. 网络可访问 Tencent/Sina/Eastmoney 数据源
失败时看后端日志中 `[akshare]` 前缀的 warning（含各层失败原因）。

### Q: 前端页面空白
1. 检查后端: `curl http://localhost:8000/health`
2. 清除浏览器缓存(Ctrl+Shift+R)
3. 重启前端

### Q: SOCKS 代理环境变量干扰
如果你本地启用了 SOCKS 代理（如 Clash），本地 localhost 连接可能受影响:
- **后端正向**: 启动时加前缀: `ALL_PROXY= all_proxy= uvicorn ...`
- `.bashrc` 已添加 `export no_proxy="localhost,127.0.0.0/8,::1"`

### Q: 如何完全重置项目
```bash
# 1. 停止所有服务
docker compose -f docker/docker-compose.yml down -v
kill $(lsof -ti:5173) 2>/dev/null
kill $(lsof -ti:8000) 2>/dev/null

# 2. 重新安装前端依赖
cd frontend
rm -rf node_modules
npm install

# 3. 重新启动
docker compose -f docker/docker-compose.yml up -d
cd backend && PYTHONPATH=. alembic upgrade head
```

### Q: Docker镜像拉取失败
```bash
# 检查Docker代理配置
docker info | grep -i proxy

# 如需绕过代理拉取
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
│     Body: {"mode": "presets", "preset_ids": [...],          │
│            "combine": "union"}                              │
│     （工作日 16:30 也会定时自动运行）                       │
└─────────────────────────┬───────────────────────────────────┘
                          ↓
┌─────────────────────────────────────────────────────────────┐
│  3. 看报告与判定                                            │
│     报告落 backend/screener/reports/                        │
│     GET /api/v1/screener/latest-report 取最新报告指针       │
│     逐只确定性结论：推荐/未通过/数据不足（三段报告）        │
└─────────────────────────┬───────────────────────────────────┘
                          ↓
┌─────────────────────────────────────────────────────────────┐
│  4. 跟踪                                                    │
│     历史运行表查看历轮报告；报告尾部含「较上一轮」对比      │
│     （公司中心已退役，自选维护功能随之删除）                │
└─────────────────────────────────────────────────────────────┘
```

---

## 十二、代码目录结构

```
ai_research_os/
├── backend/
│   ├── api/app.py             # FastAPI应用工厂,所有路由注册
│   ├── core/                  # 核心基础设施
│   │   ├── config.py          # Pydantic配置(所有.env项)
│   │   ├── database.py        # 异步SQLAlchemy引擎 + get_db/managed_session
│   │   ├── container.py       # DI容器(懒加载单例)
│   │   ├── base.py            # ORM Base + TimestampMixin/UUIDMixin
│   │   ├── interfaces.py      # Protocol 接口(服务协议)
│   │   ├── exceptions.py      # 统一异常体系
│   │   ├── logging.py         # structlog配置
│   │   ├── scheduler.py       # APScheduler调度器
│   │   ├── scheduler_routes.py# 调度 API 路由(状态+手动触发)
│   │   ├── background.py      # 进程内后台协程(spawn_bg)
│   │   ├── market_sync.py     # 市场数据定时采集
│   │   ├── event_service.py / event_log.py   # 事件写入审计(只写,查询API已删)
│   │   └── adapters/          # 外部服务适配器(cache)
│   ├── market/                # 市场中心(service/+routes/子目录+domain/repositories/akshare_executor)
│   ├── screener/              # 智能选股(筛选/事实检查/报告,编排型模块,零LLM)
│   ├── alembic/versions/      # 数据库迁移脚本
│   ├── tests/                 # pytest(专用 airesearch_test 库)
│   ├── tools/                 # 运维/采集/回测脚本（archive/ 为归档）
│   └── scripts/               # 工具脚本(行业与财务回补等)
├── frontend/
│   └── src/
│       ├── main.ts            # 应用入口
│       ├── App.vue            # 根组件
│       ├── router/            # Vue Router 路由
│       ├── stores/api.ts      # TanStack VueQuery hooks(全部API调用集中于此)
│       ├── components/        # 共享组件(StockSearch/StockChart/CommandPalette等)
│       └── views/             # 3个页面视图(Screener/Market/System)
├── docker/
│   ├── docker-compose.yml     # 数据库基础设施(postgres/redis)
│   └── init.sql               # schema初始化
├── start-dev.cmd              # Windows一键启动(依赖栈+后端+前端)
├── USAGE.md                   # 本文档
└── README.md
```

> 2026-11-24 删除 `research/`、`portfolio/`、`ai/`、`dashboard/`；2026-12-22 删除 `company/`、`document/`、`knowledge/`（回捡 `git revert` 对应提交/迁移）。

---

## 十三、完整操作工作流 (Walkthrough)

以下从零开始的端到端操作流程，适用于新用户快速上手：

### Step 1 — 准备股票数据

> 公司中心已退役（2026-12-22 彻底删除），无需手动创建公司——股票池与数据来自市场中心采集（akshare 全市场快照/公告）。

### Step 2 — 查看行情

**页面：** 底部导航 → 行情

1. 在搜索框输入股票代码 `601398`（或 `AAPL` 等），回车
2. 查看 K 线图（日线数据）
3. 下方财务指标：ROE、净息差、不良率、拨备覆盖率等

### Step 3 — 运行智能选股（核心）

**页面：** 首页 `/` → 智能选股

1. 「数据质量」卡片确认行情/财务覆盖无告警
2. 预设模式：勾选预设（如 金融价值/深度价值）→ union → 触发运行
3. 等待 ≤2 分钟（快照 + 财务补采 + 事实检查确定性判定，无 LLM 调用），查看报告与逐只结论
4. 回测验证用脚本 `backend/tools/run_backtest_queue.py`（默认只读本地 PG，结果落 JSON；仅 `--pull-daily` 才需 `BACKTEST_MYSQL_URL`）

### Step 4 — 跟踪与行动

- 历史运行表：报告/明细（逐只确定性判定）；报告尾部含「较上一轮」轮次对比

---

*本文档随项目迭代更新. 最后更新: 2026-12-22*
