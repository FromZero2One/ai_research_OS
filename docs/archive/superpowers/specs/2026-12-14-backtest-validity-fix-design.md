# 回测可信度修复方案（2026-12-14）

> 状态：**D1–D4 已拍板（2026-12-14）；WP-A 已执行，结论与方案修订见第九节；WP-B 起待 docker 依赖启动**
> 触发：v6 生死表（2026-12-11 落档，`backend/screener/reports/summary-v6main-v6w2015-v6w2018.md`）拟用于预设激活/禁用裁决；评审发现收益序列与统计口径存在系统性偏差，结论不足以支撑决策。
> 范围：`backend/screener/` 回测链路 + `market.stock_prices` 日线口径。**前端零改动**（无接口契约变化，报告与汇总均为 Markdown/JSON 落盘）。
> 与上周挂账的关系：12-11 留下的三个待裁决问题（激活哪几套 / 确认禁用哪几套 / 金融价值 -89.96% 回撤是否专项排查）**全部推迟到本方案 WP-F 之后**；其中第三个已有结论——属数据缺陷，不是策略风险（见 Q1）。

---

## 一、问题清单与证据

| 编号 | 问题 | 证据 | 偏差方向 |
|---|---|---|---|
| Q1 | 日线为**减法复权**，高股息老票早年价被减到近 0 甚至为负 | `backtest-金融价值-v6main` 2011-05 期：601288 买 0.14 / 卖 **-0.12**、601166 买 0.51 / 卖 **-1.18**；2014-11 期 601318 买 1.55 / 卖 25.34（+1530%）；取数 SQL `backtest_data._fetch_daily_sync` → `adjust='qfq'` | 高股息低价股收益虚高，恰好命中价值/金融/银行/保险预设 |
| Q2 | 历史市值 = 复权价 × **当前**股本 | `run_backtest_queue.py` 构造 `snapshot_rows` 处 `close * shares_n`；`backtest_data._fetch_shares_sync` 取 `max(TRADE_DATE)` 快照 | 早年市值低估一个量级 → PE/PB 假便宜 → 初筛按 artifact 选股 |
| Q3 | 年化因子写死季度（`nav ** (4/n)`、`×√4`），实际每年 3 期、持有期 2/4/6 月交替 | 16 年窗口 `periods_count=49`；调仓日只落在 4-30 / 8-31 / 10-31 三个截止日；深度价值报告 CAGR 25.20% vs 按实际区间复算 18.77%（超额 20.94% → 15.52%） | 全表 CAGR / Sharpe / Sortino 同向高估 |
| Q4 | 空仓期写 `return=0, bench=0` → 基准被同步冻结 | 同一窗口同一指数，八套预设的"基准CAGR"从 -1.07% 到 +5.85% 互不相同；保险价值 17/49 期空仓、银行价值 13/49 | 基准约 4-5 年走势被抹掉，牛熊双向失真 |
| Q5 | 策略侧复权价（隐含分红再投资）、基准侧沪深300**价格指数**（不含分红） | `backtest_data.fetch_index_daily` → `ak.stock_zh_index_daily('sh000300')` | 高股息策略虚增超额，量级估计 2~3pp/年（**待实测**，见 WP-A） |
| Q6 | 累计期次指标对年度阈值：`roe` 取报告期累计值（半年报/三季报）却比 `roe>8/15`；F10 `roic/fcff` 同期次问题 | v6main 按月平均持仓数（5/9/11 月）：核心资产 11.9 / **2.2** / 7.4，银行价值 6.5 / **1.6** / 5.1，金融价值 16.1 / 8.8 / 15.7；无 roe 规则的周期反转 15.6 / 17.6 / 17.4 平稳 | 中期调仓候选塌方；实时链路 2–8 月与 11 月同样大面积误杀 |
| Q7 | 回测链路不含线上的卫生过滤、行业上限、事实检查 | `backtest.select_portfolio` 只做 quant_rules + rank(20)；线上另有 `filter_pool`（ST/停牌/流动性/小市值）、`cap_by_industry`（8/行业）、7 项 `fact_checks` | 生死表验证的不是线上会跑的那个策略 |
| Q8 | 定性条款零执行（LLM 深判 2026-11-25 已退役） | `service.py:828 has_qualitative=bool(fact_checks)`；`compose_rules` 把纯文本收进 `qualitative_criteria` 后无消费方 | 8 套里 5 套挂着"看起来在检查、实际不检查"的条款，报告呈现与真实判定不符 |
| Q9 | 仓位由候选数决定（n<10 时 `capped_equal_weights` 把余额留现金）= 隐式择时 | 保险价值多数期仅 1–4 只（80–90% 现金）、深度价值 2010–2015 期 1–6 只 | 低回撤来自现金与数据覆盖度，不是选股；早期恰好躲过熊市 |
| Q10 | 自述信息失真 | `run_backtest_queue.py` `total_cost_roundtrip = (1+cb)(1-cs)-1` 显示 -0.0502%，正确口径 `(1-cs)/(1+cb)-1` ≈ **-0.31%**（自述成本低报 6 倍）；`limitations` 硬编码"2021Q3 起、约 3 年"而 v6main 实跑 2010–2026；`--start` 跑法下 `meta.years` 仍为 3 | 读者按自述判断成本与年限，结论错 |
| Q11 | 财务口径缺口：无扣非利润；PB 分母用`股东权益合计`（含少数股东权益、永续债）而市值是归母口径 | `ingest.parse_zcfz_row` 用 `股东权益合计`；`seeds.py` 中 `pb` 描述为「总市值 / (总资产-总负债)」 | 建筑/地产/发永续债的银行系统性显便宜；非经常性损益直接进 PE/ROE/成长 |
| Q12 | `pick_financial_period` 的"4 月用上年年报"靠 dict 插入顺序 + `max()` 平票取先者 | Q4（次年 4-30）与当年 Q1（4-30）截止日同一天 | 当前结果正确但无测试护栏，任何重构都可能翻转成当年 Q1 |

Q1+Q2+Q5 是同一方向的三重叠加，这正是"深度价值/金融/银行/保险/高成长三窗口一致正超额、核心资产/GARP 不行"的最可能解释——**选择偏差，不是阿尔法**。

---

## 二、目标与非目标

**目标**：回测数字达到能进入预设裁决的最低可信度；回测与线上判定链路一致或差异可声明；自述信息与实现一致。

**非目标（防反复）**

- 不把知识库 `fact_checks` 接进回测——知识库只有最新年报，接进去等于全量 `not_found`；只声明差异并单独跑一次参考对照。
- 不做历史 ST 过滤——历史证券简称不可得，用今日 ST 标记筛历史属前视偏差；只补可历史判定的卫生项（停牌/无行情/成交额）。
- 不做参数优化、不改样本外切分方法、不加新预设、不动 `seeds` 的阈值数值。
- 不动前端。
- 不动 `run_outcomes` 前瞻跟踪（取数走 `stock_zh_a_hist_tx` 另一套 qfq 源，是否受影响由 WP-A 探测结论决定）。

---

## 三、工作包拆分

拆分依据 AGENTS「八之二」：改动文件集合零交集，跨包接口先定死；后端为主、无前端刀。

### WP-A 探测与口径决策（0.5 天，可与 WP-B 并行）

| 项 | 内容 |
|---|---|
| 目标 | 把 Q1/Q5/Q6/Q11 的三个未知前置事实一次问清，避免 WP-C 走错路线 |
| 新增文件 | `backend/tools/probe_price_adjust_base.py`、`backend/tools/probe_financial_fields.py`、`docs/plan/2026-12-14-backtest-validity-probe.md` |
| 探测项 1 | 外部库 `akshare.stock_history_daily_info_entity` 的 `adjust` 全部取值与各行数；对 601398/601288/601166/601318/600519/300750 输出 2010–2026 逐年均价，与公开历史收盘对照 |
| 探测项 2 | 本地 `market.stock_prices` 统计：`close<=0` 行数、单票日收益绝对值 >60% 的行数与按年分布（污染范围量化） |
| 探测项 3 | `ak.stock_yjbb_em` 是否含「扣非净利润」、`stock_zcfz` 是否含「归属母公司股东的权益」（当前 `parse_zcfz_row` 只取`股东权益合计`）；外部库 `stock_value_entity` 的 `TRADE_DATE` 历史覆盖范围（能否按日取历史总股本） |
| 探测项 4 | 基准总收益口径可用源实测：中证「沪深300全收益 H00300」在 akshare 的可用函数与历史起点（**当前 Q5 的 2~3pp/年估算即出自此步**） |
| 探测项 5 | `run_outcomes` 用的 `stock_zh_a_hist_tx(adjust="qfq")` 是否乘法口径（若是，前瞻跟踪链不受 Q1 影响，可继续作为主证据源） |
| 验证 | 脚本只读不写库；产出探测记录即交付 |
| 风险 | 外部库字段/权限与预期不符 → D1 落到换源路线，WP-C 工作量由 1 天升到 1.5–2 天 |

### WP-B 统计口径与自述修正（1 天，可与 WP-A 并行；纯代码，不依赖新数据）

| 项 | 内容 |
|---|---|
| 改动文件 | `backend/screener/backtest.py`、`backend/tools/run_backtest_queue.py`、`backend/tools/summarize_backtest.py`、`backend/tests/test_screener_backtest_core.py`、`backend/tests/test_screener_backtest_pit.py` |
| 修 Q3 | `periods` 增加 `sell_date` 与 `period_days`；新增纯函数 `annualize(nav, years)`，`compute_nav_and_stats` / `_segment_stats` 一律按实际区间天数年化，删除 `4.0/n` 与 `×√4`；Sharpe/Sortino 年化因子改 `sqrt(365.25 / 平均持有天数)` |
| 修 Q4 | 空仓期基准照实取区间指数收益（策略侧现金收益默认 0，保守）；新增**不变量测试**：同窗口不同预设的 `bench_cagr` 必须完全相等 |
| 修 Q10 | 成本口径改 `(1-cost_sell)/(1+cost_buy)-1`；`meta.limitations` / `meta.years` 由实跑参数与数据覆盖动态生成；`summarize_backtest` 输出统一 2 位小数、胜率去加号、加「期/年」与「平均暴露度」列 |
| 修 Q12 | `pick_financial_period` 补平票显式判定 + 单测：4-30 之后的调仓日必须返回上年 Q4，禁止依赖 dict 顺序 |
| 验证 | TDD 先写失败用例（年化、基准连续不变量、成本、平票）；对 v6 旧 JSON 做离线重算对照（不重跑数据，几秒出表） |
| 风险 | 新口径与全部 v6 JSON 不可比 → v6 保留为「变更前基线」不覆盖，新结果统一打 tag `v7`；`split_sample` 的前后半 CAGR 随年化变化，结论需重述 |

### WP-C 数据口径重建（代码 1 天 + 灌库见代价；依赖 WP-A 结论与 D1/D2 拍板）

| 项 | 内容 |
|---|---|
| 改动文件 | `backend/screener/backtest_data.py`、`backend/tools/parallel_daily_pull.py`、`backend/tools/pull_daily_verbose.py`、`backend/tests/test_screener_backtest_data.py`（`market/models.py` **不改**——`adjusted_close` 列已存在且当前恒 None，schema 现成） |
| 修 Q1 | `close` 存**不复权**真实收盘（估值/市值口径），`adjusted_close` 存**乘法复权**（收益口径）；复权来源按 D1 三选一 |
| 修 Q2 | `_fetch_shares_sync` 由「最新快照」改为按日历史股本序列；跨包契约先定死：`backtest_data.py` 新增 `market_cap_on(day, tickers, shares_by_date)`，返回 ticker 到市值的映射（无股本的票记 None）；WP-B 在 `run_backtest_queue.py` 里改调它，本包不动该文件 |
| 收益侧 | `SharedData.day_closes` 取 `adjusted_close`，缺失回退 `close` 并在 `meta` 记回退票数 |
| 验证 | 重灌后自查：`close<=0` = 0 行；抽 5 票逐年价与公开历史人工核对；农行 2011→2013、平安 2014→2015 两个高分红区间的复权收益与真实分红再投资收益对照（误差 <1pp） |
| 风险与代价 | **唯一不可逆点**：`stock_prices` 全表 delete+insert。全市场 5371 票 × 16 年 ≈ 2000 万行，逐票实测约 20s → 串行约 30 小时、6 路并行约 5 小时。前置：先跑 `backend/tools/backup_pg.ps1` 全库备份；先小票池试点再全量。重灌期间 PG 写入压力会影响后端读，期间不得触发筛选 run |

### WP-D 财务口径与期次归一（1.5 天；与 WP-B/WP-C 文件零交集，可并行开发，但 pytest 必须串行——历史上并发跑测试互踩 DB 锁）

| 项 | 内容 |
|---|---|
| 改动文件 | `backend/screener/valuation.py`、`backend/screener/screening.py`、`backend/screener/ingest.py`、`backend/screener/seeds.py`、`backend/screener/service.py`、`backend/tests/test_screener_valuation.py`、`backend/tests/test_screener_ingest.py` |
| 修 Q6 | 新增派生指标 `roe_ttm`（TTM 归母净利 / 平均归母净资产）与 `fcf_yield_ttm`（TTM FCFF / 市值）；预设规则切到新指标；**旧 `roe` 指标与历史数据保留不动**（不破坏历史 run 与既有测试）。实时链路共用 `derive_*`，同期受益 |
| 修 Q11 | `parse_zcfz_row` 增 `equity_parent`（归属母公司股东权益）→ `pb` 分母切归母权益；新增 `net_income_adj`（扣非）与 `pe_adj`（扣非 PE），深度价值 / GARP 的估值规则挂 `pe_adj`。两者字段可得性由 WP-A 探测项 3 决定，拿不到则整项挂观察并在 roadmap 记因 |
| 口径断点声明 | `pb` 语义变更属**改公共契约**：预设 `criteria_hash` 变化，与历史 run/历史回测出现对照断点，须在 `docs/plan/optimization-roadmap.md` 变更记录写一行，不改写历史报告 |
| 验证 | TDD 先失败后通过：① 半年报 ROE=8% 的构造样本在 `roe_ttm>15` 下不再被判过；② 少数股东权益占比 40% 的样本切换后 PB 上升；③ 扣非低于归母时 `pe_adj > pe`；④ `required_data_metrics` 对新指标的底层依赖映射齐全（防 12-04 那类 KeyError） |

### WP-E 链路与呈现一致性（0.5 天，必须在 WP-B / WP-C 之后——与 WP-B 同文件）

| 项 | 内容 |
|---|---|
| 改动文件 | `backend/tools/run_backtest_queue.py`、`backend/screener/report.py`、`backend/tests/test_backtest_capping.py`、`backend/tests/test_screener_report_presets.py` |
| 修 Q7 | 回测接 `cap_by_industry(settings.SCREENER_MAX_PER_INDUSTRY)`；补可历史判定的卫生项（停牌/无行情、成交额下限）；`disclaimers` 明确「回测不含 7 项事实检查，线上更严」，另跑一次带 fact_checks 的近 3 年窗口作为**参考对照**（不并入生死表） |
| 修 Q8 | 报告与预设展示处把纯文本定性条款标注为「未评估（LLM 深判已于 2026-11-25 退役）」；`seeds.py` 数据不删（处置方式见 D4） |
| 修 Q9 | `capped_equal_weights` 的现金余额部分按 `BACKTEST_RISK_FREE_RATE` 计息；summary 新增 `avg_invested_exposure`（平均暴露度），让「低回撤是现金给的」这类结论一眼可见 |
| 验证 | 按月平均候选数与平均暴露度报表；月间候选数落差 <3 倍即视为 Q6 已消除 |

### WP-F 重跑与验收（0.5 天，串行收尾）

重跑 v7：主窗口 2010–2026 + 2015/2018 子窗口 × 8 预设，产出 `summary-v7*.md`，与 v6 并列留存（**不覆盖 v6**，作为口径变更前基线）。

验收门槛（任一不过 → 不进预设裁决，回到对应 WP）：

1. `SELECT count(*) FROM market.stock_prices WHERE close <= 0` 返回 0；
2. 同一窗口八套预设的 `bench_cagr` 完全一致；
3. 报告 CAGR 与按实际天数手算一致（误差 ±0.1pp）；
4. 单只持仓单期收益绝对值 >60% 的样本清零，或逐条给出可解释原因（真实涨跌停/停牌/退市）；
5. 按月平均候选数落差 <3 倍；
6. 全量 pytest 绿 + `pre-commit run --files <改动文件>` 绿（不跑全库 ruff format，历史债）。

交付后重新出跨窗口一致性表，再走 12-11 挂着的三题裁决；Q1 修复后大概率出现「深度价值超额大幅缩水」的情况，属预期，不是回归。

---

## 四、需要你拍板的四个决策点

**D1 复权路线**（取决于 WP-A 探测项 1/5，先只授权跑 WP-A）

| 路线 | 做法 | 代价 | 说明 |
|---|---|---|---|
| A | 外部库若已有乘法口径（`hfq` 或复权因子列）→ 只换 SQL 常量 + 重灌 | 最小，含在 WP-C 内 | 探测项 1 的第一产出 |
| B | 用库内分红数据（`fhps` 每 10 股派现/送转）自建乘法复权因子 | +1 天 | 自持可控，不依赖外部库 |
| C | 不复权价 + 现金分红再投资，自建总收益序列 | 与 B 相当 | 口径最透明，改动面略大 |

推荐：A 可用则 A，否则 B。**明确不推荐**「沿用现在的 qfq 但把 0/负价剔掉」——artifact 在正值区间同样存在（平安 2014 那笔 +1530% 全是正值），剔除只是掩盖问题。

**D2 重灌范围**：全市场 16 年（约 5h 并行）／仅回测票池（约 2h）／单窗口试点（约 0.5h）。推荐先试点，WP-A 出结论后再定全量。

**D3 `pb` 切归母净资产**：接受口径断点（影响全部含 pb 的预设与历史对照）还是维持现状只加报告注脚。推荐接受——现行口径在发永续债的银行和少数股东占比高的建筑/地产上是错的，而这两类正是价值筛的高频命中票。

**D4 定性死条款**：报告标注「未评估」（推荐，零信息损失）还是从 `seeds.py` 直接删除（干净但丢失原设计意图）。

## 五、不可逆点与回滚

| 动作 | 可逆性 | 前置条件 |
|---|---|---|
| `market.stock_prices` 重灌 | **不可逆**（delete+insert） | 先 `backend/tools/backup_pg.ps1` 全库备份；先小票池试点；回滚＝恢复备份 |
| `financial_metrics` 新增扣非/归母字段 | 可逆（只增行，不删旧行） | 新指标 key 不与现有冲突 |
| `pb` 语义与预设规则切换 | 代码层可逆，**历史对照断点不可逆** | roadmap 变更记录 + 报告 disclaimers 声明 |
| v6 回测 JSON/汇总 | 不覆盖，永久保留为变更前基线 | 新结果统一 tag `v7` |

## 六、执行顺序

```text
WP-A 探测 ──┬──> WP-C 数据重建（需 D1/D2 拍板）──┐
WP-B 统计 ──┘                                    ├──> WP-E 一致性 ──> WP-F 重跑 v7 ──> 预设裁决
WP-D 财务口径 ────────────────────────────────────┘
```

- 批次 1（并行 2 个）：WP-A、WP-B —— 文件零交集。
- 批次 2（串行）：WP-C（依赖 WP-A 结论）、WP-D（可与 C 并行开发，但**验证必须串行**，pytest 并发会互踩 DB 锁）。
- 批次 3：WP-E（与 WP-B 同文件 `run_backtest_queue.py`，必须在其后）。
- 批次 4：WP-F 重跑与验收。
- 每个 WP 开始执行前按「八」再给一次该包的细化方案；执行中要越界（例如 WP-C 发现必须改 `market/models.py`）立即停下按「一」的三要素提问。

## 七、运维注意（历史踩过的坑，本次全部适用）

- **跑批期间严禁改 `backend/` 下任何文件**：uvicorn `--reload` 会重启并杀掉运行中的 run（12-04 实测两次）。重灌与 v7 重跑期间建议直接停后端，用命令行跑脚本。
- 全量 pytest 与实跑回测/重灌**严禁并发**：conftest 会清 dev 库的 screener 表。
- 外部 MySQL 大 IN 查询是已确认死区（100+ 参数 × 长区间无限挂起）：重灌一律沿用逐票/分片脚本，不要改回批量 IN。
- 后端由你手动编译/执行的约定不适用 Python，但**重灌与回测重跑属长任务且会写库，请在你在场时执行**，我不在后台静默跑。

## 八、涉及文件总表（去重后 15 个改动点 + 3 个新增）

| 文件 | WP | 性质 |
|---|---|---|
| `backend/screener/backtest.py` | B | 统计口径纯函数 |
| `backend/tools/run_backtest_queue.py` | B → E | 年化输入、基准、meta、卫生与行业上限 |
| `backend/tools/summarize_backtest.py` | B | 汇总表格式与新增列 |
| `backend/screener/backtest_data.py` | C | 复权/股本/契约函数 |
| `backend/tools/parallel_daily_pull.py`、`backend/tools/pull_daily_verbose.py` | C | 取数口径与重灌 |
| `backend/screener/valuation.py` | D | `roe_ttm` / `fcf_yield_ttm` / `pb` 分母 |
| `backend/screener/screening.py`、`backend/screener/service.py` | D | 新指标接入求值与加载 |
| `backend/screener/ingest.py` | D | `equity_parent`、扣非入库 |
| `backend/screener/seeds.py` | D | 指标注册 + 预设规则切换（含迁移） |
| `backend/screener/report.py` | E | 未评估条款标注 |
| `docs/plan/optimization-roadmap.md` | 各包 | 进度与口径断点记录 |
| `backend/tests/`：`test_screener_backtest_core.py`、`test_screener_backtest_pit.py`、`test_screener_backtest_data.py`、`test_backtest_capping.py`、`test_screener_valuation.py`、`test_screener_ingest.py`、`test_screener_report_presets.py` | B/C/D/E | 随包更新 |
| 新增：`backend/tools/probe_price_adjust_base.py`、`backend/tools/probe_financial_fields.py`、`docs/plan/2026-12-14-backtest-validity-probe.md` | A | 探测脚本与记录 |

---

## 九、WP-A 执行结论与方案修订（2026-12-14）

WP-A 已执行完毕，完整证据见 [探测记录](../../plan/2026-12-14-backtest-validity-probe.md)。原方案有四处需要修订，其中两处会推翻既有判断。

### 9.1 D1 路线 A 不成立，改为路线 B′（已验证可行）

- 外部库 `stock_history_daily_info_entity` 的 `adjust` **只有 `qfq` 一种取值**，没有乘法口径可换；且 akshare 东财自己的 `qfq` 同样是减法（601288 2011-05-03 raw=2.92 vs qfq=**-0.12**）。
- 改用**新浪日线**：`stock_zh_a_daily(adjust='')` 的 close 与东财 raw 完全一致（2.92 / 2.54 / 3.95），且同接口 `adjust='hfq-factor'` 直接给出逐除权日的**乘法复权因子**，601288（20 点，1.0→2.3194）与 600519（32 点，1.0→7.98）均 `monotonic=true`。
- **路线 B′**：`market.stock_prices.close` = 新浪不复权价，`adjusted_close` = 不复权价 × hfq_factor（因子按除权日前向填充）。不需要自建分红因子，也不需要依赖东财（东财本轮两次整段 `RemoteDisconnected`，不宜作全市场主源）。

### 9.2 Q2 的历史股本换源，并引入新决策点 D7

- 外部库 `stock_value_entity` **只有 2025-09-25 一个交易日**（2011/2020 历史日 0 行）→ 原设计「外部库按日取历史总股本」不可行。
- 改用新浪 `outstanding_share`：茅台 2015 年 11.42 亿股、工行 2696 亿股、农行 2841 亿股、宁德 42.6 亿股，均与公开值吻合，且等于 `volume / turnover`（自洽）。但它是**流通 A 股股本**，不是总股本。
- **D7（新）**：回测市值语义按流通股本计算，即「流通市值」。工行低估约 19%、农行约 9%。选项：① 直接沿用现有门槛数值（银行价值 1e11、核心资产 3e10 等门槛远低于受影响幅度，几乎无影响，只有 5e9~1.5e10 档的边缘票会被挤出）；② 门槛按 1/(1-流通比例) 重标。推荐 ①，并在 `meta.disclaimers` 写明「回测市值为流通市值近似」。

### 9.3 Q5 已量化：基准分红缺口 = 2.20 pp/年（原估 2~3pp）

同区间 2010-01-04 ~ 2026-12-11（16.93 年）：`sh000300` 价格指数 CAGR **0.717%**，`H00300`（中证官方沪深300全收益，`stock_zh_index_hist_csindex`，4116 行，2010-01-01 起）CAGR **2.914%**，缺口 **+2.20pp/年**。基准侧改用 H00300（WP-C 落地，WP-B 的「基准连续性不变量」测试同步适配）。

叠加两项修正后的超额估算（v6main）：深度价值 ≈ +13.3%、高成长 ≈ +3.4%、银行价值 ≈ +2.6%、**保险价值 ≈ +1.1%、金融价值 ≈ +0.6%**。**「一致正超额」的结论在口径修正后对金融与保险两套基本不成立**，12-11 生死表的跨窗口一致性表需要整体重做。

### 9.4 新增 Q13：前瞻跟踪同源失真（需拍板 D6）

P6：`stock_zh_a_hist_tx(adjust='qfq')`（`screener/outcomes.py` 用的口径）在 601288 上 `min=-0.52`、**非正值 1001 行**。→ `run_outcomes` 的 1m/3m/6m 收益与报告「历史命中率」段同样不可信，**上一轮评审里「前瞻跟踪是唯一干净证据链」的判断需要收回**。

- **D6（新）**：`outcomes.py` 是否并入本次修复（改用 WP-C 落地后的 `stock_prices`，顺带去掉一次外部拉取）。推荐并入——它与回测共用同一份修复后数据即可，增量工作量约 0.2 天，且不修会让报告里继续出现负价算出的荒谬收益。

### 9.5 WP 顺序与工作量修订

| 项 | 原方案 | 修订后 |
|---|---|---|
| WP-A | 0.5 天 | **已完成**（2026-12-14，脚本 2 个 + 探测记录） |
| WP-C 取数 | 换外部库 adjust 常量 + 重灌 | 改接新浪日线（raw + hfq_factor）与流通股本，灌库脚本重写取数层；东财仅留作校验 |
| WP-C 基准 | 待实测候选源 | 已确定 `H00300`（csindex），拉取与缓存随 WP-C 落地 |
| WP-D 前置 | 依赖 F1/F2 字段探测 | `probe_financial_fields.py` 待跑（不依赖 PG，WP-D 开工前完成） |
| 新增 | — | D6（并入 outcomes，+0.2 天）、D7（流通市值语义，无额外工时） |

### 9.6 当前执行状态

- 已完成：WP-A（探测脚本 2 个 + 探测记录 + 本修订节）。
- 阻塞：WP-B 的单测曾被判为「等 docker 里的 PG」——该判断 2026-12-14 已复核推翻：直连 127.0.0.1:5432 正常，docker ps 失败只是沙箱无法访问 Docker 命名管道，不代表 PG 未运行，**pytest 现在就能跑**；WP-C 需 D1′/D2 的取数窗口确认，且属不可逆重灌，按方案须先跑 `backup_pg.ps1`。
- 未动任何既有代码，未写任何库。

### 9.7 F1/F2 补记（同日）：PB 口径零成本解 + 新增 D8

- `yjbb` **无扣非字段**、`zcfz` **无归母权益**（只有「股东权益合计」）→ 原 WP-D 的两项取数假设都不成立。
- **PB 免股本解**：`yjbb` 自带「每股净资产」（归母口径，非空 100%），故 `pb = 不复权价 / 每股净资产` 即归母口径 PB，股本被约掉，不需要历史股本、不需要逐票拉取。WP-D 的 Q11-PB 半边由「改 `parse_zcfz_row` + 新指标入库」降为「`valuation.py` 加一个派生指标」。
- **D8（新）**：扣非净利润取数路线。① 只对初筛候选（≤200 只）逐票拉，实时链路受益、回测侧挂观察并声明口径差；② 全市场历史回补（数小时 + 东财限流风险）；③ 暂不做。推荐 ①。
- F4 回归：商誉接口（2,604 行，自带「商誉占净资产比例」）与质押接口（2,257 行）均正常，红旗链路无回归。

### 9.8 本地价表与票池实测（同日）：新增 Q14 / Q15 / Q16

`probe_local_price_quality.py` 与 `probe_pool_contamination.py`（均只读）实测结果。

**本地 `market.stock_prices` 现状**：12,136,792 行 / 5,371 只 / 2010-01-04 ~ 2026-06-05；`adjusted_close` **0 行有值**（列存在但从未写入，减法复权直接灌进了 `close`）；`close<=0` **64,526 行**（2010 年涉及 77 只，直到 2021 年仍有 6 只）；|相邻日收益|>60% **11,432 行**（最大 +38333%、-14200%）。

**Q14 票池混入非 A 股板别（Q7 的具体后果之一）**

| 板别 | 股票数 | 行数 | close<=0 | 数据区间 |
|---|---|---|---|---|
| main（60/00） | 3174 | 8,759,316 | 60,855 | 2010-01-04 ~ 2026-06-05 |
| chinext（30） | 1363 | 2,687,744 | 2,444 | 2010-01-04 ~ 2026-03-27 |
| star（68） | 581 | 609,757 | 0 | 2019-07-22 ~ 2026-03-27 |
| **neeq 新三板（83/87）** | **221** | **60,323** | **760** | 2014-08-20 ~ 2023-06-29 |
| **bse 北交所（43/92）** | **32** | **19,652** | **467** | 2011-12-12 ~ 2026-05-15 |

非 A 股板别合计 **253 只**（占票数 4.7%）/ 79,975 行 / 1,227 行负价。代码路径确认：`backtest_data.fetch_all_tickers()` = `SELECT DISTINCT symbol FROM akshare.stock_name_entity`，无板别过滤；实盘用来排除「非 A 股 / ST / 停牌 / 低流动性 / 小市值」的 `pool.filter_pool()` 只在 `service.py:584` 被调用，**回测链路 0 次调用**（`select_portfolio()` 只做 scope + 量化规则 + 排名截断）。调仓日快照实测：2015-04-30 的 2026 行里 14 只非 A 股（13 只价>0，即候选可选）、2020-04-30 的 3479 行里 87 只**全部可选**、2024-04-30 的 5032 行里 1 只。样本：430139 在 2013 年成交流水 200~1200 股、减法复权后 close = **-0.13**。

后果（**推断，未逐期复算**）：负价使 PB/PE 变负，「pb < 1」一类的低估值条件会被负价直接满足，这类流动性近零的票在深度价值预设下反而更容易通过筛选。修复归 WP-C（`fetch_all_tickers` 复用 `pool.board_of` 只留 main/chinext/star）+ WP-E（卫生过滤接线）。

**Q15 快照行字段不足以直接复用具生过滤（WP-E 的硬约束）**

`run_backtest_queue.py:278-289` 构造的快照行是 `"name": t`（名字就是代码本身）、`"turnover": None`。于是 `filter_pool` 里 `_is_st_or_delisting` 永不触发（没有真名），`_hygiene_reason` 又会因 `turnover is None` 把**全部**票判为 `suspended`。→ **WP-E 不能直接调 `filter_pool`**，必须先为回测补出代理字段：成交额用 `close × volume` 近似、name 需要历史名称源（否则 ST 过滤只能挂 disclaimers 声明未评估）。此项决定 WP-E 的落地形态，比原估的「接一下 `cap_by_industry`」要实。

**Q16 市值口径前视（与 D7 同源，一并解决）**

快照 `market_cap = 当日 close × 当前总股本快照`，而股本来自外部库**最新交易日**的单点快照（9.2 已实测该表只有 2025-09-25 一个交易日）。即 2010 年的「小市值门槛」实际是用 2025 年的股本在衡量——多年股本扩张过的成长股在早期年份被系统性放大市值，`market_cap` 类条件跨年不可比。换新浪按日 `outstanding_share`（D7 路线）同时消除这个前视，不需要额外工作量。
---

## 十、决策落定（2026-12-14 用户拍板）

| 决策 | 结论 | 落地位置 |
|---|---|---|
| D1 | 原推荐路线 A（外部库换 adjust 常量）**经 WP-A 探测否掉**：`stock_history_daily_info_entity` 只有 `qfq` 一种取值且本身是减法 | 由 D1′ 取代 |
| **D1′** | **新浪日线**：`close` = 不复权真实收盘，`adjusted_close` = 不复权价 × `hfq-factor`（因子按除权日前向填充）。东财只作校验源，不作主源 | WP-C |
| D2 | 先小票池试点，验证通过再全量 | WP-C |
| D3 | 接受 `pb` 归母口径断点（用 `每股净资产` 免股本解，见 9.7） | WP-D |
| D4 | 定性条款报告标注「未评估」，`seeds.py` 数据不删 | WP-E |
| **D6** | `screener/outcomes.py` 并入本次修复，改读 WP-C 落地后的 `stock_prices`（+0.2 天） | WP-C |
| **D7** | 回测市值改用新浪按日 `outstanding_share`（流通市值语义），**门槛数值沿用不改**，`meta.disclaimers` 声明口径；同时消除 Q16 的「用当前股本回算历史市值」前视 | WP-C |
| **D8** | 扣非走路线 ①：只对初筛候选（≤200 只）逐票拉，实时链路受益；回测侧挂观察声明，不并入生死表 | WP-D |

未列入本表的 WP-B 内部小决策（基准缺口期处理、无风险利率折算方式）见 WP-B 细化方案，另行确认。
---

## 十一、WP-B 执行结论（2026-12-14）

代码改动 4 个文件（+1 个新增离线工具），未提交。

| 文件 | 落地内容 |
|---|---|
| `screener/backtest.py` | 新增 `annualize(nav, days)`、`_period_days`、`_total_days`、`build_period_result`；`compute_nav_and_stats` / `_segment_stats` 改按实际天数年化，无风险利率逐期按持有天数折算，`_segment_stats` 区间终点改卖出日；`pick_financial_period` 平票显式判 Q4（可注入 `disclosure_map` 以便单测） |
| `tools/run_backtest_queue.py` | 期结果统一走 `build_period_result`（`sell_date`/`period_days` 不再可能缺失）；空仓期基准照实计入；新增 `_bench_return_or_fail`（指数覆盖不足改为报错）；`meta` 由实跑结果生成、成本公式修正、disclaimers 补扣非口径声明 |
| `tools/summarize_backtest.py` | 加「期/年」列、Sharpe 两位小数、胜率去加号、标题按 tag 动态生成、表下附年化口径与往返成本注脚 |
| `tests/test_screener_backtest_core.py` | 18 → 35 条（新增 17），既有断言无需改值 |
| `tools/recompute_v6_annualized.py` | 新增：只读 v6 JSON 的离线年化重算对照工具 |

**关键实现选择**：把「期结果」收口到 `build_period_result` 并把 `bench_return` 设为**必填关键字参数**——Q4 的原始缺陷（空仓期 bench 写 0）发生在 runner 的数据组装处，靠纯函数层的测试拦不住；改成签名级必填后，漏传基准直接 `TypeError`，比任何断言都硬。`_bench_return_or_fail` 放在 runner 而非 `backtest_data.py`，是为了不越 WP-B 的文件边界（D8 决策）。

**离线重算结果（只反映年化修正，基准冻结误差仍留在旧 JSON 里）**：

| 预设（v6main，49 期 / 16.9 年） | 旧 CAGR | 新 CAGR | 冻结期 | 旧超额 | 新超额 |
|---|---|---|---|---|---|
| 深度价值 | +25.20% | +18.03% | 3 | +20.94% | +14.91% |
| 高成长 | +11.09% | +8.07% | 2 | +7.49% | +5.43% |
| 银行价值 | +12.20% | +8.86% | 13 | +6.35% | +4.58% |
| 金融价值 | +7.20% | +5.27% | 1 | +3.71% | +2.70% |
| 保险价值 | +3.23% | +2.37% | 17 | +4.30% | +3.16% |
| 周期反转 | +2.55% | +1.87% | 1 | -1.44% | -1.06% |
| 核心资产 | +0.76% | +0.56% | 4 | -2.03% | -1.49% |
| 质量价值 GARP | -0.74% | -0.55% | 3 | -4.08% | -3.00% |

冻结期数（保险 17/49、银行 13/49）与旧表「基准 CAGR」的离散完全同向：保险冻结最多 → 基准最低（-1.07%），银行次之却基准最高（+5.85%），因为被冻结的恰好是它错过的那几段。**这套对照把 Q3 与 Q4 两项误差拆开量化了**，剩下的基准分红修正（+2.20pp/年）要等 WP-C 换 `H00300` 后在 WP-F 一并落地。

**验证**：新增 17 条单测（基准不变量、成本 -0.3096%、平票与映射顺序无关、缺 `sell_date` 报错、波动按天年化）先红后绿；全量 pytest **387 passed / 2 skipped**；改动文件 ruff check + format 绿；runner 新函数做导入级冒烟（正常取值 / 覆盖不足报错 / 单点报错三条路径均验证）。`pre-commit` 未安装（`.git/hooks/pre-commit` 不存在），已手跑其等价检查。

**与原计划的偏差（越界项主动汇报）**：① 多出一个新文件 `tools/recompute_v6_annualized.py`（计划里只写了「离线重算对照」这一动作，未列文件）；② `summarize_backtest.py` 原带 UTF-8 BOM，会被 ruff-format 钩子剥掉，已直接去掉以保持与仓库其余脚本一致；③ 原计划「更新 2 条既有断言」实测无需——既有断言都是公式无关式，改了 helper 就自然通过；④ `.pre-commit-config.yaml` 的 mypy 钩子仍指向已退役的 `research/schemas.py`，属既有配置问题，本次未动。