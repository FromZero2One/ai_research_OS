# AI Research OS 架构文档

> 更新日期：2026-12-25（P1-2：运行态持久化与重启恢复——core.collect_runs、启动收敛、优雅关闭；P1-1：数据源解耦与数据契约；P0：质量闸门恢复、v9 三窗口回测与证据重裁）。历史决策：二次瘦身 `2026-11-24-slim-to-value-recommendation-design.md`、三次简化 `2026-11-25-llm-retire-simplify-design.md`、六次简化 `2026-11-26-deadweight-clear-analysis-quality-design.md`、七/八/九次简化 `2026-11-26-infra-deadlink-cleanup-design.md` / `2026-11-27-eighth-simplify-residual-design.md` / `2026-11-27-ninth-simplify-deadcode-design.md`；2026-12-22 三模块下线记录见 `memory/archive/ai-research-os-session-changelog.md`。

## 1. 系统定位

个人价值投资清单生成器（单用户本地工具）。核心链路：

```
数据采集 → 8 套策略量化筛选 → 事实检查确定性判定 → Markdown 价值推荐清单（每日自动）
```

设计信条：**数据与规则管筛选与判定，全系统零 LLM、零 embedding、零向量库**。筛选与判定全程确定性（相同输入必然相同输出）；运行链路零 LLM 依赖，单轮 ≤2 分钟（冒烟实测 88 秒）。

## 2. 总体架构

```mermaid
flowchart TD
    U[用户] --> FE["前端 SPA (Vue 3 :5173)<br/>Screener / Market / Collect / System"]

    FE -->|"/api/v1 + TanStack Query"| GW["FastAPI (:8000)<br/>core/container.py DI"]

    subgraph APP["应用层（2 模块）"]
        MK["market<br/>数字唯一事实源"]
        SC["screener ★核心<br/>量化筛选→事实检查→报告"]
    end

    GW --> MK & SC
    SC --> MK

    subgraph CORE["core 基础设施（地基，无业务语义）"]
        SCH["scheduler（2 个 cron）<br/>daily_pipeline 18:00<br/>outcomes_backfill 8:00"]
        BG["spawn_bg 后台协程<br/>（任务队列已退役）"]
        EVT["event_log 只写审计"]
        ADP["adapters: cache（Redis）"]
    end

    APP --> CORE

    subgraph STORE["存储"]
        PG[("PostgreSQL 16<br/>market / core / screener<br/>每模块一 schema")]
        RD[("Redis :6380 缓存")]
    end

    CORE --> PG & RD
    MK -->|akshare 子进程| AK["数据源<br/>Tencent / Sina / Eastmoney"]

    LLM["全系统零 LLM / 零 embedding（已全部退役）"]
    APP -.-> LLM
```

### 2.1 技术栈

| 层 | 技术 |
|---|---|
| 后端 | Python 3.14（pyproject ≥3.12）+ FastAPI + SQLAlchemy 2.0 (async) + Pydantic v2 + Alembic |
| 前端 | Vue 3.5 + Vite + TypeScript + Element Plus + TanStack Vue Query + ECharts |
| 存储 | PostgreSQL 16（多 schema）+ Redis :6380（缓存） |
| 数据源 | akshare 子进程直连（A股：新浪日线/快照、Eastmoney 财务/分红；历史日线统一入口 `market/price_history.py`）；回测只读本地 PG |
| AI | **无 LLM、无 embedding、无向量库（已全部退役）** |

### 2.2 依赖规则

**只允许向上依赖**（下层不知道上层）：

```
market → screener
   ↑
core（地基，无业务语义）
```

- `core/` 不 import 任何业务模块
- 路由经 DI（`core/container.py`，`Depends(get_container)`）取服务

## 3. 模块清单（backend/）

| 模块 | 职责 | 关键文件 |
|---|---|---|
| `market` | 行情、财务三表、行业分类（含历史）、上市/退市日期、数据保鲜（`stock_pledge` 表保留不再刷新）——**数字唯一事实源**；股票检索查 `stock_listing` | `service/` + `routes/` 子目录 + akshare_executor + `sources/`（适配器接缝） |
| `screener` | 价值筛选全链：量化初筛、财务事实检查、三段报告、回测、前瞻跟踪、价表重建（见 §4） | compose / screening / fact_checks / report / backtest |
| `collect` | 数据采集统一入口：登记全部采集脚本与日更任务，后台运行、实时日志、取消、运行态写穿（`/api/v1/collect/*`，前端 `/collect`） | registry / runner / store / models / routes |
| `core` | 配置、DB、调度、事件审计、Redis 缓存适配 | 见下 |

### 3.1 core/ 基础设施

| 文件 | 职责 |
|---|---|
| `config.py` | pydantic-settings，读 `backend/.env`（无任何 LLM/embedding/Qdrant 变量） |
| `database.py` | 异步引擎 + `get_db` / `managed_session` |
| `container.py` | DI 容器（懒加载单例） |
| `scheduler.py` | APScheduler 2 个 cron job：`daily_pipeline`（统一日更管道，18:00）、`outcomes_backfill`（8:00）；子步骤保留手动入口 |
| `background.py` | 进程内后台协程 `spawn_bg`（fire-and-forget，强引用防 GC）+ `active_count` / `cancel_all(timeout)`（应用关闭时取消并限时等待）——选股触发与财务接口缓存 miss 补采的统一后台执行路径 |
| `event_log.py` | `core.event_log` 只写审计（never update/delete），记录 screener.triggered/completed/failed |
| `event_service.py` | EventLogger 写入（查询/清理 API 已随七次简化删除） |
| `adapters/` | cache（Redis）；embedding / reranker / vector_store / pdf_parser 已随三模块下线删除（2026-12-22） |
| `proxy_cleanup.py` | 启动前剥离代理环境变量（否则 httpx 打不通本地服务） |

> 运行态持久化与生命周期（P1-2）：采集运行写穿 `core.collect_runs`（`collect/models.py` + `store.py`，内存仅保留实时 output 与子进程句柄）；应用 lifespan 启动时收敛残留 `screener_runs` `pending/screening → failed` 与 `collect_runs` `running → interrupted`（均写 `core.event_log`）；关闭时依次 `stop_scheduler` → `collect.runner.shutdown()`（终止子进程并落 `interrupted`）→ `background.cancel_all(timeout=5)` → `fail_active_runs("服务关闭中断")` → 关闭 Redis/engine；`tools/reset_stuck_runs.py` 保留兜底。
>
> 应用编排层已从 `core/` 拆出到 `pipeline/`：`data_pipeline.py`（统一日更管道：行情→财务→freshness→定时选股，行情失败/跳过中止，异常交调度审计）、`financial_sync.py` / `market_sync.py`（定时采集 + 市场级 freshness + 原始落盘/契约闸门/同日纠错 + `stock_snapshot` 写入）、`screener_schedule.py`（定时选股，默认 financial,value）。`market/price_history.py` 是历史日线（新浪 raw+hfq+流通股本）唯一采集/解析/落库入口，`price_service`、`backtest_data`、`rebuild_price_table` 共用；`market/snapshot.py` 是本地快照表读写与转换入口。

## 4. Screener 模块（核心）

### 4.1 筛选流水线（零 LLM）

```mermaid
flowchart LR
    A["① 规则组装<br/>compose.py: 8 套内置预设（7 启用 / 1 禁用）<br/>quant/qualitative/fact 三通道"] --> B["② 股票池卫生<br/>ST/退市/停牌/低换手/小市值"]
    B --> C["③ 量化初筛<br/>48 条种子指标（registry.py 共 51 条）<br/>行业隔离 + 单行业上限"]
    C --> D["④ 事实检查（纯同步确定性）<br/>cash_coverage /<br/>receivable_divergence /<br/>inventory_divergence / goodwill_ratio<br/>fail→reject / not_found→insufficient"]
    D --> E["⑤ 判定落库<br/>确定性 ScreenerJudgement<br/>逐只幂等"]
    E --> F["⑥ 三段报告（Markdown）<br/>筛选→事实检查→不推荐原因<br/>+较上一轮对比 + 回测徽标"]
```

```text
POST /api/v1/screener/runs（mode 必须为 presets）
  │
  ├─① 规则组装     compose.py：8 套只读内置预设 → quant_rules / qualitative / fact_checks 三通道（纯函数，零 LLM）
  ├─② 股票池卫生   ST/*ST/退市/停牌/低换手/小市值过滤（pool.py）
  ├─③ 量化初筛     48 条种子指标（registry.py 注册表共 51 条含 3 条非种子输入；估值 TTM/现金流质量/因子深度/银行保险专属）× 命中预设评估
  │               同轮跨预设共享每票指标计算缓存（每票每指标只算一次）
  │               行业隔离（工业预设排金融股；金融预设只看对应子行业）
  │               单行业上限（SCREENER_MAX_PER_INDUSTRY）
  ├─④ 事实检查     fact_checks.py 四项纯同步财务检查（确定性）：
  │               cash_coverage / receivable_divergence /
  │               inventory_divergence / goodwill_ratio
  │               应收/存货带小基数占比护栏（默认 5% / 10% 总资产，可由 check.ratio_floor 覆盖）；
  │               缺指标返回 exempt（数据缺口）；cash_coverage 支持 exempt_financial_type 豁免——券商/金融股口径不适用返回
  │               exempt（视同通过），不再集体 insufficient
  │               verdict：任一 fail→reject；任一 not_found→insufficient；exempt/pass→recommend
  ├─⑤ 判定落库     _auto_pass_judgement 确定性生成 ScreenerJudgement（无置信度列，逐只幂等落库）
  └─⑥ 三段报告     Markdown 落 screener/reports/：量化筛选（数值）→ 事实检查（exempt 显示
                  「不适用（已豁免）」）→ 不推荐/存疑原因；尾部「较上一轮」对比（同口径上一轮 completed
                  run 的推荐集：新增/移出/连续推荐）；预设标注回测证据 grade 徽标
                  GET /screener/latest-report 单指针直载
```

### 4.2 回测（脚本化，非链路）

- `tools/run_backtest_queue.py` 直调 `backtest.py` 纯函数，结果落 `screener/reports/backtest-{preset}-{date}.json`
- 数据只读本地 PG（`market.stock_prices`：`close` 不复权 / `adjusted_close` 后复权 / `outstanding_share` 流通股本 / `source` 来源（默认 `sina`）/ `adj_type` 复权口径（默认 `raw+hfq`）；13.8M 行 / 5,279 只，含 57 只退市票）；缺失时用 `tools/rebuild_price_table.py` 从新浪补建
- 口径（2026-12-14~16 修复）：调仓日 = 法定披露截止日后首个交易日（无未来函数）；估值用不复权价、收益结算用后复权价；总市值 = 收盘 × 总股本（由当期 `net_income/eps` 反推，PIT 无前视），流通市值 = 收盘 × 当日流通股本；基准 H00300 全收益
- 选股前卫生过滤（与实盘同口径）：停牌 / 低换手(<0.05%) / 小市值(<10亿) / 上市不满 1 年 / 已退市；行业按申万历史分类（`stock_industry_history`，按调仓日取当时行业）
- 起始日闸门 2010-09-01（新浪日线仅近 16 年）；复权覆盖率闸门 90%；已计佣金/印花税/滑点
- PIT 财务加载 `_load_financials_by_period` 在 `backtest_data.py`（含公告日钳制）
- ScreenerBacktestRun ORM 类已删（`screener.backtest_runs` 表保留）
- **v9 三窗口验收（2026-12-25 P0）**：`v9main`（2010-09-01~2026-12-15，49 期，基准 +3.11%）、`v9w2015`（2015-01-01~2026-12-15，36 期，基准 +0.75%）、`v9w2018`（2018-01-01~2026-12-15，27 期，基准 +3.18%）三窗口共 24 份报告；`tools/verify_backtest_acceptance.py` 硬门槛 1/2/3/5 全 PASS（门槛 3 手算误差最大 0.0000pp；门槛 4 为信息项 312 条 |单期收益|>60% 样本）。证据裁决规则：三窗口超额全正 = `verified`，全负 = `failed`，其余 = `neutral`；`failed` 默认 `is_active=False`。汇总见 `screener/reports/summary-v9main-v9w2015-v9w2018.md`（gitignore，可由 `tools/summarize_backtest.py` 重建）

| 预设 | 超额（v9main / v9w2015 / v9w2018） | grade | is_active |
|---|---|---|---|
| 深度价值 | +6.34% / +5.22% / +3.08% | verified | true |
| 金融价值 | +5.69% / +4.42% / +3.84% | verified | true |
| 银行价值 | +1.91% / +3.98% / +2.86% | verified | true |
| 高成长 | +2.44% / +7.25% / +4.77% | verified | true |
| 保险价值 | -0.40% / +1.76% / -0.95% | neutral | true |
| 核心资产 | -1.03% / +0.77% / -2.05% | neutral | true |
| 周期反转 | +0.70% / +0.05% / -0.52% | neutral | true |
| 质量价值 GARP | -2.71% / -1.40% / -5.51% | failed | false |

### 4.3 定时任务

- 统一日更管道 `daily_pipeline`（工作日 18:00，`DAILY_PIPELINE_SCHEDULE`）：行情日更 → 财务刷新 → 写市场级 `data_freshness` → 按 `SCREENER_SCHEDULE_PRESETS`（默认 `financial,value`——v9 三窗口重裁后 value 三窗口全正、financial 为非 value 三窗口全正中主窗口超额最高）筛选 → 报告落盘 → `latest-report` 指针更新；不再依赖 16:30/18:00 墙钟错序
- 行情日更失败/跳过时中止管道并把异常交调度审计（`job_failed`）；财务单族失败已隔离（freshness 记 error）不阻断选股
- 子步骤可手动触发：`POST /api/v1/scheduler/run/{market_data_update|financial_data_update|screener_schedule}`；`GET /screener/schedule` 可查状态、`POST /schedule/run` 手动触发选股；失败仅 `logger.error`（Webhook 推送已删）

### 4.4 关键设计约束

1. **确定性筛选与判定**：相同输入必然相同输出；全系统零 LLM
2. **预设只读**：内置 8 套预设经 seeds.py 定义（各带 `evidence {grade, note}` 静态元数据，不入库）+ 迁移脚本幂等重灌（`insert_builtin_seeds`：metric_defs 按 key upsert 保留外部指标与 UUID，内置预设按 `is_builtin` 刷新、自建预设保留），无 CRUD（防回测口径漂移）
3. **表保留模式**：删除功能只删 ORM 类/代码，DB 表先保留（portfolios/performance_snapshots/backtest_runs/screener_rules 等）；确认无人依赖后统一清理（2026-12-16 已删 ai/portfolio/research 等 8 张遗留表，数据备份 backups/legacy_tables_20261216.json）
4. **证据分层**：预设按 v9 三窗口回测（2026-12-25：主窗口 + 2015/2018 子窗口，`PRESET_EVIDENCE`）标注 verified/neutral/failed，报告显式标注；裁决规则：三窗口超额全正 = verified（深度价值/金融价值/银行价值/高成长）、全负 = failed（质量价值 GARP，`is_active=False` 灰态不可选，不进定时任务）、其余 = neutral（保险价值/核心资产/周期反转，仍可手动勾选）

## 5. 数据架构

### 5.1 PostgreSQL Schema（一模块一 schema）

| Schema | 表 | 状态 |
|---|---|---|
| `market` | stock_prices（pkey + uq(ticker,date) + ix(date)；`source`/`adj_type` 溯源列）, financial_metrics（PIT 公告日；uq(ticker,fiscal_year,fiscal_period,metric_name) + ix(fiscal_year,fiscal_period)）, stock_industry, stock_industry_history, stock_listing, stock_pledge（表保留，已停止刷新）, data_freshness（uq(ticker,data_type)）, ingest_runs（采集审计）, stock_snapshot（本地快照，uq(trade_date,ticker)） | 活跃 |
| `core` | event_log（只写审计，含 collect 运行终态事件）, collect_runs（采集运行持久化：run_id/task_id/kind/status/时间/exit_code/error_message/log_tail/output_truncated） | 活跃 |
| `screener` | screener_runs, screener_judgements, criteria_presets, metric_defs, run_outcomes 活跃；backtest_runs, portfolios, performance_snapshots, screener_rules 遗留表 2026-12-22 已删（备份 backups/legacy_screener_tables_*.json） | 活跃 |
| `company` / `document` / `knowledge` | 2026-12-22 迁移 `e6d2a8b4c1f3` 删除（三模块下线，原表均为空） | 已清理 |
| `research` / `portfolio` / `ai` | 已删（2026-12-16 迁移 b7d9f1a3c5e8 删除 8 张遗留表；非空数据备份 backups/legacy_tables_20261216.json） | 已清理 |

迁移：Alembic 线性链 52 版本（head `e9a3c5d7b1f2`，2026-12-25 P1-2：新增 `core.collect_runs`；上一节点 `c4e8f2a1b9d3` P1-1 新增 `market.ingest_runs` 与 `market.stock_snapshot`、`b7e4c2a9d1f6` P1-1 `market.stock_prices` 加 `source`/`adj_type` 溯源列；再上 `a9b8c7d6e5f4` P0 v9 证据重裁、`d5c1a9b3e7f2` 删 `ScreenerJudgement.confidence` 并收敛 active run 谓词、`c4f7a2d9e1b6` WP-D 种子刷新、`b8e2f4c6d1a3` S3 市场约束与索引）；无向量存储。

### 5.2 数据分工原则（2026-12-22 起）

- **定量层**：Market 中心是数字唯一事实源——所有数字来自 `market` schema（akshare 采集）
- **定性层**：已下线——原 Document/Knowledge 与审计意见/诉讼检查随 2026-12-22 三模块下线删除；事实检查仅剩财务类四项
- **指标注册表**：指标元数据、单位、快照字段、派生依赖与计算组统一由 `screener/registry.py` 注册（种子、`SNAPSHOT_FIELDS`、`valuation` 派生集合、数据质量覆盖指标、`ingest._UNIT_MAP` 均从它派生）

### 5.3 数据采集链

- 全市场快照：新浪 `Market_Center` 分页（东财风控应对）；日更解析 `name/turnover/mktcap/nmc`（万元×1e4 → 元），经 `market/contracts.py` 契约校验、原始落盘与 `ingest_runs` 审计后，同事务写 `stock_prices`（OHLCV）与 `market.stock_snapshot`（选股用），并用 `settlement` 精确回填 `adjusted_close`、从 `nmc/trade` 反推 `outstanding_share`；请求 `raise_for_status()`、字段 `_as_float` 清洗、最小行数/覆盖率校验（失败判 `empty_snapshot` / `incomplete_snapshot` / `contract_rejected` 跳过并记 freshness error）、同日重跑 `ON CONFLICT DO UPDATE` 纠正旧 bar 后重算复权
- 选股快照来源（P1-1）：选股只读 `market.stock_snapshot` 最近交易日（`screener/screening.py::fetch_market_spot(db)` → `market/snapshot.py::load_latest_snapshot`），不再内嵌外网抓取脚本或 Redis 快照缓存；无快照时显式抛 `DataSourceError` 并指引先运行行情日更（`POST /api/v1/scheduler/run/market_data_update`）
- 数据源适配器接缝（`market/sources/`）：`base.py` = `SourcePayload` + `SourceAdapter` 协议；`sina.py` = 唯一真实适配器（全市场快照）；`registry.py` = `SOURCE_PRIORITY`（`market_snapshot -> ("sina",)`）+ `fetch_with_fallback(dataset, adapters, priority=...)`（按优先级调用，失败源错误清单留给 `ingest_runs` 审计）。**新增数据源** = 新模块实现适配器（返回 `SourcePayload`）+ 在 `SOURCE_PRIORITY` 登记数据集优先级（或调用时显式传 `priority`）；`pipeline/market_sync.py` 经 `sina` 适配器取数，当前不造假其他源
- 批量写：财务/行情入库走 `INSERT ... ON CONFLICT DO UPDATE`（依赖 2026-12-23 S3 唯一约束），回测财务按 `(fiscal_year, fiscal_period)` 批量查询、`outcomes_backfill` 批量删写；报告期口径统一 `backtest.pick_financial_period`（4-30 平票取年报），`FinancialRepository.get_for_ticker` 按逻辑期间顺序排序
- 历史日线：统一入口 `market/price_history.py`（新浪 `stock_zh_a_daily`：不复权 + hfq 因子 + 流通股本；实时单票补采/批量补漏/整表重建共用）；整表重建走 `screener/price_staging.py` + `tools/rebuild_price_table.py`
- 财务三表：业绩/资产负债/现金流（市场级一次调用，~5000 只/期）
- 指标元数据、依赖与分类统一由 `screener/registry.py` 注册（种子、快照字段、派生集合、数据质量覆盖均从它派生）
- 采集执行器：全仓唯一 akshare 子进程入口 `market/akshare_executor.py`（`run_akshare` 返回 stdout/None，`run_akshare_payload` 解析 `__R__:` JSON 并失败抛 `RuntimeError`；`AKSHARE_PROLOGUE` 反风控头），`screener/ingest.py` 与 `backtest_data.py` 共用，不再有第二套 `subprocess.run`
- 数据保鲜：全市场日更/财务刷新写 `data_freshness`（`ticker=__MARKET__`，`data_type=prices|financials`；成功 `ok` + record_count，失败 `error` + error_message）；摘要查询 `GET /api/v1/market/freshness/dashboard` 与系统聚合 `GET /api/v1/system/status`（调度+选股+新鲜度一次返回）
- 财务单只补采：接口缓存 miss 经 `spawn_bg` 后台补采（独立 session，24h 负缓存防重复触发），请求立即返回空并记 freshness `error`（失败时）
- 行业：申万一级为主 + `stock_industry_history`（申万分类历史，按计入日期）；新浪补缺
- 上市/退市日期：沪深交易所名录（`stock_listing`）
- 基准：沪深300全收益 H00300（中证官方 TRI）

## 6. 前端架构（frontend/）

```
src/
├── router/            # 6 条业务路由（/screener、/screener/runs/:runId/report、/screener/runs/:runId、/market、/collect、/system）+ / 重定向 /screener + 404 兜底
├── views/             # 6 业务视图：Screener(首页) / ScreenerReport / ScreenerRunDetail / Market / Collect / System（+ NotFound）
├── components/        # StockSearch / StockChart / FinancialBars / Sidebar 等
├── stores/api.ts      # 唯一数据层：fetch + TanStack Query 泛型 hooks（视图不直接 fetch）
└── styles/
```

- 数据访问铁律：所有 API 调用集中 `stores/api.ts`
- `npm run build`（vue-tsc -b）为类型检查门槛
- Screener.vue 为价值推荐清单视图：触发条（预设多选+池）→ 数据质量卡 → 运行状态 → 报告主体（latest-report 直载 + 历史列表；判定明细无置信度列）

## 7. 横切关注点

| 关注点 | 方案 |
|---|---|
| 认证 | **无（by design）**——单用户本地工具；CORS 仅 localhost:5173 |
| 异常 | `core/exceptions.py` 统一 handler → 结构化 JSON |
| 时间 | 全链 UTC ISO-8601 |
| 审计 | `core.event_log` 只写（screener 触发/完成/失败等） |
| 任务 | HTTP 触发的筛选经 `core/background.py` 协程直跑（task_manager 持久队列已退役）；幂等靠 screener_runs 唯一索引 |
| 可观测 | structlog；`/scheduler/status`；数据质量 `GET /screener/data-quality`（覆盖矩阵已删） |
| 测试 | conftest 自动建 `airesearch_test` 库，拒绝连开发库；无 Qdrant/embedding 依赖；本地质量闸门 `backend/tools/run_quality_gate.ps1`（`-Mode fast` 改动文件 ruff + `-m fast` 纯函数测试；`-Mode full` 全量单进程 pytest + 前端 build），无 CI；**测试与实盘运行严禁并发**（pytest 会清 dev 库 screener 表），禁止并发多个 pytest；2026-12-25 P1-2 收口全量基线 fast 闸门 280 passed / 2 skipped / 328 deselected（14.85s，ruff 16 文件 PASS，前端 build PASS）；full 全量闸门后台运行中（用户指示先提交推送，结果待补记；定向 pytest：collect_store/api/shutdown/screener_recovery/lifecycle/core 全部通过） |

## 8. 已裁剪模块（瘦身全记录）

| 轮次 | 删除内容 | 提交 |
|---|---|---|
| 2026-11-24 一次瘦身 | research / portfolio / ai / dashboard 模块 | 多提交 |
| 2026-11-25 二次瘦身 | 组合/再平衡、表现跟踪与快照、回测交互路由（引擎保留）、freeform 模式、运行取消、近似命中；预设只读化；fact_checks 建立；报告四段化；前端收缩 | b0a2bed..210946a |
| 2026-11-25 三次简化 | **LLM 深判整体退役**（judge/judge_eval/eval/证据守卫）、变化日报+Webhook、回测 service 层（状态机+任务 handler）、CSV 导出/自选推送端点、15 个排查脚本归档 | 5fc43f3..7f6494d |
| 2026-11-26 六次简化 | **知识库问答退役（全系统零 LLM：adapters/llm.py、llm_usage.py、LLM 协议与配置）**、公司中心退役（删 CRUD/thesis/自选，只留 GET /companies）、news_service 删除、ScreenerBacktestRun ORM 删除（表保留）；**券商 cash_coverage 豁免修复**（exempt 态）、报告轮次对比、confidence 退役、预设证据分层（grade 徽标 + 定时默认改 financial,value） | 4105dd4..abc90c4 |
| 2026-11-26 七次简化 | **task_manager 持久任务队列退役**（后台协程直跑，删 tasks/retry 端点）、事件查询/清理 API 删除（event_log 只写保留）、比率层+估值分位整链删除（ratio_service/routes/前端 hook）、profile 摄取链删除（3 端点+service）、company_tags 空壳+openapi.json+generate_openapi.py 删除、Makefile 坏目标清理、**测试假向量化解耦 Ollama**（4 个环境豁免转绿） | a6ae52f..5812914 |
| 2026-11-27 八次简化 | 复活文件 core/event_routes.py、shared_queries 零引用模块、ValuationRepository 孤儿类、SECRET_KEY 等无用配置删除；运维工具去 task_records 段；EventLogger 收缩为只写（-95 行） | c2db045..1fbe308 |
| 2026-11-27 九次简化 | ingest_single_company 单只报表补采链删除（连锁 4 个 fetch/parse 死函数）、knowledge 只读查询路由删除（service 保留供内部检索）、3 个零引用脚本删除、前端 useDelete/useIngestFinancials 死钩子删除 | fb25e04..e698c57 |
| 2026-12-14~16 价表重灌与可信度修复 | WP-C 价表整表重建换名（13.6M 行）；Stage 2 八项（双口径/覆盖率闸门/日更复权回填/逐日流通股本/票池本地化/H00300/起始日闸门/冗余索引清理）；评审 5 项（市值口径拆分/outcomes 本地化/回测卫生过滤+上市日期+退市票重建/行业历史化/清理遗留表与 UUIDMixin 冗余索引） | 58c3127..0482d24 |
| 2026-12-22 三模块下线 | **company / document / knowledge 模块代码、schema 与表删除**；审计意见/诉讼检查、数据覆盖矩阵、Qdrant 容器与 embedding/Ollama 等依赖移除；市场搜索与数据质量改查 `market.stock_listing`；知识库工具归档 `tools/archive/` | 8b47300 + 本次 |
| 2026-12-23 S1 简化 | 删除质押快照链路与质押事实检查；删除行业相对排名；预设组合仅保留 union；删除 earnings_yield_spread 指标与国债实时拉取；清理死代码/未用依赖/配置/仓库垃圾；`_PERIOD_RANK` 收敛到 `screener/periods.py` | 41a4942 |
| 2026-12-23 S2 去重与统一 | 指标注册表 `screener/registry.py` 单一事实源；合并两套 akshare 子进程执行器；统一日更管道（日更 → freshness → 选股）替代三个独立 cron | 本次 |
| 2026-12-23 S3 性能债与正确性 | market 唯一约束/索引 + 批量 ON CONFLICT upsert（迁移 `b8e2f4c6d1a3`）；回测财务/outcomes 批量查询与写入；freshness 看板不截断与 health/error 口径；日更快照健壮性与同日纠错；财务接口后台补采 + 负缓存；预设证据口径修正；事实检查同步化、种子幂等 upsert、指标单位派生、跨预设指标缓存 | 本次 |

> 七次简化设计：`2026-11-26-infra-deadlink-cleanup-design.md`（S1.3 DI getter 勘察结论：10/10 均有消费方，无可删）。八/九次：`2026-11-27-eighth-simplify-residual-design.md`、`2026-11-27-ninth-simplify-deadcode-design.md`。

回捡方式：`git revert` 对应提交；已删 schema/表的回捡需重跑旧迁移或从备份恢复。

## 9. 已知架构级缺口 / 下一步

> 2026-12-25 P0 已完成：本地质量闸门恢复（`backend/tools/run_quality_gate.ps1`）、v9 三窗口回测通过验收门槛并重裁证据（迁移 `a9b8c7d6e5f4`）。**P1-1 数据源解耦与数据契约已完成**：`stock_prices` 溯源列（`b7e4c2a9d1f6`）、原始落盘 + `ingest_runs` 审计 + `stock_snapshot` 本地快照表（`c4e8f2a1b9d3`）、纯函数数据契约 `market/contracts.py`、选股读本地快照（断网等价测试 `tests/test_screener_offline.py`）、数据源适配器接缝 `market/sources/`；**P1-2 运行态持久化与重启恢复已完成**：新增 `core.collect_runs`（`e9a3c5d7b1f2`）采集运行写穿持久化 + `event_log` 终态审计、启动收敛僵尸 `ScreenerRun`（`pending/screening → failed` + 释放活跃索引）与残留 collect `running → interrupted`、`background.cancel_all` + 优雅关闭（终止采集子进程→取消后台任务→收尾活跃选股 run）。**下一步 P1-3 可观测与 API 契约**与 P2 路线见 `docs/plan/2026-12-25-p0-quality-gate-and-optimization.md`。
>
> 完整评估与候选方向见 `docs/archive/superpowers/specs/2026-11-27-usability-assessment-next-steps.md`（九次简化后记录）。摘要：实用性 7/10（工具）/ 4/10（选股系统）；下次优先级 = ①推荐结果长期跟踪（vs 沪深300）→ ②排雷面扩容（商誉/质押/减持三项确定性检查）→ ③预设自演化。均为加法，独立立项。

1. **历史 ST 过滤缺失**：akshare 无带日期的沪市曾用名，回测暂无法识别历史 ST（快照行 name=ticker）；需 Tushare namechange 等源
2. **2013 年前旧行业代码未映射**：`stock_industry_history` 88.7% 有行业名，旧代码回退当前行业（轻微前视）
3. **A+H 股流通市值低估 10~20%**：市值口径用流通 A 股股本，已拍板接受
4. **估值规则分位数化**：硬编码绝对阈值（pe<25）改为行业分位数（可基于 `market.stock_industry` + 财务数据自行计算，原 `industry_ranking` 模块已在 S1 删除）
5. **数据源单点**：财务依赖东财；akshare 子进程已统一入口（`market/akshare_executor.py`）并带超时（默认 60s，重任务 300~420s），但数据源仍为单点，失败由上层降级/记 freshness error
