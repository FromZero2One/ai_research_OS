# 项目架构审视与优化建议（2026-12-22）

> 背景：项目已下线 company / document / knowledge 三个模块，当前业务只保留 **Market Center（行情数据）** 与 **Screener（确定性选股引擎）**，前端为选股 / 行情 / 系统状态三个页面。
> 本文从「价值投资金融架构师」角度审视，目标是判断项目距离「可信赖的价值投资研究与决策支持」还缺什么，以及哪些部分可以简化。
> **2026-12-22 合并**：原 `docs/audit/2026-12-22-codebase-optimization-audit.md` 的未完成排查项已并入本文第六节，原文件已删除；其 P0 九项已修复并提交 `a984963`（「修复安全与正确性问题 :」），不再展开。
>
> **2026-12-22 修订（用户决策）**：优先级调整为 **先简化 → 再优化 → 最后方法论**。用户已确认删除 4 项低价值功能：`pledge_snapshot` 质押快照、`industry_ranking` 行业相对排名、`compose` 的 intersection/flatten 模式、`earnings_yield_spread`。
> 注：核查代码发现 `earnings_yield_spread` 实际已接入 10 年国债收益率（`fetch_bond_rate` → `candidate["bond_yield_10y"]`），并非「无数据源」；删除前需再次确认是否照删（会同时移除两个预设的该条规则与 run 内一次国债拉取）。
> 简化第一批实施计划见 `docs/plan/2026-12-22-simplification-batch1.md`。

---

## 总体判断

骨架判断是对的：

- **单一数字来源**（akshare → PG `market` schema），没有多源口径打架；
- **确定性规则、零 LLM**，没有幻觉驱动的结论；
- 职责边界清晰（行情 / 筛选 / 回测 / 跟踪），回测与实时数据同源。

主要差距：目前更像一个**量化筛选器**，离价值投资系统还缺三块地基：

1. **财务口径的严谨性**（PIT、TTM、归母口径、期次排序的单一来源）；
2. **回测与跟踪的可信度**（幸存者偏差、前视偏差、价格/复权口径、基准与成本）；
3. **估值与安全边际的方法论**（历史估值分位、归母净资产、扣非、内在价值轻量框架、资本配置质量）。

---

## 一、方法论层：从「筛选」走向「价值判断」

### 1.1 估值目前只覆盖了最浅的一层

现状（`backend/screener/valuation.py`）：

- PE / PS / PB 直接用快照市值与财务数据计算；
- PB = 总市值 /（总资产 − 总负债），未区分归母净资产与少数股东权益；
- TTM 在历史期缺失时回退到「单期累计 × 年化系数」，且存在 `or` 吞掉真实 0 的风险；
- 亏损/微利时 PE 缺少明确的 `None` 语义约束；
- **没有历史估值序列与分位**，只有截面估值；
- 行业中性化不足：同一 PE 阈值对银行、周期、消费含义完全不同。

建议：

- **PB 使用归母净资产**（并考虑少数股东权益、商誉影响）；
- **PE 支持 TTM 与扣非口径**；亏损、微利输出 `None`，不要把负值/极大值混入排序；
- **历史估值分位**：当前 PE/PB 在自身 5–10 年历史中的分位，以及 PE-ROIC 二维矩阵（质量-估值）；
- **轻量内在价值 / 安全边际框架**：不追求复杂 DCF，可用 EPV、FCF Yield、股息+回购收益率给出可解释的安全边际下限，并在报告中标注假设；
- 估值规则从绝对阈值逐步过渡到「行业分位 + 自身历史分位」的组合。

### 1.2 质量指标已有雏形，但缺「资本配置」视角

现有指标已包含：`roic`、`roe`、`cfo_to_ni`、`cfo_to_revenue`、`accrual_ratio`、`interest_coverage`、`dividend_yield`、`payout_ratio`、`gross_margin`、`net_margin`、周转率等，基础不错。建议补齐真正决定长期复利质量的项：

- **ROIC 的趋势与稳定性**（5 年中位数、波动），比单期值更有判断力；
- **Owner earnings 口径**：经营现金流 − 维持性资本开支，并与净利润交叉验证（`fcff` 已有，但需明确口径与用途）；
- **股数稀释**（回购 vs 增发）与 **有息负债 / EBITDA**；
- **应收/存货的绝对周转天数**，而不只是 `receivable_divergence` 这类同比背离（背离检测是过滤异常，不是衡量质量）；
- **治理与风险结构信号**：审计意见类型（非标）、控股股东/关联交易、违规/诉讼标记等。清理 knowledge 模块后这些完全缺失；不必恢复知识库，可考虑把少量结构化字段纳入快照表。

### 1.3 预设过多，且 evidence 是「假证据」

现状（`backend/screener/seeds.py`）：

- 8 个内置预设：核心资产、高成长、深度价值、质量价值 GARP、周期反转、金融价值、银行价值、保险价值；
- 三套金融预设的 evidence 仍共用同一条过时的「5 年超额 +11.45%」，不是本次 run 的真实统计。

建议：

- **收敛为 4 个清晰风格**：质量、深度价值/安全边际、质量价值 GARP、周期/困境反转；银行、保险等行业专用规则单独归类，不占通用预设；
- **evidence 自动生成**：样本数、命中标的 ROIC/PE/PB 中位数、相对基准超额、样本前后半段是否稳定；否则写死的「历史证据」会误导决策。

---

## 二、可信度层：价值投资最怕「看起来对，其实有偏」

### 2.1 幸存者偏差与前视偏差（当前最大的架构隐患）

- 回测候选池依赖 `backend/screener/pool.py` 的 `filter_pool(spot, ...)`：`spot` 是**今天的快照**，用它过滤当前 ST、停牌、小市值、非 A，然后回测历史年度。这等于用今天才知道的信息选择历史样本，会系统性高估收益；
- 退市股票已不在今日 spot 中，样本天然只剩幸存者；
- **修复方向**：回测宇宙应基于「历史每日存在的可交易标的」，ST/停牌/上市时长按**调仓时点**判断，需要历史状态快照或至少从上市日、退市日推导。这一项比多写几个指标重要得多。

### 2.2 财务 PIT 口径不统一

- `backend/screener/backtest.py` 用 `announcement_date` 做披露映射，但实时筛选路径的最新报告期按 `today − 45 天` 推断，与回测法定披露截止日（Q1 4-30、Q2 8-31、Q3 10-31、Q4 次年 4-30）口径不一致 → **回测和实时选出的股票不是同一套规则**；
- `_PERIOD_RANK` 在 `screening.py`、`service.py`、`valuation.py`、`routes/runs.py` 四处重复定义，`Semi/Q2`、`Annual/Q4` 的映射容易漂移；
- `announcement_date` 在 DTO/仓储层存在丢失问题，PIT 无法端到端保证。

建议：抽成单一 `domain/financials.py`，统一承接报告期排序、TTM、年化、期次日期、披露截止日、单位换算；实时与回测共用同一个「报告期可得性」函数。

### 2.3 复权与价格口径仍然混写

- 腾讯不复权行情与新浪不复权 close + 后复权 `adjusted_close` 混存同一张 `stock_prices`，且缺少 `source`、`adj_type` 字段；
- 对价值投资更关键的是：**估值（PE/PB）必须用不复权真实价格和当前股本，收益/追踪必须用复权价**。建议在 schema 和 repository 层显式表达用途，而不是靠调用方约定；
- 同时补唯一约束与 `(date)` 索引，避免重复行污染估值与收益。

### 2.4 回测统计口径偏弱

- 只有沪深 300（H00300）一个基准，中小盘、全市场策略会失真；建议至少加中证 500 与全 A 等权；
- 成本模型缺印花税、滑点、冲击成本；停牌按 0 收益、最大回撤仅按调仓日净值、每年约 3 期再平衡——这些简化可保留，但**报告必须明确声明简化口径**；
- 缺样本外 / 滚动验证与参数敏感性检验（已有 `split_sample_stats` 前后半段切分，可进一步做 walk-forward），否则预设容易过拟合；
- 前瞻跟踪 `outcomes.py` 只算单票收益，缺「等权组合相对基准超额」与「持有期最大回撤」。

---

## 三、架构简化层：砍掉不产生价值判断的部分

### 3.1 统一「指标注册表」

现状：指标定义在 `seeds.py`、计算在 `screening.py / valuation.py`、快照白名单在 `screening.py`、覆盖率在 `service.py`、文档里的指标数 48/42/49 三处不一致。

建议建立单一 `registry`：每个指标包含 key、中文名、单位、依赖输入、类别（快照/估值/质量/财务）、计算函数、缺失处理；规则、覆盖率、报告、前端展示全部从它派生。这是简化，会消掉多处重复和文档漂移。

### 3.2 收敛执行与数据管道

- 两套 akshare 子进程执行器合并为一套（代理、超时、错误语义统一）；
- 日更 `market_data_update` 与财务 `financial_data_update` 不写 freshness，且 16:30 选股早于 18:00 日更，顺序本身是错的；应改为「日更完成 → 记 freshness → 再触发选股」的统一管道，而不是依赖墙钟时间；
- `upsert_metrics_batch` 逐期 DELETE、回测财务按期全表扫描，在 5000 只股票 × 多期规模下是明显性能债；
- `backfill_outcomes` 每条 run 重复拉全量指数、逐行删插，可批量化。

### 3.3 可以砍或冻结的低价值复杂度

- `pledge_snapshot`：数据源稳定性与价值投资相关性都一般，若维护成本大于收益，建议停调度、仅留表；
- `industry_ranking` 与行业分位功能重叠：若只用于报告展示，可合并进报告层一次计算，不必单独成为调度/页面能力；
- `compose` 的 `intersection/flatten/union` 多模式导致非 union 报告退化为旧文本匹配；建议先只保留 union，待报告生成统一走结构化规则结果后再扩展；
- `earnings_yield_spread`：原以为没有无风险利率数据源，复核发现已接入 10 年期国债收益率（`fetch_bond_rate`），删除与否待确认，避免「看似专业实则无依据」的指标；
- 死配置、死代码、未用依赖（`openai`、`langgraph`、向量/embedding 相关、`vue-echarts`、`pinia` 等）按既有排查报告清理。

### 3.4 建议的后端分层

```
market（数据源与标准化）
  └─ domain/financials.py   报告期 / TTM / 年化 / 披露日 / 单位（单一来源）
screener
  ├─ registry.py            指标注册表（定义 + 计算元数据）
  ├─ universe.py            历史可交易宇宙（PIT，去幸存者偏差）
  ├─ valuation.py           估值与安全边际
  ├─ quality.py             盈利质量与资本配置
  ├─ screens/               预设规则（4 类风格）
  ├─ backtest/              回测（统一口径 + 基准 + 成本）
  ├─ outcomes/              前瞻跟踪（组合视角）
  └─ report/                投资备忘录产物
```

前端保持三个页面即可，但报告应升级为**投资备忘录**：结论摘要、命中理由、关键财务指标、估值分位、风险提示、数据口径与限制声明——而不是只罗列规则命中。这比增加图表更有价值投资价值。

---

## 四、建议推进顺序（2026-12-22 修订：先简化，再优化）

### 第一批 S1：简化——删除与清理（当前执行）

| 项 | 内容 |
|---|---|
| 删除低价值功能 | `pledge_snapshot` 质押快照链路、`industry_ranking` 行业相对排名、`compose` 的 intersection/flatten 模式（仅保留 union）、`earnings_yield_spread`（待二次确认） |
| 删死代码 | `backtest_data.py` 未使用的 `_load_day_closes/_load_day_volumes`、`ingest.py` 的 `_child_single` |
| 依赖与配置清理 | `pyproject.toml` 删 `openai`/`langgraph`/opentelemetry；声明实际在用的 `pymysql`、`psycopg2-binary`；重生成 `uv.lock`；修复 `.pre-commit-config.yaml` 残留 `research/schemas.py`；删除死配置（`DEBUG`/`AKSHARE_ENABLED`/`YFINANCE_ENABLED`/`EVENT_LOG_RETENTION_DAYS`）；重写 `.env.example` 与 `config.py` 对齐 |
| 仓库卫生 | 删除孤儿 PDF、`presets_qualitative_backup.json`、`main_board_stocks.csv`（改为取消跟踪）；删 `docker/Dockerfile.backend`；修 `docker/init.sql` 过期注释；`Makefile` 删除失效目标；`.gitignore` 补 cache |
| 前端依赖清理 | 移除未使用的 `vue-echarts`、`pinia`（`main.ts` 的 `createPinia()` 一并移除）；同步 `frontend/README.md` |
| 文档同步 | README / USAGE / backend README / ARCHITECTURE 删除已下线功能描述 |

### 第二批 S2：简化——去重与统一

- `_PERIOD_RANK` 四处重复定义（`screening.py` / `service.py` / `valuation.py` / `routes/runs.py`）→ 抽成单一 `screener/periods.py`；
- 指标定义 / 计算 / 覆盖率的「指标注册表」单一来源；
- 两套 akshare 子进程执行器（`market/akshare_executor.py` 与 `ingest.py::_run_child`）合并；
- 数据管道顺序：日更完成 → 写 `freshness` → 再触发选股，不再依赖 16:30/18:00 墙钟时间；采集失败统一写 freshness error。

### 第三批：优化——可信度与性能

- 统一 PIT 报告期口径（实时与回测共用「报告期可得性」函数）；
- 回测宇宙去幸存者偏差/前视偏差；
- 复权/价格口径显式化（`source`/`adj_type`）+ 唯一约束 + `(date)` 索引；
- 基准（中证 500/全 A）+ 成本模型 + 口径声明 + 回测/实时期一致性测试；
- 并发触发 409、pool 校验、`upsert_metrics_batch` 批量写、回测财务加载优化、`backfill_outcomes` 批量化；
- 前端交互与打包问题（图表红绿、类型偏差、echarts/Element 按需引入）。

### 第四批：方法论——价值投资改造

- 归母 PB、扣非/TTM PE、历史估值分位、轻量安全边际；
- ROIC 趋势/稳定性、owner earnings、股数与资本配置质量、治理信号；
- 预设收敛为 4 类风格 + 自动 evidence；报告升级为投资备忘录。

**建议起点**：先完成 S1（删除与清理），让后续改动的地基更干净；S2 去重紧随其后，再进入第三批可信度优化。

---

## 五、待讨论的问题

1. **数据可得性边界**：历史 ST/退市/停牌状态、历史财务公告日、无风险利率、历史股本——现有 akshare 接口能稳定拿到哪些？拿不到的部分是接受降级并在报告声明，还是值得引入新数据源？
2. **风格收敛取舍**：8 个预设收敛为 4 类，金融/银行/保险是否保留为行业专用预设？有无你最常用的风格不能砍？
3. **估值复杂度**：只做「归母 PB + TTM/扣非 PE + 历史分位」，还是引入轻量 DCF/EPV 安全边际？
4. **去幸存者偏差的投入**：是否需要为回测单独建历史宇宙/状态快照，这会是本系列里工作量最大的一项。
5. **模块精简范围**（已决定）：`pledge_snapshot`、`industry_ranking`、`compose` 的 intersection/flatten、`earnings_yield_spread` 删除；其中 `earnings_yield_spread` 复核发现已接入国债收益率，尚待二次确认。
6. **前端定位**：报告升级为投资备忘录是否优先于数据看板/行业排名类页面？

---

## 六、全仓可优化项（合并自原 2026-12-22 排查报告 P1/P2 未完成项）

> 来源：`docs/audit/2026-12-22-codebase-optimization-audit.md`（已合并删除）。P0 九项已在 `a984963` 修复（另需用户轮换外部 MySQL 密码）；以下为尚未处理的 P1 / P2 项。标注「S1」的条目已纳入 `docs/plan/2026-12-22-simplification-batch1.md`。

### 6.1 数据库 / 数据质量

- `market.stock_prices` 缺少 `(date)` 单列索引；按 `date` 过滤/聚合同样扫全表。建议加索引，并把 `ticker ~ '^[603]'` 改为可走索引的前缀条件。
- 两套价格口径混写同一张表：`market/service/price_service.py` 用腾讯 `stock_zh_a_hist_tx`（不复权、无 `adjusted_close`/`outstanding_share`，`amount` 当 `volume`），与新浪 + hfq 主口径不一致。建议统一或补齐复权字段/显式 timeout。
- `financial_metrics` / `data_freshness` 无唯一约束；`FinancialRepository` 靠先查后插，并发/重复会重复行。建议加 `UNIQUE (ticker, fiscal_year, fiscal_period, metric_name)`、`UNIQUE (ticker, data_type)` 并配 `ON CONFLICT`。
- `FinancialRepository.get_for_ticker` 期间排序按字符串（`Annual < Q1`）；建议 `CASE` 或存排序键。
- DTO 丢字段：`FinancialMetricEntry` 丢 `announcement_date`/`metric_unit`，`PriceEntry` 丢 `outstanding_share`；`FreshnessEntry.from_model` 引用不存在的 `last_fetched_at`（应为 `checked_at`）。
- 日更快照 OHLCV 未统一 `_as_float`、无 `raise_for_status()`、无最小行数校验、`on_conflict_do_nothing` 同日重跑无法纠错；日更不写 `DataFreshness`，且默认调度选股 16:30 早于日更 18:00。
- 新鲜度看板默认 `limit=100/1000` 截断（实际 5000+ 票）、空集合 `all_fresh=True`、`status` 过滤的是库内 ok/error 而非响应里的 health。
- 两套 akshare 子进程执行器不一致（S1 仅列死代码/配置清理，执行器合并归 S2）；采集失败静默成功路径丢 freshness error；财务接口在 HTTP 请求内同步起子进程最长 60s。
- `upsert_metrics_batch` 实为逐票逐期 DELETE + ORM add_all（全市场 ~5000 次/期）；`backtest_data.py` 按报告期循环全表查且 `financial_metrics` 无 `(fiscal_year, fiscal_period)` 索引。

### 6.2 screener 逻辑 / 性能

- 非 union 模式报告退化（S1 删除 intersection/flatten 后自然消除）。
- 触发并发竞态：`trigger_run` 先查 active 再 add/flush，并发时唯一索引抛 `IntegrityError` → 500；应捕获并转 409。
- `pool` 参数无校验：拼错静默 0 候选 completed；建议 `Literal`/白名单 422。
- 实时最新报告期按 `today-45天` 推断，与回测法定披露截止日口径不一致。
- TTM `values.get((year-1,"Q4")) or values.get((year-1,"Annual"))` 吞掉 0.0。
- 热路径重复计算：行业分位全池算派生指标、`_rule_value` 每条规则每票重算、compose union 每预设再全池筛选 → 建议每票每轮预算一次指标字典（行业分位 S1 删除）。
- 报告「标准吻合度」遗漏 insufficient。
- 三套金融预设 evidence 都写「5年超额 +11.45%」，与口径修正后回测结论不符（探测记录已移入 `docs/archive/plan/2026-12-14-backtest-validity-probe.md`），会误导报告。
- 入口细节：`/runs` 固定 50 无分页、`get_run` 返回绝对 `report_path`、`presets.py` `include_inactive` 默认 True 令过滤分支不可达。
- 事实检查细节：`pledge_ratio > threshold_low` 把 20.0 归 pass（S1 删除质押检查）；`run_fact_checks` 声明 async 全同步；应收背离 `ratio_floor` 不可配；`_UNIT_MAP` 缺多个指标单位。
- `seeds.insert_builtin_seeds` 每次全删 `metric_defs` 重插（与注释不符）。
- 死代码：`backtest_data.py _load_day_closes/_load_day_volumes`、`ingest.py _child_single` 无调用方（S1 删除）；`run_screener` ~300 行、`build_report` ~315 行建议拆分。
- `outcomes.backfill_outcomes` 循环内每条 run 重复拉全量指数 + 逐行删插；缺测试。

### 6.3 前端

- `StockChart.vue` 倒序数据后用正序下标判红绿 → 成交量柱颜色与 K 线相反。
- `FinancialBars.vue`：`fiscal_period` 仅 Q1/Q4/Annual 导致 label 重复无年份；`metric_value` 可能 null；负值宽度为负；A 股「元」显示 `$B`（`Market.vue` 的 `operating_margin` 后端不存在，为死卡片）。
- `Market.vue` 自动拉取失败静默且本次会话不再重试；`api.ts` ticker 未 `encodeURIComponent`。
- `System.vue` 同一接口重复请求、加载失败误显「已停止」、单卡 `:span=6` 留白。
- `api.ts` 类型与后端偏差：`useRunScreenerSchedule` 仍声明 `task_id/task_key`；`ScreenerJudgement` 缺 `recommend`；多处 `any`；`headers` 合并被 `...options` 覆盖；不支持 `signal`/超时。
- 打包：`echarts` 全量引入、Element Plus 全量引入；`vue-echarts`、`pinia` 装了未用（S1 清理）。
- 轮询终态判断不完整；路由无 404 兜底/标题；`CommandPalette` 缺 dialog 语义/焦点陷阱；`StockSearch` 卸载未清防抖定时器；`index.html` 主题值未校验。
- `frontend/README.md` 仍写 `src/types/`、`npm run gen`、`vue-echarts`，漏 `FinancialBars.vue`（S1 部分清理）。

### 6.4 运维 / 配置 / 文档

- `.pre-commit-config.yaml` mypy 仍检查已删除的 `research/schemas.py`；`.venv` 里也没装 mypy（S1）。
- `pyproject.toml` 依赖与现实不符：`openai`、`langgraph`、`opentelemetry-*` 无引用；`uv.lock` 仍锁着已删包；`pymysql` 被 import 但未声明；`psycopg2-binary` 只在 dev extra（S1）。
- `.env.example` 与 `config.py` 严重漂移（S1）；本机 `.env` 仍留 `LLM_PROVIDER/OPENAI_*/SECRET_KEY`（未入库）。
- 备份恢复文档不可执行：`USAGE.md` 恢复步骤宿主机/容器路径不一致；`backup_db.ps1` 注释指向 `.sql` 实为 `.sql.gz`；`backup_pg.ps1` 硬编码 `E:\Project\ai_research_OS\backups`；`backup_db.ps1` 未判断容器是否在运行。
- `Makefile` 残留失效目标 `ingest-sample`、Unix 写法（S1）；`start-dev.cmd` 不等 PG 健康检查、不跑/提示迁移；文档主推 Windows 一键启动但命令多为 Bash 写法；Python 版本文档 3.13/3.14 不一致。
- 文档写支持美股 yfinance / `?provider=yfinance`，代码无 yfinance 导入、路由无 `provider` 参数；`YFINANCE_ENABLED` 死配置（S1）。
- `docker/Dockerfile.backend` 无人引用且安装顺序坏；`docker/init.sql` 注释与现状相反；postgres 镜像仍是 `pgvector/pgvector:pg16`（S1 部分清理）。
- 文档小漂移：指标数 48/42/49 三处不一致（实际 49）；USAGE 调度表 `market_data_update` 写 2:00 实为 18:00、漏 `pledge_snapshot`；`backend/README.md` 多处 `tools/...` 实际在 `scripts/`、遗留表删除时间写错；多处仍写「表保留/表已删」自相矛盾；残留 `company/document/knowledge` 注释（`core/background.py`、`exceptions.py`、`core/market_sync.py`、`market/routes/__init__.py`、`freshness_service.py` 等）。
- `.gitignore` 与跟踪文件：5 个孤儿 PDF、`backend/data/presets_qualitative_backup.json` 无引用仍跟踪；`main_board_stocks.csv` 被忽略但仍跟踪；缺 `.pytest_cache/`、`.ruff_cache/`；`uploads/processed` 规则已无意义（S1）。
- `run_market_sync.py` 未做 `sys.path` 处理；`show_run.py` 硬编码 run_id 并打印已退役 `confidence`；脚本用法示例多为 Bash 前缀混 Windows 路径。

### 6.5 P2 — 维护性 / 测试缺口 / lint 债

- 全仓 ruff：**155 errors**（E501 61、I001 38、F401 25、E402 24 等，68 个可自动修），**78 files would be reformatted**；mypy 未安装且检查范围不含 `api/app.py`。
- 后端测试缺口（按价值排序）：`_latest_financials` 多期混合、`ttm_value` 上年 Q4=0、`_percentile` 并列、pledge=20.0 边界（S1 删质押）；`outcomes.backfill_outcomes`；intersection/flatten 报告端到端（S1 删模式）；非法 pool / 并发触发 409；`float_market_cap` 规则；`PriceService._background_refill` 真实 session 生命周期；`FinancialService` 解析与失败路径；`market_sync._fetch_snapshot` 字符串/失败/少行；`RedisCache` 坏 JSON/ttl=0；`get_container` 异常回滚路径。
- `get_container` 用 `async for session in get_db()` 包装，路由异常不 `athrow` 进 `get_db`，`except` 回滚分支难触发；conftest 又 override 掉 `get_container`，问题长期不可见。建议直接 `Depends(get_db)`。
- 手动触发 `/scheduler/run/{job}` 同步阻塞请求且绕过 `max_instances=1`；APScheduler 未设 `misfire_grace_time`，休眠/阻塞错过触发点会静默跳过。
- `/health` 恒返回 ok；DB 启动失败只 warning 仍启动；无通用结构化 500 handler（文档宣称有）；请求日志无状态码/耗时。
- 关闭流程：`shutdown(wait=False)` 不等任务、`RedisCache.close()` 从未调用。
- 死配置：`DEBUG`、`AKSHARE_ENABLED`、`YFINANCE_ENABLED`、`EVENT_LOG_RETENTION_DAYS` 无引用（S1）；`ConfigurationError`/`DocumentParsingError`/`AuthenticationError`/`AuthorizationError` 生产零引用；`RedisCache` 大部分方法无调用方。
- `logging.py` 把 `sqlalchemy.engine` 降到 WARNING，令 `DATABASE_ECHO=true` 失效；未显式配置 root logger。
- `backend/main.py` 默认 `0.0.0.0` + reload；`docker-compose.yml` 开发口令/端口发布到 `0.0.0.0`；本地工具可接受，建议 compose 端口绑 `127.0.0.1` 并在 README 注明边界。
- `alembic/env.py` 用 `set_main_option` 传 URL，密码含 `%` 会触发 ConfigParser 插值错误；`config.py` 默认 `/home/wsm/...` Linux 路径；`env_file=".env"` 相对 CWD。
- `conftest.py` 仍创建无用的 `akshare` schema；`tests/test_screener_api.py` `"knowledge" not in data` 历史守卫可删。

> 原排查报告「已核实无问题 / 可保持」段：Alembic 线性链单 head、无 `.env`/密钥入库、后台任务强引用、行情复权回填与 staging 重建有测试覆盖、预设与事实检查口径、调度基础防护、前端安全渲染与构建；随代码演进需重新核对，不再单独保留。

---

## 七、历史观察项（摘自已归档 `docs/archive/plan/optimization-roadmap.md`）

> 2026-12-02 ~ 12-11 的 v3–v6 优化路线图 71K 已归档（内容已被本审视取代，多数批次已完成或随模块下线失效）。仅保留仍可能有效的观察项：

| 项 | 触发条件 / 说明 |
|---|---|
| 减持排雷（T6b） | 原计划挂观察；注意 S1 已删除质押检查，若重启排雷需重新评估数据来源与维护成本 |
| 候选股自身历史估值分位 | 跑几轮真实 run 后，「规则命中但估值论证弱」影响使用时（本审视第四批已列为方法论方向） |
| 推荐个股归因表 | `run_outcomes` 攒 3~4 轮数据后，亏损归因成为复盘瓶颈时 |
| verified 预设定期复盘脚本 | 人工复盘频率高到需要脚本化时 |
| 存贷双高 / KAM 红旗 | 数据源落实后（需利息收入/利润表明细） |
| 历史 ST / 退市股完整数据 | Tushare Pro 等付费源；影响回测绝对收益可信度 |
| 架构债 A1 screener 越权写 market schema；A2 core 反向依赖 screener；A3 行情快照双轨制；runs 无分页 | 下次自然动对应文件时顺带处理（不做顺手重构） |
| 已明确放弃 | 复活质量价值/成长流派（阈值调参救不活）、仓位/卖出/择时（与定位不符）、并行里程碑仪式 |
