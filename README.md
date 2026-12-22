# AI Research OS

> **Screener First, not AI First** — 数据与规则管筛选，全系统零 LLM、零嵌入模型、零向量库。

一个个人价值投资筛选器：行情/财务数据 → 预设量化初筛 → 事实检查确定性判定 → **每日自动产出 Markdown 价值推荐清单（股票 + 理由）**。运行链路纯规则确定性，单轮 ≤2 分钟。

> **2026-11-24 项目瘦身**：已删除研究中心（research）、投资组合（portfolio）、AI 中心（prompt 模板）、仪表盘（dashboard）四个模块的代码，聚焦价值筛选核心链路。数据库表与迁移历史保留（回捡请 `git revert`）。裁剪设计见 `docs/archive/superpowers/specs/2026-11-24-slim-to-value-screener-design.md`。
>
> **2026-11-25 二次瘦身（价值推荐聚焦）**：删除组合构建/再平衡、推荐后表现跟踪与快照、回测交互路由（回测引擎保留为脚本 `tools/run_backtest_queue.py`）、freeform 自由文本模式（预设为唯一运行入口）、运行取消、近似命中；预设只读化；新增事实检查确定性化 `screener/fact_checks.py`（审计意见/诉讼/现金覆盖三检查器，LLM 只判叙事标准）；报告改为四段投资理由结构；新增 `GET /api/v1/screener/latest-report`；前端收缩为价值推荐清单视图。设计见 `docs/archive/superpowers/specs/2026-11-24-slim-to-value-recommendation-design.md`。
>
> **2026-11-25 三次简化（深判退役）**：LLM 深判整体退役（叙事标准不再进入执行路径）、变化日报/失败告警 Webhook 全删、回测去框架化（脚本直调纯函数落 JSON）、死端点清理（CSV 导出/自选推送）、历史排查脚本归档 `backend/tools/archive/`。运行链路 = compose → 确定性初筛 + fact_checks → 三段报告 → `latest-report`，零 LLM 依赖（知识库问答除外）。设计见 `docs/archive/superpowers/specs/2026-11-25-llm-retire-simplify-design.md`。
>
> **2026-11-26 六次简化**：知识库问答退役（删 `/knowledge/ask`、`/knowledge/llm/models` 与 `core/adapters/llm.py`、`core/llm_usage.py`，全系统零 LLM，仅 Ollama embedding 保留）；公司中心退役（删 CRUD/thesis/watch API 与前端公司页，仅保留 `GET /companies` 供文档中心「关联公司」下拉）；删 `market/service/news_service.py` 与 `ScreenerBacktestRun` ORM 类（表保留）；券商口径修复（cash_coverage 支持 `exempt_financial_type` 豁免）；报告新增「较上一轮」轮次对比；confidence 字段退役（列保留恒空）；8 内置预设带证据分层元数据（`PRESET_EVIDENCE`），`SCREENER_SCHEDULE_PRESETS` 默认改 `financial,value`。
>
> **2026-12-02 优化批次（T0–T4，见 docs/plan/optimization-roadmap.md）**：删 valuation_history 孤儿表；新增前瞻跟踪闭环（`run_outcomes` 表 + 工作日 8:00 回填任务 + 报告历史命中率段）；事实检查扩至六项（新增应收/存货增速背离、商誉/净资产红旗，带小基数占比护栏，深度价值/GARP 预设已挂）；分红送转三年数据入库（`dividend_yield`/`payout_ratio` 仅注册口径未挂规则）；回测改封顶等权（单票 ≤10%）并在结果 meta 如实标注局限。
>
> **2026-12-22 下线 company / document / knowledge**：删除文档中心、知识库 RAG、公司模块壳与 `company`/`document`/`knowledge` schema；删除审计意见/诉讼检查、数据覆盖矩阵；移除 Qdrant 容器、embedding/Ollama 依赖与相关配置（依赖清单、docker-compose、前端入口同步清理）。事实检查仅剩财务类五项（现金覆盖、大股东质押、应收/存货增速背离、商誉占比）；市场搜索改查 `market.stock_listing`。知识库相关工具归档至 `backend/tools/archive/`。

## 文档

- **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** — 架构文档（模块、依赖规则、Screener 流水线、数据架构）
- **[USAGE.md](USAGE.md)** — 使用手册（启动、功能模块详解、FAQ）
- **[backend/README.md](backend/README.md)** — 后端开发文档（数据库、API、配置、AI、测试）
- **[frontend/README.md](frontend/README.md)** — 前端开发文档（技术栈、目录、类型生成）

## Architecture

```text
                User
                 │
          Screener Workspace
          (Vue 3 Dashboard)
                 │
                 ▼
          API Gateway (FastAPI)
                 │
  ┌──────────────────────────────────────┐
  │          Application Layer           │
  ├──────────────────────────────────────┤
  │  Market Center  │  Screener          │
  │                 │  确定性筛选          │
  └──────────────────────────────────────┘
                 │
  ┌──────────────────────────────────────┐
  │             Core Layer               │
  ├──────────────────────────────────────┤
  │  DB │ Cache │ Scheduler              │
  └──────────────────────────────────────┘
```

> **数据源架构**：A 股行情/财务走 akshare 子进程直连（Sina 日线/快照、Eastmoney 财务/分红/质押、Tencent 退市票重建），数据落 PG（`market` schema）；美股走 yfinance（需代理）。回测默认只读本地 PG（`market.stock_prices`），`BACKTEST_MYSQL_URL` 仅 `--pull-daily` 显式开关才用（已退役为可选）。

## 核心链路

| 模块 | 职责 | Tech |
|--------|---------------|------|
| **Market Center** | 股价、财务、估值、市场检索（无分析） | yfinance / AKShare |
| **Screener** | 48 指标 + 8 内置预设选股（预设只读、唯一运行入口）、确定性初筛 + 事实检查五项（现金覆盖/大股东质押/应收背离/存货背离/商誉，金融口径豁免）、前瞻跟踪闭环（run_outcomes 真实命中率 + 定时回填）、三段报告 + 轮次对比、`latest-report` 报告指针；无 LLM、无 Webhook、无 CSV 导出 | AKShare 纯确定性 |

> **Screener 数据管道（2026-10-22）**：全市场快照走新浪源（东财风控应对）；财务三表（业绩/资产负债/现金流）均为市场级一次调用（~5000 只/期），不再逐只拉取；流动/速动/周转/成长率走东财 F10 主要指标（`RPT_F10_FINANCE_MAINFINADATA`）分页补采。已知缺口见 Roadmap。

## Data Flow

```text
Market (全市场股票池 + 财务/行情)
  ↓
Screener (量化初筛 → 事实检查确定性判定 → 报告)
  ↓
Markdown 价值推荐清单（三段：量化筛选 / 事实检查 / 不推荐与存疑原因）
```

> 公司中心、文档中心、知识中心与数据覆盖矩阵已全部退役（2026-11-26 / 2026-12-22），相关 API、表、schema、前端页面与工具均已删除或归档。

**Dependency rule**: Dependencies go UP only. Screener depends on Market; Market never imports Screener.

## Quick Start

**Windows 一键启动（推荐）**：双击项目根目录的 `start-dev.cmd` —— 自动起依赖栈（docker）+ 后端 :8000 + 前端 :5173，各在独立窗口运行。首次使用前需完成下方的依赖安装与 `alembic upgrade head`。

```bash
# 1. Start infrastructure
make dev-db

# 2. Install backend dependencies (install uv first if not present: curl -LsSf https://astral.sh/uv/install.sh | sh)
cd backend
uv venv --python 3.13 .venv
uv pip install --python .venv/bin/python \
  "fastapi>=0.115" "uvicorn[standard]>=0.30" "pydantic>=2.0" "pydantic-settings>=2.0" \
  "sqlalchemy[asyncio]>=2.0" "asyncpg>=0.29" "alembic>=1.13" \
  "openai>=1.0" "langgraph>=0.2" "apscheduler>=3.10" \
  "redis[hiredis]>=5.0" "httpx>=0.27" \
  "structlog>=24.0" "opentelemetry-api>=1.25" "opentelemetry-sdk>=1.25" \
  "pytest>=8.0" "pytest-asyncio>=0.24" "pytest-cov>=5.0" "ruff>=0.6" "mypy>=1.11"

# 3. Create tables (migrations include builtin presets/criteria seeds)
source .venv/bin/activate
PYTHONPATH=. alembic upgrade head

# 4. Start backend
ALL_PROXY= all_proxy= PYTHONPATH=. .venv/bin/python -m uvicorn api.app:app --reload --host 0.0.0.0 --port 8000

# 5. Start frontend (separate terminal)
cd frontend
npm install   # first time only
npm run dev   # starts on http://localhost:5173
```

> **AI config**: 全系统零 LLM、零 embedding（2026-11-25 深判退役、2026-11-26 知识库问答退役、2026-12-22 文档/知识库下线）。无需配置 `OPENAI_API_KEY`、Ollama、Qdrant 或任何 embedding 变量。

Visit **http://localhost:5173** — the Screener workspace（价值推荐清单视图）.

## 当前进度

| 模块 | 完成度 | 备注 |
|------|:---:|------|
| 公司中心 | 已退役 | 2026-12-22 模块壳与表删除；公司检索由 `market.stock_listing` 提供 |
| 市场中心 | ~90% | A股行情/财务/估值 akshare 直连全链路 + 市场检索（stock_listing）+ 数据新鲜度摘要；美股 yfinance 备选 |
| 文档中心 / 知识中心 | 已退役 | 2026-12-22 删除 document/knowledge 模块、Qdrant、embedding 依赖与年报工具 |
| 智能选股 | ~97% | 42 指标（TTM 估值 + 现金流质量 + 因子深度 + 银行/保险专属）+ 8 内置预设（只读）；股票池卫生 + 行业隔离/相对排名；确定性初筛 + 事实检查五项（`fact_checks.py`：现金覆盖/大股东质押/应收背离/存货背离/商誉）；报告三段结构 + `latest-report` 指针；运行链路零 LLM（单轮 ≤2 分钟）；定时筛选 + 调度状态/立即运行；财务数据工作日定时更新 |

> 已删除模块（2026-11-24）：研究中心、投资组合、AI 中心（Prompt 模板）、仪表盘——数据库表保留，详见文首瘦身说明。2026-11-25 二次瘦身再删除：组合/再平衡、表现跟踪/快照、回测交互路由（引擎保留为脚本）、freeform 模式、运行取消、近似命中。三次简化再删除：LLM 深判（judge/judge_eval/eval 目录）、diff/notify/Webhook、回测 service 层（backtest_service/backtest_report）、CSV 导出与自选推送端点。2026-11-26 六次简化再删除：知识库问答、公司中心前端与大部分 API、`news_service.py`、`ScreenerBacktestRun` ORM 类、confidence 字段。2026-12-22 再删除：文档/知识库模块、公司模块壳与 schema、审计意见/诉讼检查、数据覆盖矩阵、Qdrant 容器与 embedding 依赖。

### 智能选股评估快照（2026-10-25）

数据底座：行情 5,313 只 / 1,137 万行（主板 2,111 只全覆盖）；财务 15 期 × 32 指标（原知识库 103 份年报已随 2026-12-22 下线下线删除）。

5 年回测（15 期，基准 −4.56%）：**金融价值 +6.89%（超额 +11.45%，3 年/5 年一致）** > 深度价值 +5.60% > 周期反转 −0.87% > 高成长 −6.90% > 核心资产 −14.92% > GARP −23.61%。

实时判定（2026-11-25 深判退役前留存）：高成长 15/46 推荐（可作候选池，部分证据偏软）、金融价值 2/10（杭州银行、青岛银行，证据为年报硬指标）、深度价值 0/50（定性标准属事实性检查，LLM 判不了——现已改为确定性判定）。

判定链路（现口径）：确定性初筛（量化规则）→ 事实检查五项（现金覆盖/大股东质押/应收背离/存货背离/商誉，`fact_checks.py`）→ 确定性判定落 `ScreenerJudgement`（历史明细仍可查）→ 三段报告。历史评估快照中的深判数据仅作存档。详见 [backend/README.md](backend/README.md)「选股数据底座与预设评估」。

总体：后端测试随两次瘦身删除了 research/portfolio/ai 及组合/表现/取消/近似命中相关用例；前端 vue-tsc/build 通过（2026-11-25 二次瘦身后验证）。改动文件 ruff 通过（仓库仍保留历史 E501 债务）。
已知缺口：①事实性标准（现金覆盖/大股东质押/应收/存货/商誉）走 `fact_checks.py` 确定性判定，审计意见/诉讼检查随知识库下线已移除；②回测为脚本直调纯函数（`tools/run_backtest_queue.py`，默认只读本地 PG，结果落 JSON），service 层已删除；③行情已覆盖 5,279 只 / 13,817,300 行（2010-01-04~2026-12-11，含 57 只退市票；`close` 不复权 / `adjusted_close` 后复权 / `outstanding_share` 流通股本）；④`valuation_history` 空表已删除（2026-12-02，估值分位裁撤，见迁移 b1c9e5a7d3f2），估值历史分位如将来重拾需重建管道。其余历史缺口见 [memory/ai-research-os-session.md](memory/ai-research-os-session.md)。

## API (when backend is running)

后端 API 前缀统一为 `/api/v1`，交互式文档见 http://localhost:8000/docs；接口速查见 [backend/README.md](backend/README.md)。

## Key Design Decisions

1. **No Knowledge Graph** — V2 upgrade path, not V1 complexity
2. **No RAG / Vector Store** — document/knowledge 链路已退役，全系统零 LLM 零 embedding
3. **No Trading Agents** — V2 feature, not now
4. **Event Log** — Write-once audit trail for process traceability
5. **Core Layer = Interfaces, not Implementations** — Protocols > concrete classes
6. **Screener First** — 2026-11-24 瘦身后首页即智能选股；数据/规则管筛选与判定，全系统零 LLM
7. ~~**AI = Capability, not Center**~~ — LLM 已全面退役（2026-11-25 深判退役、2026-11-26 知识库问答退役、2026-12-22 文档知识库退役）
8. ~~**自选列表并入公司中心**~~ — 公司中心已退役（2026-11-26），自选/Thesis 功能随之删除
9. ~~**文档表格结构化**~~ — 随文档/知识库模块一同删除（2026-12-22）

## Security Boundary

> **设计决策：本项目定位为单用户本地工具，API 默认不启用认证。** 请勿直接暴露到公网。

- 路由层未接入 JWT 认证——这是有意的 V1 决策，不是疏漏
- CORS 默认仅允许 `http://localhost:5173`（开发前端），按需在 `.env` 中扩展
- 若未来需要部署到服务器/公网，第一优先级是接入认证并收紧基础设施访问

## Roadmap

已明确放弃：multi-agent、trading agents、LangGraph DAG 工作流（单用户工具过度设计）；2026-11-24 进一步删除研究中心/投资组合/AI 中心/仪表盘，聚焦价值筛选。

核心数据原则（2026-12-22）：**市场中心是数字唯一事实源**；原「接口管数，PDF 管事」的文档/知识库链路已随模块下线删除。

当前方向（分析师优先级排序）：

| 方向 | 状态 | 内容 |
|---|---|---|
| ~~数据质量看板（覆盖矩阵）~~ | ⚰️ 2026-12-22 退役 | 覆盖矩阵 `GET /market/freshness/coverage` 与 Market 页卡片已删除（随公司/文档下线下线） |
| ~~比率层 + 历史分位~~ | ⚰️ 2026-11-26 退役，2026-12-02 表删除 | 曾经：`market/ratio_service.py` 派生比率 + PE/PB 历史分位（`/market/ratios*`）。整链零消费（CompanyDetail 卡片随公司中心退役），已随七次简化删除；`valuation_history` 空表 2026-12-02 删除（迁移 b1c9e5a7d3f2） |
| ~~覆盖矩阵定性维度~~ | ✅ 2026-10-15 | 矩阵新增定性列：已索引文档含 mda/risk 切片 → ok；仅已索引 → partial；无 → missing；纳入 worst_health |
| ~~预设标准库（Screener v1.5）~~ | ✅ 2026-10-24 | 42 指标（TTM 估值 + 现金流质量 + 因子深度 + 银行/保险专属）+ 8 内置预设（含银行/保险价值）+ 组合模式；股票池卫生；申万行业分类与金融行业隔离；回测风险指标（Sharpe/Sortino/Calmar/年化超额） |
| ~~项目瘦身聚焦价值筛选~~ | ✅ 2026-11-24 | 删除 research/portfolio/ai/dashboard 四模块代码，数据库表保留；文档同步更新 |
| ~~二次瘦身：价值推荐聚焦~~ | ✅ 2026-11-25 | 删组合/再平衡、表现跟踪/快照、回测交互路由（引擎保留为脚本）、freeform 模式、运行取消、近似命中；预设只读化；新增 `fact_checks.py` 确定性事实检查、报告四段投资理由结构、`GET /screener/latest-report`；前端收缩为价值推荐清单视图 |
| ~~三次简化：深判退役~~ | ✅ 2026-11-25 | 删 LLM 深判（judge/eval）、diff/notify/Webhook、回测 service 层、CSV 导出与自选推送端点；报告改三段（量化筛选/事实检查/不推荐与存疑原因）；运行链路零 LLM、单轮 ≤2 分钟；历史排查脚本归档 `backend/tools/archive/` |
| ~~六次简化：问答与公司中心退役~~ | ✅ 2026-11-26 | 删知识库问答（全系统零 LLM，仅 embedding 保留）、公司中心（仅留 `GET /companies`）、`news_service.py`、`ScreenerBacktestRun` ORM 类（表保留）、confidence 字段（列保留恒空）；cash_coverage 券商口径豁免（exempt）；报告新增「较上一轮」轮次对比；预设证据分层（`PRESET_EVIDENCE`）；`SCREENER_SCHEDULE_PRESETS` 默认改 `financial,value` |
| ~~七次简化：infra 退役与死链清理~~ | ✅ 2026-11-26 | 删 task_manager 持久任务队列（后台协程直跑）、事件查询/清理 API、比率层+估值分位整链、profile 摄取链、company_tags 空壳、openapi.json 生成链、Makefile 坏目标；测试假向量化解耦 Ollama（豁免清单收窄至 4 个日期依赖类） |
| ~~八次简化：company/document/knowledge 下线~~ | ✅ 2026-12-22 | 删三模块代码与 schema、审计意见/诉讼检查、数据覆盖矩阵、Qdrant 容器/卷、embedding/Ollama/Qdrant 等依赖；市场搜索改查 `market.stock_listing`；知识库工具归档至 `tools/archive/` |

收尾待办（小项）：`test_finalize_session` 补 mock（若仍存在）；清理历史文档中旧模块描述。

Screener 后续（2026-10-22 排序）：

1. ~~财务数据更新调度~~ ✅ 2026-10-24 — `core/financial_sync.py` 挂 APScheduler（`FINANCIAL_DATA_SCHEDULE`，工作日 3:15），三类数据源 SAVEPOINT 隔离，`/scheduler/status` 可见
2. ~~全链路真实端到端验证~~ ✅ 2026-10-22 — 深度价值 50 候选/21 推荐；高成长 106 候选（营收/净利同比规则生效）；F10 指标覆盖 98%+
3. ~~预设回测~~ ✅ 2026-10-23 — MVP 已交付：`POST /screener/backtests`（5 年季度调仓、外部 MySQL 前复权日线、akshare 历史财务按需补拉、年报口径无未来函数、近似市值声明）；结果 {summary, yearly} + Markdown 报告落盘；见 `backend/screener/backtest*.py`
4. ~~报告数据时效标注~~ ✅ 2026-10-22 — 报告概览标注「财务数据截至 2026Q2（2026-06-30）」
5. **数据源去单点** — 财务仍依赖东财；外部 MySQL 已退役为可选（`--pull-daily`）；akshare 子进程无超时控制，建议改 httpx 直连
