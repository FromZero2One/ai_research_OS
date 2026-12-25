# AI Research OS — Backend

Python/FastAPI 后端。完整使用手册见根目录 [`USAGE.md`](../USAGE.md)。

## 技术栈

- **框架**: FastAPI + async SQLAlchemy + Pydantic v2
- **存储**: PostgreSQL 16（多 schema）+ Redis（缓存）
- **AI**: 无（全系统零 LLM、零 embedding、零向量库；2026-12-22 起文档/知识库链路已下线）
- **数据源**: akshare 子进程直连（A股，Tencent/Sina/Eastmoney）
- **质量**: pytest + ruff + mypy + pre-commit

## 架构

2 个业务模块 + core/api，依赖只向上：

```
Market（数字唯一事实源） → Screener（确定性筛选）
```

> 2026-11-24 瘦身：research/portfolio/ai/dashboard 四模块代码已删除（数据库表保留）。2026-11-25 三次简化：LLM 深判整体退役（judge/judge_eval/eval 已删除，运行链路零 LLM）。2026-11-26 六次简化：知识库问答退役（`core/adapters/llm.py`、`core/llm_usage.py` 已删除）；公司中心退役。2026-12-22 八次简化：company/document/knowledge 模块代码、schema、Qdrant、embedding/Ollama 依赖与配置全部删除，工具归档 `tools/archive/`。

各模块文件结构：

| 形态 | 模块 |
|------|------|
| `service/` + `routes/` 子目录拆分 | market（另含 domain/repositories/akshare_executor） |
| 编排型（pipeline 两层，零 LLM） | screener（screening/fact_checks/report/service） |
| 基础设施 | core（config/database/container/scheduler/adapters: cache） |

服务通过 `core/container.py` DI 容器懒加载，路由经 `Depends(get_container)` 获取。

### Screener（智能选股，2026-10-21 v1；2026-10-22 v1.5 预设库；2026-11-25 深判退役）

预设是唯一运行入口（freeform 自由文本模式已删除，2026-11-25）。运行链路（`POST /screener/runs`，`mode` 固定 `presets`，零 LLM、单轮 ≤2 分钟）：
① 确定性初筛（本地快照表 `market.stock_snapshot` 最近交易日 + 股票池过滤 + 量化规则求值 + 行业隔离 + 排名截断；首次使用前须先跑过一次行情日更）
→ ② **事实检查确定性判定**（`screener/fact_checks.py`，纯同步函数、零 IO，四项纯财务检查）：现金覆盖、应收增速背离、存货增速背离（二者带小基数占比护栏：应收默认 <5% / 存货默认 <10% 总资产时不判，阈值可由检查项 `ratio_floor` 覆盖，防同比失真误报）、商誉/净资产（东财商誉专题，无商誉公司按同报告期 zcfz 差集补 0）——缺指标返回 exempt（数据缺口，不判存疑）；任一 fail→reject、任一 not_found→insufficient；券商（证券 `financial_type`）等金融口径支持 `exempt_financial_type` 豁免，返回 exempt 而非 not_found，判定合成时 exempt 视同通过（2026-11-26 起）。审计意见/诉讼检查随知识库下线已移除（2026-12-22），质押检查随 S1 下线（2026-12-23）。
→ ③ 确定性判定落 `ScreenerJudgement`（量化命中 + fact_checks 结果；历史运行明细仍可查；`confidence` 列已删除）
→ ④ Markdown 三段报告落 `screener/reports/`：量化筛选（数值）→ 事实检查 → 不推荐/存疑原因（fact_checks not_found 项 + 缺数据项）；报告尾部附「较上一轮」轮次对比（新增/移出/连续推荐）与**历史前瞻命中率段**（2026-12-02 起，`run_outcomes` 按预设聚合近轮推荐 1/3/6 个月收益与超额），预设标注证据分层 grade 徽标（verified/neutral/failed）与回测证据行；「标准吻合度说明」纳入所有 `status=ok` 的判定（含 insufficient）。

**前瞻跟踪闭环（2026-12-02，T1）**：每轮 run 的推荐落 `screener.run_outcomes`（run_id/criteria_hash/推荐价），`screener/outcomes.py` 的 `compute_outcome` 纯函数按 asof 计算 1/3/6 个月实际收益（本地 `market.stock_prices.adjusted_close`，与回测同源同口径；停牌 30 天容忍期内冻结、退市按真实价实记；基准 H00300 全收益）；`outcomes_backfill` 定时任务工作日 8:00（`OUTCOMES_BACKFILL_SCHEDULE`）回填到期 outcome，未到期不产行。报告与运行页据此展示历史命中率——用真实结果验证预设，替代已删除的表现快照模块。

**presets**：预设标准库驱动，零 LLM 翻译。指标定义在 `screener/registry.py`（单一事实源：元数据、单位、快照字段、派生依赖与计算组；`seeds.py::BUILTIN_METRICS` 由它生成并写入 `metric_defs` 表，`GET /screener/metrics` 读取该表；注册表共 51 条指标，其中 48 条写入种子表，3 条为非种子输入字段 + 8 套内置预设，7 启用 / 1 回测证伪禁用（质量价值 GARP），只读；2026-12-02 红旗/分红 6 指标扩充，分红两指标仅注册口径未挂规则；`ingest._UNIT_MAP` 由 `registry.metric_units()` 派生，2026-12-23 S3 起覆盖全部指标）。**2026-11-25 起预设全部只读化**（含自建预设；规则改动走种子脚本重灌），触发时传 `preset_ids`（组合方式固定 union），规则纯确定性组装（`compose.py`），同轮筛选跨预设共享每票指标计算缓存（同轮每票每指标只计算一次，2026-12-23 S3），报告标注每只候选命中的预设（`[预设名]` 前缀 + snapshot `hits`/`presets`）。**2026-11-26 起预设带证据分层**：8 个内置预设各带 `evidence {grade: verified/neutral/failed, note}`（静态元数据在 `screener/seeds.py` 的 `PRESET_EVIDENCE`，不入库），报告预设标注 grade 徽标与回测证据行；**2026-12-25 P0 v9 三窗口重裁**（规则：三窗口超额全正 = verified、全负 = failed、其余 = neutral；failed 默认 `is_active=False`）：verified = 深度价值 / 金融价值 / 银行价值 / 高成长，neutral = 保险价值 / 核心资产 / 周期反转，failed = 质量价值 GARP（禁用灰态不可选）。

估值与质量指标由 `screener/valuation.py` 即时派生：PE/PS 优先 TTM（上年年报 + 本期累计 − 上年同期；历史期缺失回退单期年化；0.0 为有效值不当缺失），PB = 市值 / (总资产−总负债)；盈利质量 = TTM 经营现金流/净利润、TTM 经营现金流/营收、应计比率；PEG = PE / 净利同比，FCF 收益率 = FCFF / 总市值。F10 主要指标另提供 ROIC、利息保障倍数、现金比率、FCFF、现金流/营业利润、实际税率、有息负债率。历史期可用 `tools/backfill_financial_periods.py` 回补。报告期口径统一到 `backtest.pick_financial_period`（含 4-30 平票取年报）：实时补采的 `_latest_report_date` 与回测同口径，`FinancialRepository.get_for_ticker` 按逻辑期间顺序（Q1→Q2/半年度→Q3→Q4→年报）而非字符串排序。回测财务加载按 `(fiscal_year, fiscal_period)` 批量查询分组，缺失期一次聚合查询；`outcomes_backfill` 基准指数按最早 finished 一次拉取、到期 outcome 批量删除 + 批量写入。

行情日更（`pipeline/market_sync.py`）与财务刷新（`pipeline/financial_sync.py`）由统一日更管道 `pipeline/data_pipeline.py` 在工作日 18:00（`DAILY_PIPELINE_SCHEDULE`）按序执行，各自写市场级 `data_freshness`（`ticker=__MARKET__`，`data_type=prices` / `financials`；成功 `ok` + 条数，失败 `error` + 原因）。行情日更健壮性（2026-12-23 S3）：行情/指数请求 `raise_for_status()`，快照字段统一 `_as_float` 清洗并跳过非法/非正收盘，空快照或行数低于 `_MIN_SNAPSHOT_ROWS`（1000）判 `incomplete_snapshot` 并写 freshness `error`；`target == latest` 时仍重抓（同日重跑用 `ON CONFLICT DO UPDATE` 纠正旧 bar，`adjusted_close` 置空后重算回填）；A 股 ticker 过滤改为可走 btree 索引的 `0/3/6` 前缀区间。**P1-1（2026-12-25）**：快照解析扩展 `name/turnover/market_cap/float_market_cap` 并经 `market/sources/` 新浪适配器取数；原始落盘 + 契约校验（`market/contracts.py`）+ `ingest_runs` 审计后同事务写 `stock_prices` 与 `stock_snapshot`，契约拒绝（`empty_snapshot`/`incomplete_snapshot`/`contract_rejected`）不发布消费表并记 freshness `error`。财务接口缓存 miss 改为经 `spawn_bg` 后台补采并立即返回空（独立 `managed_session`；无数据/失败记 24h 负缓存，异常落 freshness `error`），不再在 HTTP 请求内阻塞等待 akshare 子进程。数据新鲜度查询仅保留 `GET /market/freshness/dashboard` 摘要端点（其余端点已收敛），系统页通过 `GET /system/status` 一次获取调度/选股/新鲜度摘要。

股票池入口统一做风险卫生过滤：ST/*ST/退市、停牌/无行情、换手率低于 `SCREENER_MIN_TURNOVER`、总市值低于 `SCREENER_MIN_MARKET_CAP`；报告附「股票池卫生过滤」统计。

行业分类存 `market.stock_industry`（申万一级 31 个行业为主，新浪行业补缺）。选股候选携带 `industry`/`sector`，报告展示行业。工业预设自动排除金融股（流动比率/毛利率/周转率口径不适用），`金融价值` 预设只筛选银行/非银金融。入库脚本：`scripts/ingest_industry_sw.py`（主）与 `scripts/ingest_industry_sina.py`（补缺）；空库冷启动初始化顺序见 `USAGE.md`「全新环境从零就绪」。

行业相对排名已随 S1 下线（2026-12-23）；单行业候选上限 `SCREENER_MAX_PER_INDUSTRY`（默认 8）保留。报告不再展示行业分位。

近似命中已删除（2026-11-25 二次瘦身）。

行业专属指标（F10）：银行侧净息差、不良贷款/贷款总额、不良率、拨备率、一级资本充足率；保险侧净投资收益率、已赚保费、偿付能力充足率。SW 一级行业把保险与券商同归“非银金融”，服务层用 F10 保费/贷款字段进一步区分 `financial_type`，银行/保险预设据此只筛对应子行业。

筛选与判定全部确定性执行（2026-11-25 深判退役）。迁移链至 `e9a3c5d7b1f2`（2026-12-25 P1-2：新增 `core.collect_runs` 采集运行持久化表），上一节点 `c4e8f2a1b9d3`（2026-12-25 P1-1 迁移 2：新增 `market.ingest_runs` 采集审计与 `market.stock_snapshot` 本地快照表），再上一节点 `b7e4c2a9d1f6`（P1-1 迁移 1：`market.stock_prices` 加 `source`/`adj_type` 溯源列），再上一节点 `a9b8c7d6e5f4`（2026-12-25 P0：v9 三窗口证据重裁刷新内置种子——核心资产/高成长恢复启用，质量价值 GARP 保持禁用），再上一节点 `d5c1a9b3e7f2`（2026-12-24：删 `ScreenerJudgement.confidence` 并收敛 `uq_screener_runs_active` 谓词），再上一节点 `c4f7a2d9e1b6`（2026-12-24 WP-D：TTM 口径指标 + `pb` 归母 `bvps` 种子刷新），再上一节点 `b8e2f4c6d1a3`（2026-12-23 S3：清理重复行后为 `market.financial_metrics` 加 `uq(ticker,fiscal_year,fiscal_period,metric_name)`、`market.data_freshness` 加 `uq(ticker,data_type)`，新增 `stock_prices(date)` 与 `financial_metrics(fiscal_year,fiscal_period)` 索引），再上一节点 `f3c9d1e7a2b4`（2026-12-23 S1：刷新内置种子，移除 `pledge_ratio` 与 `earnings_yield_spread`），schema `screener`。2026-12-02 优化批次：`b1c9e5a7d3f2`（删 valuation_history 孤儿表）→ `c2d8f4a6b9e1`（run_outcomes 前瞻跟踪）→ `d3e9a7c5b1f4`（种子刷新：红旗指标 + 预设红旗检查项）→ `e4f0b8d6c2a5`（种子刷新：分红指标）→ `e5c1f7a9b3d2`（删 4 张遗留表）→ `e6d2a8b4c1f3`（下线 company/document/knowledge）→ `f3c9d1e7a2b4`（S1 种子刷新）→ `b8e2f4c6d1a3`（S3 市场约束与索引）。

### 预设回测（脚本直调纯函数，落 JSON）

2026-11-25 回测去框架化：`backtest_service.py`（状态机+任务队列）、`backtest_report.py` 已删除，无 API/UI/任务；运行入口为脚本 `tools/run_backtest_queue.py`——直调 `screener/backtest.py` 纯函数 + `screener/backtest_data.py` 拉数（历史日线采集统一在 `market/price_history.py`），结果写 `screener/reports/backtest-{preset}-{date}.json`（summary/yearly/holdings 字段），不再创建 task/run 行。只读本地 PG；旧外部 MySQL 链路已删除。2026-12-14~16 口径修复：不复权估值/后复权结算、总市值=收盘×总股本（`net_income/eps` 反推）、流通市值=收盘×流通股本、基准 H00300 全收益、起始日闸门 2010-09-01、覆盖率闸门 90%、选股前卫生过滤（停牌/低换手/小市值/次新/退市）、行业按申万历史分类取当时行业。口径与数据层说明见 `screener/backtest.py` 与报告免责声明。**2026-12-02 起加权口径为封顶等权**（`capped_equal_weights`：单票 ≤10%，票数 <10 时超限部分以现金持有）；结果 JSON 附 `meta`（权重口径、往返成本约 +0.28%、年限局限、幸存者偏差）。

**首份有效成绩（2026-10-25，历史留存：3 年 / 9 个季度调仓期 / 基准 CSI300 CAGR +6.39%）**：高成长 +23.84%（超额 +17.45%）、金融价值 +16.01%（超额 +9.61%、Sharpe 0.90）、周期反转 +2.65%、深度价值 -1.31%、核心资产 -8.37%、GARP -16.37%。全部 6 套均无空仓期。

**v9 三窗口正式回测（2026-12-25 P0，当前证据口径）**：`--end 2026-12-15 --skip-financial`，三窗口各 8/8 预设成功，共 24 份 JSON（tag `v9main` / `v9w2015` / `v9w2018`；旧 `v8*` 混合报告保留未覆盖）：

| 预设 | 超额（v9main 49 期 / v9w2015 36 期 / v9w2018 27 期） | grade | is_active |
|---|---|---|---|
| 深度价值 | +6.34% / +5.22% / +3.08% | verified | true |
| 金融价值 | +5.69% / +4.42% / +3.84% | verified | true |
| 银行价值 | +1.91% / +3.98% / +2.86% | verified | true |
| 高成长 | +2.44% / +7.25% / +4.77% | verified | true |
| 保险价值 | -0.40% / +1.76% / -0.95% | neutral | true |
| 核心资产 | -1.03% / +0.77% / -2.05% | neutral | true |
| 周期反转 | +0.70% / +0.05% / -0.52% | neutral | true |
| 质量价值 GARP | -2.71% / -1.40% / -5.51% | failed | false |

- 各窗口基准 CAGR：v9main +3.11%、v9w2015 +0.75%、v9w2018 +3.18%；超额 = 预设 CAGR − 同窗口基准 CAGR
- 验收：`tools/verify_backtest_acceptance.py --tag v9main --tag v9w2015 --tag v9w2018` 硬门槛 1/2/3/5 全 PASS（门槛 3 手算误差 0.0000pp；门槛 4 信息项 312 条 |单期收益|>60% 样本）；汇总 `tools/summarize_backtest.py` 产 `screener/reports/summary-v9main-v9w2015-v9w2018.md`
- 默认定时预设 `SCREENER_SCHEDULE_PRESETS` 维持 `financial,value`（非 value 且三窗口全正者中主窗口最高为金融价值）

### 定时筛选（2026-10-24；日报/Webhook 已删除）

`pipeline/screener_schedule.py` 作为统一日更管道（`pipeline/data_pipeline.py::run_daily_pipeline`，工作日 18:00，`DAILY_PIPELINE_SCHEDULE`）的最终阶段，在行情日更与财务刷新完成后按 `SCREENER_SCHEDULE_PRESETS`（默认 `financial,value`，2026-11-26 起）依次运行预设；已有进行中的 run 时跳过；函数保留可独立调用。变化日报与失败告警 Webhook 已随三次简化删除；报告尾部改为「较上一轮」轮次对比。

**调度状态与手动运行（2026-10-24）**：`GET /api/v1/screener/schedule` 返回 cron、定时预设、下次运行时间（`job` 指向管道任务 `daily_pipeline`）；`POST /api/v1/screener/schedule/run` 后台执行一轮定时选股（不阻塞 HTTP，重复提交返回 409）。前端选股页「定时任务」卡片展示这些信息并提供「立即运行定时选股」。调度配置本身仍来自环境变量（`DAILY_PIPELINE_SCHEDULE` / `SCREENER_SCHEDULE_PRESETS`），UI 只读。

### 确定性结论（2026-11-25）

`ScreenerJudgement.verdict` 区分四种结论：`recommend` / `reject` / `insufficient` / `failed`（历史值保留兼容）。事实检查 fail→`reject`、not_found→`insufficient`；量化命中 + fact_checks 结果作为 reasons/criteria_hits 落库，前端明细弹窗仍逐只展示。

### 组合构建与推荐后表现（已删除，2026-11-25 二次瘦身）

组合构建/保存/再平衡（`screener/portfolio.py`/`rebalance.py`、`/portfolios` 端点）与推荐后表现/表现快照（`screener/performance.py`、`performance_snapshots`、`performance_snapshot` 定时任务）均已删除；数据库表与迁移历史保留。置信度校准的原始方法随表现接口一并移除。

### 数据质量前置检查（2026-10-24；知识库维度已删）

`GET /api/v1/screener/data-quality` 返回最新财务期与关键指标覆盖（ROE/营收/净利/经营现金流/总资产/ROIC/FCFF）、A 股活跃行情覆盖（`market.stock_listing` 未退市数、≥200 根日线数）、最新行情日期，以及聚合告警（行情覆盖 <50%、财务库为空）。前端选股页「数据质量」卡片展示并高亮缺口；运行历史增加 全部/进行中/已完成/失败 筛选。

**加入自选（已删除，2026-11-25）**：`POST /runs/{run_id}/watchlist`（自选推送）与 `GET /runs/{id}/export`（CSV 导出）已随三次简化删除。

**数据采集（2026-10-22 东财风控后；2026-12-23 S2 统一执行器）**：全市场快照走新浪 `Market_Center` 分页接口；财务三表均为市场级一次调用——业绩报表 `stock_yjbb_em`（含 eps/营收同比/净利同比）、资产负债表 `stock_zcfz_em`（2026-12-02 起扩货币资金/应收账款/存货三个明细字段，供红旗增速检查）、现金流量表 `stock_xjll_em`，全部经统一执行器 `market/akshare_executor.py` 的 `AKSHARE_PROLOGUE` 反风控头（浏览器 UA + 直连 + IPv4 + urllib3 重试；`screener/ingest.py` 以 `_AKSHARE_PROLOGUE` 别名兼容既有工具）。财务/行情批量入库改走 `INSERT ... ON CONFLICT DO UPDATE`（依赖 2026-12-23 S3 新增唯一约束），`screener/ingest.py` 批量写不再逐期先删后插；价格重建脚本 `price_staging.py` 索引清单与迁移同步。流动/速动比率、资产/存货/应收周转率、eps 与成长率另走东财 F10 主要指标 `RPT_F10_FINANCE_MAINFINADATA`（`LD`/`SD`/`TOAZZL`/`CHZZL`/`YSZKZZL`），分页 500/页、只保留 A 股前缀。**2026-12-02 新增**：商誉专题 `stock_sy_em`（直给「商誉占净资产比例」**小数**，入库 ×100 归一；只含有商誉公司，无商誉公司由 `ingest_marketwide_sy` 按同报告期 zcfz 差集补 0）；分红送转 `stock_fhps_em`（**年度**报告期，股息率小数 ×100、分红率由每 10 股派现/EPS 推算，回填脚本 `tools/backfill_red_flag_data.py` 扩展）。

### 选股数据底座与预设评估（2026-10-25）

**数据规模**：行情 5,313 只 / 1,137 万行（主板 2,111 只全量，其中 2,099 只有 ≥200 根日线，其余 12 只为新股）；财务 15 个报告期 × 32 指标（PIT 用法定披露截止日，不用东财滚动「最新公告日期」）。

**5 年回测（15 个报告期，基准 −4.56%）**

| 预设 | 累计收益 | 超额 | 备注 |
|------|---------|------|------|
| 金融价值 | +6.89% | +11.45% | 3 年窗口同样跑赢（+14.56% 超额），跨窗口稳定 |
| 深度价值 | +5.60% | +10.16% | 靠纯量化，定性增量未验证 |
| 周期反转 | −0.87% | +3.69% | 与基准持平 |
| 高成长 | −6.90% | −2.34% | 最大回撤 −59.94%，3 年窗口 +23.59%，对窗口极敏感 |
| 核心资产 | −14.92% | −10.36% | 阈值敏感性扫描证明调参无效 |
| GARP | −23.61% | −19.05% | 同上 |

> 阈值敏感性结论（`tools/rule_sensitivity.py`，5 年窗口）：`roic` 规则对结果无影响（非瓶颈）；放宽 `roe` 是唯一有效变量但救不活核心资产/GARP；放宽 `net_margin` 反而更差。**质量因子类预设应重构而非继续调阈值。**
>
> 2026-12-23 S3 口径修正后：三套金融预设（金融价值/银行价值/保险价值）的超额约 +0.6% / +2.6% / +1.1%；2026-12-25 P0 起以 v9 三窗口结果为准（见上表），本表为历史回测留存记录。

**实时判定（2026-11-25 深判退役前留存，仅作历史参考）**

| 预设 | 候选 | 推荐 | 拒绝 | 数据不足 | 可用性 |
|------|------|------|------|----------|--------|
| 高成长 | 46 | 15 | 0 | 31 | 可作候选池，需人工剔除软证据 |
| 深度价值 | 50 | 0 | 10 | 40 | 不可用（见下） |
| 金融价值 | 10 | 2（杭州银行 0.95、青岛银行 0.92） | 0 | 8 | 可直接参考 |

**判定链路（现口径）**：`screen` → 事实检查确定性判定（`fact_checks.py`：现金覆盖/应收背离/存货背离/商誉四项财务计算）→ 确定性结论落 `ScreenerJudgement`。深判逐条检索与证据守卫已随退役删除；「事实性/合规性标准不应交给 LLM 判」的历史教训是本轮深判整体退役的直接动因。

**置信度语义（已退役，2026-11-26）**：`confidence` 原为 LLM 自评（0–1），**未校准、非概率**。深判退役后由确定性判定生成（历史恒 1.0）；2026-11-26 起判定不再写 confidence，报告与前端删「置信度」列；ORM 列与数据库列已于 2026-12-24 删除（迁移 `d5c1a9b3e7f2`），`judging` 退役状态同步移出活跃状态与部分唯一索引。

### 数据分工原则（2026-12-22 起）

**市场中心是数字唯一事实源**：定量数据（行情/财务/估值）只能来自 `market` schema（akshare 采集入库）。原文档/知识库定性层已整体下线，系统不再保存或检索 PDF 文本。

## 启动

```bash
# 必须先进入 backend/ 目录
cd backend && ALL_PROXY= all_proxy= PYTHONPATH=. .venv/bin/python -m uvicorn api.app:app --reload --host 127.0.0.1 --port 8000
```

> **注意**：必须从 `backend/` 目录启动（默认仅监听 `127.0.0.1:8000`）。代理环境变量会干扰 httpx，需 `ALL_PROXY= all_proxy=` 前缀。Windows 一键启动用仓库根目录 `start-dev.cmd`（会等待 Postgres 健康并自动执行迁移）。

## 数据库（活跃 3 个 Schema）

PostgreSQL 用 schema 做模块隔离，初始化 SQL 见 `docker/init.sql`：

| Schema | 表 |
|--------|-----|
| `market` | stock_prices（pkey + uq(ticker,date) + ix_market_stock_prices_date；`source`/`adj_type` 溯源列）, financial_metrics（含 announcement_date，PIT；uq(ticker,fiscal_year,fiscal_period,metric_name) + ix(fiscal_year,fiscal_period)）, stock_industry, stock_industry_history, stock_listing, stock_pledge（表保留，2026-12-23 起不再刷新）, data_freshness（uq(ticker,data_type)）, ingest_runs（采集审计：来源/数据集/状态/行数/原始文件/哈希）, stock_snapshot（全市场快照本地表，uq(trade_date,ticker)） |
| `core` | event_log（只写审计；task_records/observations 表为已删模块残留）, collect_runs（采集运行持久化：run_id/task_id/task_name/kind/status/started_at/finished_at/duration_ms/exit_code/error_message/log_tail/output_truncated；索引 task_id+started_at / started_at / status） |
| `screener` | screener_runs, screener_judgements, screener_metric_defs, screener_presets/criteria_presets, run_outcomes 活跃；backtest_runs, portfolios, performance_snapshots, screener_rules 遗留表 2026-12-22 已删（备份 backups/legacy_screener_tables_*.json） |

- `company` / `document` / `knowledge` schema 与 `research` / `portfolio` / `ai` schema 已删除（迁移 `e6d2a8b4c1f3` / `b7d9f1a3c5e8`）
- 行情/财务数据统一入库 PG（`market` schema），采集走 akshare 子进程直连（无外部 MySQL 依赖）

### Event Log（审计追踪）

`core.event_log` 表，所有数据写操作记录（screener 触发/完成/失败等），Write-once 不可改删。

### 数据契约与原始落盘（P1-1）

- **采集链路**：取数 → 契约校验（`market/contracts.py`）→ 原始落盘（`market/raw_landing.py`）→ 记 `market.ingest_runs`（`market/ingest_log.py`）→ 校验通过才发布到消费表。
- **原始落盘布局**：`backend/data/raw/<source>/<dataset>/<trade_date>/<fetched_at>.json.gz`（已 gitignore）；`ingest_runs` 记录 `file_path` / `content_hash` / `row_count`。历史日线大批量采集不写原始文件，只记 `ingest_runs(dataset=price_history)`。
- **保留与清理**：默认保留 90 天（`RAW_RETENTION_DAYS`）；手动清理：
  ```powershell
  cd backend
  .venv\Scripts\python -X utf8 tools\prune_raw_landing.py --dry-run   # 只看将删目录数
  .venv\Scripts\python -X utf8 tools\prune_raw_landing.py --days 30   # 实际删除超期日期目录
  ```
- **契约拒绝排查**：契约失败会写 `ingest_runs(status=rejected)` 与 `data_freshness(status=error)`，不会覆盖既有消费表数据。用 `psql` 查看最近失败原因：
  ```sql
  SELECT dataset, trade_date, status, row_count, error_message
  FROM market.ingest_runs ORDER BY started_at DESC LIMIT 20;
  ```
  阈值集中在 `market/contracts.py`，按实际数据修正时需在计划文档记录原因，不得为过闸门调低掩盖残缺。

### 运行态持久化与生命周期（P1-2）

- **采集运行写穿**：`collect/runner.py` 的 `start_task` 在 `core.collect_runs` 插入 `running` 行；终态（`success/failed/cancelled/interrupted`）在同一短事务更新行并写 `core.event_log`（`collect.completed` / `collect.failed` / `collect.cancelled` / `collect.interrupted`）；内存仅保留实时 `output` 与子进程句柄。`log_tail` 限最后 8000 字符（`output` 由 `log_tail.splitlines()` 恢复，`output_truncated` 保留超过 400 行语义）。
- **API 读 DB**：`/api/v1/collect/tasks|runs|runs/{id}` 读 `core.collect_runs`（详情运行中合并内存实时输出，重启后从 `log_tail` 恢复）；前端状态新增 `interrupted`（「已中断」）。
- **启动恢复**：lifespan 在 DB 检查后、调度器启动前执行——残留 `screener_runs` `pending/screening → failed`（error `服务重启中断`，写 `screener.failed` event，释放活跃部分唯一索引）；残留 `core.collect_runs` `running → interrupted`（写 `collect.interrupted` event）；恢复异常只 warning 不阻断启动。
- **优雅关闭**：`stop_scheduler()` → `collect.runner.shutdown()`（终止采集子进程并落 `interrupted`）→ `background.cancel_all(timeout=5.0)`（取消并限时等待后台任务）→ `fail_active_runs("服务关闭中断")`（残留活跃选股 run 落 `failed` + event_log）→ 关闭 Redis cache / engine。`tools/reset_stuck_runs.py` 保留作手工兜底。

### 迁移

```bash
cd backend
PYTHONPATH=. alembic upgrade head                      # 升级
PYTHONPATH=. alembic revision --autogenerate -m "描述" # 新迁移
PYTHONPATH=. alembic downgrade -1                      # 回滚
PYTHONPATH=. alembic current / history                 # 查看
```

### 种子数据

迁移自动写入内置预设与指标定义，无独立 seed 脚本（`scripts/seed_data.py` 已随 company 模块删除，2026-12-22）。`insert_builtin_seeds` 幂等（2026-12-23 S3）：`metric_defs` 按 `key` upsert 更新定义（保留已有行 UUID，不删除外部自定义指标）；`criteria_presets` 删除内置行后按定义重插（用户自建预设不受影响）。

## API 约定

- 所有端点前缀 `/api/v1`，交互式文档见 http://localhost:8000/docs
- 异常统一走 `core/exceptions.py` → `api/app.py` 集中 handler，返回结构化 JSON：404 / 422 / 409 / 401 / 403 / 502 / 500
- 接口速查：直接看各模块 `routes.py`，或根目录 `USAGE.md`「功能模块详解」
- Screener 报告指针：`GET /api/v1/screener/latest-report` 返回最近一次 completed 运行的报告路径/内容（无报告时 404，前端优雅降级）
- 时间戳：数据库/API 统一使用 UTC（ISO 8601 带 `+00:00`）；前端展示转浏览器本地时区，报告内时间标注本地偏移

## 配置与环境变量

配置定义在 `core/config.py`（pydantic-settings，读 `backend/.env`，大小写不敏感）。以下为**代码默认值**与本机 `.env` 覆盖：

| 分组 | 变量 | 代码默认 | 本机 .env |
|------|------|---------|-----------|
| 数据库 | `DATABASE_URL` | postgresql+asyncpg://airesearch:airesearch_dev@127.0.0.1:5432/airesearch | 同默认（localhost:5432） |
| Redis | `REDIS_URL` | redis://127.0.0.1:6380/0 | — |
| 外部数据源 | `AKSHARE_MCP_DIR` | 空（须在 `backend/.env` 按机器配置） | 机器相关 |
| | `AKSHARE_CLOUD_MCP_URL` | 留空禁用 | — |
| | `RAW_LANDING_DIR` | `data/raw`（相对 `backend/`，已 gitignore） | — |
| | `RAW_RETENTION_DAYS` | `90`（超期原始文件由日更管道 / `prune_raw_landing.py` 清理） | — |
| 调度器 | `SCHEDULER_ENABLED` | **true** | — |
| | `DAILY_PIPELINE_SCHEDULE` | `0 18 * * 1-5`（统一日更管道，替代原 `MARKET_DATA_SCHEDULE` / `FINANCIAL_DATA_SCHEDULE` / `SCREENER_SCHEDULE`） | — |
| | `OUTCOMES_BACKFILL_SCHEDULE` | `0 8 * * 1-5` | — |
| | `SCREENER_SCHEDULE_PRESETS` | `financial,value`（逗号分隔 style_tag，2026-11-26 起） | — |
| 回测 | `BACKTEST_COMMISSION_RATE` | 0.0003（单边万三） | — |
| | `BACKTEST_STAMP_DUTY_RATE` | 0.0005（卖出） | — |
| | `BACKTEST_SLIPPAGE_RATE` | 0.001（单边千一） | — |
| | `BACKTEST_RISK_FREE_RATE` | 0.02（年化） | — |
| 选股 | `SCREENER_MIN_TURNOVER` | 0.05（%） | — |
| | `SCREENER_MIN_MARKET_CAP` | 1e9（元） | — |
| | `SCREENER_MAX_PER_INDUSTRY` | 8（单行业候选上限） | — |

> **AI / 向量配置已全部删除**（2026-12-22）：`LLM_PROVIDER`/`OPENAI_*`/`OLLAMA_*`/`QDRANT_HOST`/`QDRANT_PORT`/`UPLOAD_DIR`/embedding/BM25 等配置均不再存在；系统无任何 LLM 或 embedding 依赖。
> 完整变量清单见 `core/config.py`。

## 外部 MCP 数据源

- **akshare**：`market/akshare_executor.py` 调用外部 `akshare_mcp` venv（`AKSHARE_MCP_DIR`），是**全仓库唯一** akshare 子进程执行入口：`run_akshare` 返回 stdout（失败/未配置返回 None），`run_akshare_payload` 解析 `__R__:` 后的 JSON payload（未配置/非零退出/异常抛 `RuntimeError`，无标记返回 None）；`screener/ingest.py::_run_child` 保留为委托统一入口的兼容薄封装（工具脚本仍按此名调用），`backtest_data.py` 直接调用统一入口。子进程直连 Tencent/Sina/Eastmoney 数据源；价格/财务/估值三条采集链均无外部数据库依赖，可配云端 MCP 兜底（`AKSHARE_CLOUD_MCP_URL`，留空禁用）
- **数据源适配器接缝（`market/sources/`，P1-1）**：统一载荷 `SourcePayload(source, dataset, trade_date, rows, fetched_at, meta)` 与 `SourceAdapter` 协议；当前唯一真实适配器为 `sina.py`（全市场快照，由 `pipeline/market_sync.py` 调用），`registry.py` 维护 `SOURCE_PRIORITY` 与 `fetch_with_fallback`（主源失败自动尝试次源，保留失败源错误清单供 `ingest_runs` 记录）。**新增数据源**：新增 `market/sources/<source>.py` 实现适配器，并在 `SOURCE_PRIORITY` 登记数据集优先级（或调用时显式传 `priority`）；不伪造未接入的数据源

## 后台任务

后台执行为进程内直跑协程（`core/background.py` 的 `spawn_bg`，fire-and-forget）：选股触发与市场财务接口缓存 miss 的补采经此路径；task_manager 持久任务队列已随七次简化退役（2026-11-26），幂等由 `screener_runs` 唯一索引兜底。

APScheduler 定时任务（`core/scheduler.py`）：仅 2 个 cron——`daily_pipeline`（工作日 18:00，`DAILY_PIPELINE_SCHEDULE`，统一日更管道：行情日更 → 财务刷新 → 写市场级 `data_freshness` → 定时选股；替代原 `MARKET_DATA_SCHEDULE` / `FINANCIAL_DATA_SCHEDULE` / `SCREENER_SCHEDULE` 三个独立 cron）、`outcomes_backfill`（工作日 8:00，`OUTCOMES_BACKFILL_SCHEDULE`，前瞻跟踪 outcome 回填）。子步骤 `market_data_update` / `financial_data_update` / `screener_schedule` 仍注册为手动任务（`POST /api/v1/scheduler/run/{job_name}`）。状态见 `GET /api/v1/scheduler/status`。

数据采集模块（`collect/`）：`registry.py` 集中登记全部采集脚本与日更任务（`job` / `script` / `manual` 三类，白名单固定命令与参数）；`models.py` / `store.py` 持久化运行记录到 `core.collect_runs`；`runner.py` 写穿 DB + 内存实时日志缓冲——`job` 任务复用 `core.scheduler.run_job`，`script` 任务用 `subprocess.Popen` 启动后端 venv Python 子进程并由线程读取合并日志（Windows 下 `uvicorn --reload` 使用 SelectorEventLoop，不能使用 `asyncio` 子进程 API），支持取消、最近 400 行日志缓存与优雅关闭（终止子进程并落 `interrupted`）；路由 `/api/v1/collect/*` 提供任务清单、启动、运行记录、日志与取消，数据读 DB 可跨重启保留。

## 测试

```bash
cd backend
.venv\Scripts\python -m pytest -v
```

### 本地质量闸门（唯一验证入口，无 CI）

```powershell
# 日常改动后快速回归：改动文件 ruff + 纯函数测试（-m fast）
powershell -NoProfile -File tools\run_quality_gate.ps1 -Mode fast

# 收口/大改后全量验证：改动文件 ruff + 单进程顺序全量 pytest（约 10-15 分钟）
powershell -NoProfile -File tools\run_quality_gate.ps1 -Mode full

# 可选：指定 diff 基线 / 跳过前端构建
powershell -NoProfile -File tools\run_quality_gate.ps1 -Mode full -BaseRef origin/main -SkipFrontend
```

脚本行为（`backend/tools/run_quality_gate.ps1`）：
- **改动文件** = `git diff --name-only <BaseRef>`（默认 `HEAD`）+ 未跟踪文件（仅保留现存文件）；
- 仅对改动的后端 `.py` 跑 `ruff check` 与 `ruff format --check`（全仓历史债不动）；
- pytest `-Mode fast` 为 `-m fast`（纯函数测试，不碰 DB/网络）；`-Mode full` 为单进程顺序全量（**禁止并发运行多个 pytest**）；
- 前端有改动且未指定 `-SkipFrontend` 时运行 `cd frontend && npm run build`（vue-tsc -b + vite build）。

conftest 自动创建专用 `airesearch_test` 库（拒绝连接开发库），无 Qdrant/embedding 依赖。2026-12-22 删除 document/knowledge 相关用例（`test_document.py`、`test_pdf_parser.py`、`test_content_classifier.py`、`test_freshness_coverage.py`）。**禁止并发运行多个 pytest**（共享 `airesearch_test` 会互相 TRUNCATE/种子冲突）；全量测试请分块顺序执行。2026-12-25 P1-2 收口全量基线：fast 闸门 280 passed / 2 skipped / 328 deselected（14.85s）；ruff 16 文件 PASS；前端 build PASS（19.16s）；全量闸门后台运行中（用户指示先提交推送，结果待补记）。
