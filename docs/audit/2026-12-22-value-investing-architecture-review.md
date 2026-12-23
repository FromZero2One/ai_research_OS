# 项目架构审视与优化建议（2026-12-22）

> 背景：项目已下线 company / document / knowledge 三个模块，当前业务只保留 **Market Center（行情数据）** 与 **Screener（确定性选股引擎）**，前端为选股 / 行情 / 系统状态三个页面。
> 本文从「价值投资金融架构师」角度审视，目标是判断项目距离「可信赖的价值投资研究与决策支持」还缺什么，以及哪些部分可以简化。
> **2026-12-22 合并**：原 `docs/audit/2026-12-22-codebase-optimization-audit.md` 的未完成排查项已并入本文第六节，原文件已删除；其 P0 九项已修复并提交 `a984963`（「修复安全与正确性问题 :」），不再展开。
>
> **2026-12-22 修订（用户决策）**：优先级调整为 **先简化 → 再优化 → 最后方法论**。用户已确认删除 4 项低价值功能：`pledge_snapshot` 质押快照、`industry_ranking` 行业相对排名、`compose` 的 intersection/flatten 模式、`earnings_yield_spread`。
> 注：核查代码发现 `earnings_yield_spread` 实际已接入 10 年国债收益率（`fetch_bond_rate` → `candidate["bond_yield_10y"]`），并非「无数据源」；删除前需再次确认是否照删（会同时移除两个预设的该条规则与 run 内一次国债拉取）。
> 简化第一批实施计划见 `docs/plan/2026-12-22-simplification-batch1.md`。
>
> **优化进度（2026-12-23 更新）**
> - **已完成并推送**：
>   - 第一批 S1 简化（删除与清理）：`41a4942`，计划 `docs/plan/2026-12-22-simplification-batch1.md`；
>   - 第二批 S2 简化（去重与统一）：`ae4424a`，计划 `docs/plan/2026-12-23-simplification-batch2.md`；
>   - 第三批 S3 优化（性能债与正确性 A+B）：`1fa42b6`，计划 `docs/plan/2026-12-23-simplification-batch3.md`。
> - **下一步执行**：第四批 S4（按建议优先级：**WP-F 回测重跑与证据重裁** → 回测方法学 C → 前端修复 → 运维与 P2 清理），计划 `docs/plan/2026-12-23-s4-backtest-and-remaining.md`。**进度（2026-12-23 15:15 暂停记录）**：Task 1 Step 1–2 完成（数据基线、`candidate_count` 审计字段与验收脚本 `tools/verify_backtest_acceptance.py`，定向 73 passed）；Step 3 首跑因财务补拉批量 INSERT 超 asyncpg 32767 参数失败（已修 `screener/ingest.py::upsert_metrics_batch` 按 2000 行分批 + 回归测试 31 passed）且 `_load_financials_by_period` 慢（约 30 分钟/11GB），已停进程、无 v8 报告；2025Q3/2026Q2 补拉中途停止已回滚（仍 6/5 指标），恢复步骤见计划 Step 3；Task 2–4 未开始。
> - **未开始**：第五批 S5 方法论改造（估值深化、质量与资本配置、预设收敛为 4 类、报告升级为投资备忘录）。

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

### 第一批 S1：简化——删除与清理（已完成 `41a4942`）

| 项 | 内容 |
|---|---|
| 删除低价值功能 | `pledge_snapshot` 质押快照链路、`industry_ranking` 行业相对排名、`compose` 的 intersection/flatten 模式（仅保留 union）、`earnings_yield_spread`（待二次确认） |
| 删死代码 | `backtest_data.py` 未使用的 `_load_day_closes/_load_day_volumes`、`ingest.py` 的 `_child_single` |
| 依赖与配置清理 | `pyproject.toml` 删 `openai`/`langgraph`/opentelemetry；声明实际在用的 `pymysql`、`psycopg2-binary`；重生成 `uv.lock`；修复 `.pre-commit-config.yaml` 残留 `research/schemas.py`；删除死配置（`DEBUG`/`AKSHARE_ENABLED`/`YFINANCE_ENABLED`/`EVENT_LOG_RETENTION_DAYS`）；重写 `.env.example` 与 `config.py` 对齐 |
| 仓库卫生 | 删除孤儿 PDF、`presets_qualitative_backup.json`、`main_board_stocks.csv`（改为取消跟踪）；删 `docker/Dockerfile.backend`；修 `docker/init.sql` 过期注释；`Makefile` 删除失效目标；`.gitignore` 补 cache |
| 前端依赖清理 | 移除未使用的 `vue-echarts`、`pinia`（`main.ts` 的 `createPinia()` 一并移除）；同步 `frontend/README.md` |
| 文档同步 | README / USAGE / backend README / ARCHITECTURE 删除已下线功能描述 |

### 第二批 S2：简化——去重与统一（已完成 `ae4424a`）

- `_PERIOD_RANK` 四处重复定义（`screening.py` / `service.py` / `valuation.py` / `routes/runs.py`）→ 抽成单一 `screener/periods.py`；
- 指标定义 / 计算 / 覆盖率的「指标注册表」单一来源；
- 两套 akshare 子进程执行器（`market/akshare_executor.py` 与 `ingest.py::_run_child`）合并；
- 数据管道顺序：日更完成 → 写 `freshness` → 再触发选股，不再依赖 16:30/18:00 墙钟时间；采集失败统一写 freshness error。

### 第三批 S3：优化——性能债与正确性（已完成 `1fa42b6`）

- **已完成（A 性能债 + B 正确性）**：`market.stock_prices(date)` / `financial_metrics(fiscal_year, fiscal_period)` 索引与 `(date)` 谓词、`financial_metrics`/`data_freshness` 唯一约束 + `ON CONFLICT` 批量写、回测财务按报告期批量查询、`backfill_outcomes` 基准一次拉取 + 批量删写；触发并发 409、`pool` 白名单 422、实时/回测报告期口径统一、TTM 0.0 边界、DTO 字段往返与 `from_model` 修复；新鲜度看板不截断、`status` 按 health 过滤、无记录 `all_fresh=False`；三套金融预设证据降为 `neutral`、报告吻合度纳入 `insufficient`；日更快照清洗/最小行数/同日纠错、财务接口缓存 miss 后台补采 + 24h 负缓存；同轮筛选跨预设共享指标计算缓存；`run_fact_checks` 同步化、`ratio_floor` 可配、种子按 key 幂等 upsert、`_UNIT_MAP` 由 registry 派生。
- **未完成（转入 S4 回测方法学 C）**：回测宇宙去幸存者偏差（历史 ST/退市/停牌状态）、2013 年前旧行业代码映射、复权/价格口径显式化（`price_service` 腾讯源与新浪主口径统一、`source`/`adj_type`）、基准扩展（中证 500/全 A）+ 成本模型参数化 + 回测/实时期一致性测试。

### 第四批 S4：回测可信度与剩余优化（计划已落盘，待确认后执行；`docs/plan/2026-12-23-s4-backtest-and-remaining.md`）

1. **WP-F 回测重跑与证据重裁**：用当前修复后的口径（H00300 全收益基准、乘法后复权、逐日流通股本、行业历史、卫生过滤、报告期口径统一）重跑 8 套预设 × 主窗口 2010-09-01~最新 + 子窗口 2015/2018，产出 `summary-v8*.md`（v6/v7 留存为历史基线）；按新结果重裁 `PRESET_EVIDENCE`（grade/note）与定时默认预设（`SCREENER_SCHEDULE_PRESETS`）。
2. **回测方法学（C 类）**：历史 ST/停牌/退市状态可得性、旧行业代码映射、价格口径统一与显式化、基准与成本模型、回测/实时期一致性测试；数据源不可得项明确降级并写入声明。
3. **前端修复（§6.3）**：图表红绿/标签/负值/单位、自动拉取重试、`encodeURIComponent`、`System.vue` 重复请求与失败态、`api.ts` 类型与 `headers`/`signal`、轮询终态、路由兜底、无障碍与清理定时器、按需打包。
4. **运维/P2 清理（§6.4/§6.5）**：备份恢复脚本与文档、`start-dev.cmd`、调度手动触发与 `misfire_grace_time`、健康检查与 500 handler、关闭流程、日志/配置/安全边界、遗留小项与测试缺口。

### 第五批 S5：方法论——价值投资改造（未开始）

- 归母 PB、扣非/TTM PE、历史估值分位、轻量安全边际；
- ROIC 趋势/稳定性、owner earnings、股数与资本配置质量、治理信号；
- 预设收敛为 4 类风格 + 自动 evidence；报告升级为投资备忘录。

**当前状态**：S1–S3 已落地并推送；S4 Task 1 进行中（Step 1–2 完成，Step 3 回测重跑因财务补拉 bug 修复与性能问题暂停，无 v8 报告；恢复步骤见计划文件），Task 2–4 未开始；后续结果再决定预设证据 grade、禁用/启用与定时默认预设。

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

> 来源：`docs/audit/2026-12-22-codebase-optimization-audit.md`（已合并删除）。P0 九项已在 `a984963` 修复（另需用户轮换外部 MySQL 密码）。
>
> **2026-12-23 进度**：S1 `41a4942`、S2 `ae4424a`、S3 `1fa42b6` 已修复本节大部分条目——6.1 除价格口径双轨/`source`/`adj_type` 外全部；6.2 除入口细节、巨型函数拆分、架构债外全部（并发 409、pool 白名单、报告期口径、TTM 0.0、指标预算缓存、吻合度含 insufficient、金融预设证据暂降 neutral、事实检查同步化/`ratio_floor`/单位补全、种子幂等 upsert、`backfill_outcomes` 批量化、死代码删除）；6.4 中 S1 负责的依赖/配置/仓库卫生/文档清理项；6.5 中 `backfill_outcomes`、非法 pool/并发 409、`FinancialService` 解析与失败路径、`market_sync` 快照清洗/失败/少行、`ttm_value` 0.0 等测试缺口。以下**仅保留尚未处理项**（S4 计划见 `docs/plan/2026-12-23-s4-backtest-and-remaining.md`）。

### 6.1 数据库 / 数据质量（剩余项）

- 两套价格口径混写同一张表：`market/service/price_service.py` 用腾讯 `stock_zh_a_hist_tx`（不复权、无 `adjusted_close`/`outstanding_share`，`amount` 当 `volume`），与新浪 + hfq 主口径不一致；且缺 `source`/`adj_type` 显式标记。归 S4 回测方法学/价格口径统一。
- 一次性数据/脚本遗留：`conftest.py` 仍创建无用的 `akshare` schema；`tests/test_screener_api.py` 的 `"knowledge" not in data` 守卫；`run_market_sync.py` 未做 `sys.path` 处理；`show_run.py` 硬编码 run_id 并打印已退役的 `confidence`。

### 6.2 screener 逻辑 / 性能（剩余项）

- 入口细节：`/runs` 固定 50 无分页、`get_run` 返回绝对 `report_path`、`presets.py` `include_inactive` 默认 True 导致过滤分支不可达。
- 巨型函数拆分：`run_screener`（~300 行）、`build_report`（~315 行）。
- 架构债：screener 越权写 market schema、core 反向依赖 screener、行情快照双轨（`price_service` 与 `market_sync`）、`get_container` 用 `async for get_db()` 包装（异常回滚分支难触发，建议直接 `Depends(get_db)`）。
- 三套金融预设证据文案目前仍是估算值（+0.6%/+2.6%/+1.1%），待 S4 WP-F 重跑后按实跑结果重裁 grade/note 与定时默认预设。

### 6.3 前端（全部待处理，归 S4）

- `StockChart.vue` 倒序数据后用正序下标判红绿 → 成交量柱颜色与 K 线相反。
- `FinancialBars.vue`：`fiscal_period` 仅 Q1/Q4/Annual 导致 label 重复无年份；`metric_value` 可能 null；负值宽度为负；A 股「元」显示 `$B`（`Market.vue` 的 `operating_margin` 后端不存在，为死卡片）。
- `Market.vue` 自动拉取失败静默且本次会话不再重试；`api.ts` ticker 未 `encodeURIComponent`。
- `System.vue` 同一接口重复请求、加载失败误显「已停止」、单卡 `:span=6` 留白。
- `api.ts` 类型与后端偏差：`useRunScreenerSchedule` 仍声明 `task_id/task_key`；`ScreenerJudgement` 缺 `recommend`；多处 `any`；`headers` 合并被 `...options` 覆盖；不支持 `signal`/超时。
- 打包：`echarts` 全量引入、Element Plus 全量引入。
- 轮询终态判断不完整；路由无 404 兜底/标题；`CommandPalette` 缺 dialog 语义/焦点陷阱；`StockSearch` 卸载未清防抖定时器；`index.html` 主题值未校验。
- `frontend/README.md` 仍有旧描述（`src/types/`、`npm run gen`、`vue-echarts`，漏 `FinancialBars.vue`）。

### 6.4 运维 / 配置 / 文档（剩余项）

- 备份恢复文档不可执行：`USAGE.md` 恢复步骤宿主机/容器路径不一致；`backup_db.ps1` 注释指向 `.sql` 实为 `.sql.gz`；`backup_pg.ps1` 硬编码 `E:\Project\ai_research_OS\backups`；`backup_db.ps1` 未判断容器是否在运行。
- `start-dev.cmd` 不等 PG 健康检查、不跑/提示迁移；文档主推 Windows 一键启动但命令多为 Bash 写法；Python 版本文档 3.13/3.14 不一致；`docker-compose.yml` 仍用 `pgvector/pgvector:pg16` 镜像（可选清理）。
- 残留旧描述/注释：`company/document/knowledge` 注释（`core/background.py`、`exceptions.py`、`core/market_sync.py`、`market/routes/__init__.py`、`freshness_service.py` 等）；`backend/README.md` 个别 `tools/...` 与 `scripts/` 混写。
- 本机 `.env` 可能仍留 `LLM_PROVIDER/OPENAI_*/SECRET_KEY` 等旧变量（未入库，与代码无关）。
- 调度：手动触发 `/scheduler/run/{job}` 同步阻塞请求且绕过 `max_instances=1`；APScheduler 未设 `misfire_grace_time`。
- 可观测：`/health` 恒 ok、DB 启动失败只 warning 仍启动、无通用结构化 500 handler、请求日志无状态码/耗时。
- 关闭流程：`shutdown(wait=False)` 不等任务、`RedisCache.close()` 从未调用。
- 日志：`logging.py` 把 `sqlalchemy.engine` 降到 WARNING，令 `DATABASE_ECHO=true` 失效；未显式配置 root logger。
- 安全边界：`backend/main.py` 默认 `0.0.0.0` + reload；`docker-compose.yml` 开发口令/端口发布到 `0.0.0.0`；建议 compose 端口绑 `127.0.0.1` 并在 README 注明边界。
- 配置细节：`alembic/env.py` URL 含 `%` 会触发 ConfigParser 插值错误；`config.py` 默认 `/home/wsm/...`；`env_file=".env"` 相对 CWD。
- 死配置/未用代码：`ConfigurationError`/`DocumentParsingError`/`AuthenticationError`/`AuthorizationError` 生产零引用；`RedisCache` 大部分方法无调用方。

### 6.5 P2 — 维护性 / 测试缺口 / lint 债（剩余项）

- 全仓 ruff 历史债（约 155 errors / 78 文件待格式化；S3 后仍只对改动文件运行）；mypy 未安装且检查范围不含 `api/app.py`。
- 后端测试缺口：`_percentile` 并列、`float_market_cap` 规则、`PriceService._background_refill` 真实 session 生命周期、`RedisCache` 坏 JSON/ttl=0、`get_container` 异常回滚路径等。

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
