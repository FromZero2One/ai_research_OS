# 第四批（S4：回测可信度收尾与剩余优化）实施计划

> **For agentic workers:** 按任务逐项执行，每项完成即勾选并运行对应验证；提交时机按项目规范：每个 Task 完成后先给用户过目再本地 `git commit`（不推送）。

**用户指令（2026-12-23）：**「更新优化的进度文档 然后按建议执行」。

**Goal:** 收尾回测可信度（WP-F 用修复后口径重跑 8 预设 × 3 窗口并验收、重裁预设证据/启用状态/定时默认预设），随后按审计文档顺序处理回测方法学剩余项（C 类）、前端缺陷（§6.3）、运维与 P2 清理（§6.4/§6.5）。

**Architecture:** 原则不改：`market` 数字单一来源、`screener` 确定性规则零 LLM、依赖只向上（market → screener）。Task 1 只补可审计字段与种子/默认配置；Task 2 收敛价格口径并补声明与测试；Task 3 只改前端；Task 4 修运维/配置/日志与测试缺口，不做无关重构、不改筛选规则阈值。

**Tech Stack:** FastAPI + SQLAlchemy/Alembic + APScheduler + pytest（后端）；Vue 3 + Vite + vue-tsc + ECharts（前端）。

**Spec:** `docs/audit/2026-12-22-value-investing-architecture-review.md` §四 S4、§六 6.1–6.5 剩余项；`docs/archive/superpowers/specs/2026-12-14-backtest-validity-fix-design.md` WP-F 验收门槛；`docs/ARCHITECTURE.md` §9。

**前置状态：** S1 `41a4942`、S2 `ae4424a`、S3 `1fa42b6` 已提交并推送到 `origin/main`（工作区干净，除本次进度文档更新）。迁移单 head `b8e2f4c6d1a3`。全量测试基线 491 passed, 2 skipped。`v7new`（2026-12-15，tag `v7new`）是 `e6094c8` 后、`386c5fb`（市值拆分）/`c7266c2`（换手与复权修复）/`8b0d1b8`（卫生过滤+上市日期）/`0482d24`（行业历史）之前的中间产物，**不能作为 WP-F 结果**；v6 系列与 v7new 永久保留为历史基线，不覆盖。

## Global Constraints

- 回复与文档使用简体中文；汇报说明「改了什么、为什么、如何验证」。
- 不自动提交、不推送；提交前按项目规范给用户过目（当前分支 + 领先远端提交数 + 文件清单 + 「主题 + 冒号」subject + 编号正文草稿）；未推送补充用 `--amend`。
- 不新增依赖；如需变更依赖先说明用途并经用户确认。
- ruff 只检查/格式化改动文件；全仓历史债不顺手修。
- 测试命令均在 `backend/` 下执行：`.venv\Scripts\python -m pytest ...`；前端在 `frontend/` 下 `npm run build`。
- 禁止并发运行多个 pytest（共享 `airesearch_test` 会互相 TRUNCATE/种子冲突）；全量测试分块顺序运行；测试与回测/日更实跑不并发（conftest 会清 dev 库 screener 表）。
- 回测长任务期间严禁改 `backend/` 下任何文件（uvicorn `--reload` 会重启杀任务）；先确认没有后端/定时任务在写库再跑。
- Windows PowerShell 运行 python 统一设置 `$env:PYTHONIOENCODING="utf-8"` 并输出到 UTF-8 文件后读取；`summarize_backtest.py` 含 emoji，避免 GBK 控制台 `UnicodeEncodeError`。
- 数据库结构变更先经用户确认后执行；Alembic 保持线性单链；破坏性操作（删文件/表、force push）须先确认。
- TDD：每个 Task 先补/改测试（确认 RED）再实现（GREEN）；文档类改动通读 + grep 验证。
- 长任务兜底：实际与计划不符、连续两步验证失败、范围明显超出计划时停下向用户报告并更新本计划，不静默偏离。
- 外部提醒保留：历史提交含旧外部 MySQL 密码，需用户轮换（不在代码中处理）。

## 待确认项（2026-12-23 用户已确认：全部按推荐执行）

1. **WP-F 命名与窗口**：新报告使用 tag `v8main` / `v8w2015` / `v8w2018`，主窗口 `--start 2010-09-01`、子窗口 `--start 2015-01-01` / `2018-01-01`，均显式 `--end 2026-12-15`（当前价表最后一个交易日，避免报告写「end=今天」但数据只到 12-15）；汇总 `summary-v8main-v8w2015-v8w2018.md`，与 v6/v7 并列留存。是否确认？（推荐：确认）
2. **WP-F 证据重裁规则**（先按规则判定，结果出来后再向你汇报确认具体文案/启用状态）：
   - `verified`：主窗口与 2015/2018 两个子窗口 `excess_cagr` **全部为正**；
   - `failed`：主窗口与两个子窗口 `excess_cagr` **全部为负**；
   - `neutral`：其余（方向不一致或接近基准）。
   - `is_active`：`failed` → `False`；`verified` / `neutral` → `True`（沿用现有「回测证伪才禁用」纪律）。
   - `SCREENER_SCHEDULE_PRESETS`：保留 `value`；第二套取「三窗口超额均为正且主窗口超额最高」的非 value 启用预设；若没有则只保留 `value`。
   - 是否确认该裁决规则？（推荐：确认；如你希望 verified 要额外加主窗口超额 ≥ +3pp 等阈值请指定）
3. **Task 2 价格口径**：把 `market/service/price_service.py` 的 A 股补采从腾讯 `stock_zh_a_hist_tx`（不复权、把 `amount` 当 `volume`、无 `adjusted_close`/`outstanding_share`）改为与回测主口径一致的新浪日线（不复权 `close` + 乘法后复权 `adjusted_close` + 流通股本 `outstanding_share`），并新增 `market.stock_prices.source` / `adj_type` 两列显式标记（Alembic 迁移，默认 `sina` / `raw+hfq`）。是否确认？（推荐：确认；否则仅统一取数口径不加列）
4. **Task 2 基准扩展**：保留 H00300 全收益为默认；探明中证 500 全收益在 csindex 的可用符号后加 `BACKTEST_BENCHMARK` 配置（默认 H00300），不可得则只补声明不硬加。成本率已由 `BACKTEST_*_RATE` 参数化，本次只补 CLI 覆盖与报告 meta 记录基准符号。是否认可？（推荐：认可）
5. **Task 3 前端打包**：echarts 改为按需引入（`echarts/core` + 所需图表/组件，零新依赖）；Element Plus 全量引入本次不动（按需引入需新增 `unplugin-vue-components` 等依赖，安排待用户确认后再做）。是否认可？（推荐：认可）
6. **Task 4 安全边界**：`backend/main.py` 默认 host 由 `0.0.0.0` 改 `127.0.0.1`；`docker/docker-compose.yml` 端口发布改为 `127.0.0.1:5432:5432` / `127.0.0.1:6380:6379`；`docker-compose.yml` 镜像暂不换（避免重新拉取与数据兼容风险，只在注释说明）。是否确认？（推荐：确认）

---

### Task 1: WP-F 回测重跑、验收与证据重裁

**Files:**
- Modify: `backend/screener/backtest.py`（`select_portfolio` 增加可选 `stats: dict | None = None`，写入 `stats["candidate_count"] = len(passed)`，返回签名不变；`build_period_result` 增加可选 `candidate_count: int | None = None` 并写入期结果，供验收门槛 5 复核）
- Modify: `backend/tools/run_backtest_queue.py`（每期传入 `candidate_count`；`meta`/`disclaimers` 补基准名称 H00300 与已知数据限制声明）
- Create: `backend/tools/verify_backtest_acceptance.py`（读取指定 tag 报告 + 只读 DB，输出验收门槛 1–5 校验结果：close<=0=0、同窗口 bench_cagr 一致、CAGR 与实际天数手算误差 ±0.1pp、单持仓单期 |return|>60% 样本清单、按月平均候选数最大/最小倍差）
- Modify: `backend/screener/seeds.py`（按 v8 结果更新 8 套预设 `evidence {grade, note}` 与 `is_active`）
- Create/Modify: `backend/alembic/versions/<rev>_refresh_builtin_presets_s4.py`（仅当 `is_active` 等入库字段变化时新增，`down_revision="b8e2f4c6d1a3"`，调用 `insert_builtin_seeds` 幂等刷新；保持单 head）
- Modify: `backend/core/config.py`（`SCREENER_SCHEDULE_PRESETS` 默认值按裁决结果更新；不改无关配置）
- Test: `backend/tests/test_screener_backtest_core.py`（`candidate_count` 写入期结果与空仓期=0）、`backend/tests/test_screener_report_presets.py` / `backend/tests/test_screener_seeds*.py`（证据分层与启用状态、报告标注与 seeds 一致）、`backend/tests/test_screener_schedule.py`（默认预设配置解析，若有）
- Reports（gitignore 目录，不提交）：`backend/screener/reports/backtest-*-v8main-20261223.json`、`...-v8w2015-...`、`...-v8w2018-...`、`summary-v8main-v8w2015-v8w2018.md`
- Docs: `backend/README.md`（预设证据表与回测章节）、`USAGE.md`、`docs/ARCHITECTURE.md`（证据分层说明）、`docs/audit/2026-12-22-value-investing-architecture-review.md`、`memory/ai-research-os-session.md`、本计划

**Interfaces:**
- Consumes: 既有 `SharedData`/`run_preset_backtest`、`PRESET_EVIDENCE`、`report.py`、`insert_builtin_seeds`、`SCREENER_SCHEDULE_PRESETS`
- Produces: v8 系列报告与汇总、可复跑的验收脚本、重裁后的 `PRESET_EVIDENCE`/`is_active`/默认定时预设

- [x] **Step 1（预检，只读）：** 确认无 uvicorn/定时任务写库、Docker PG/Redis healthy；只读 SQL 复核数据基线：`stock_prices` 行数/票数/日期范围/`close<=0`/`adjusted_close IS NULL`/`outstanding_share` 填充率、`financial_metrics` 期次覆盖、`stock_industry_history`/`stock_listing` 行数、内置预设 `is_active`。记录到计划文件。
  - 记录（2026-12-23）：8000/5173 无监听、无 uvicorn/pytest 进程；`airesearch-postgres`/`airesearch-redis` healthy。
  - `market.stock_prices`：13,817,300 行 / 5,279 只 / 2010-01-04~2026-12-15；`close<=0`=0；`adjusted_close IS NULL`=0；`outstanding_share IS NULL`=2（000016 2015-09-14、603388 2017-03-28，可忽略）。
  - `market.financial_metrics`：9,007,371 行 / 2005–2026 / 87 个「年度+期次」；**发现 2 个期次不完整**：`2025 Q3` 仅 6 个资产负债表指标（缺利润表/F10）、`2026 Q2` 仅 5 个业绩报表指标（缺资产负债表/现金流/F10），其余 47 个回测所需期次完整（35–37 指标）。默认跑法 `ensure_financial_periods` 会尝试补拉这两期（SAVEPOINT 隔离，失败降级为警告）。
  - `market.stock_industry_history`：12,944 条 / 5,946 只；`market.stock_listing`：5,594 只（含退市 371 只）。
  - 内置预设 `is_active`：仅 核心资产 / 高成长 / 质量价值 GARP = False，其余 True（与 seeds 一致）。
- [x] **Step 2（TDD 补可审计字段）：** 先写 RED 测试（`candidate_count` 落期结果、`select_portfolio` 统计候选数、空仓期 0），再实现 `backtest.py` / `run_backtest_queue.py` / 验收脚本；跑定向 pytest + 改动文件 ruff。
  - 记录：RED 5 failed → GREEN 73 passed（`test_screener_backtest_core.py`、`test_backtest_queue_settle_prices.py`、`test_verify_backtest_acceptance.py`）；改动 6 文件 ruff check + format 通过。`backtest.py`：`select_portfolio(..., stats=None)` 写 `candidate_count`（规则命中数、截断前）、`build_period_result(candidate_count=None)` 落期结果、`yearly` 透传；`run_backtest_queue.py` 每期传入并补 `meta.benchmark` 与 H00300/历史 ST/2013 前旧行业代码声明；新增 `tools/verify_backtest_acceptance.py`（门槛 1–5 只读校验）。
- [ ] **Step 3（串行重跑 3 窗口）— 进行中，2026-12-23 15:15 用户指示暂停并记录进度：**
  - 首次运行（14:07–14:36）在预取阶段失败：补拉 2025Q3/2026Q2 的批量写入超 asyncpg 32767 参数上限（整期约 8.4 万行拼成一条 INSERT），SAVEPOINT 降级为警告后两期仍不完整；且卡在 `_load_financials_by_period`（49 期约 900 万行 ORM 转对象，30 分钟 / 11GB 内存，DB 连接 idle in transaction 23 分钟）。日志因失败堆栈写入完整 SQL 膨胀到 123MB；PowerShell 重定向把 stdout UTF-8 按 GBK 解码后写 UTF-16 导致中文乱码。已停进程 PID 11164/24400，无 v8 报告落盘。
  - 已修复：`screener/ingest.py::upsert_metrics_batch` 按 `_UPSERT_CHUNK_ROWS=2000` 分批写入；`backtest_data.ensure_financial_periods` 警告信息截断 `str(e)[:300]`。TDD：新增 4000 行单批回归测试先 RED（32767 报错）→ GREEN（`test_screener_ingest_batch.py` + `test_backtest_queue_settle_prices.py` 31 passed）；`ingest.py` / `backtest_data.py` / `test_screener_ingest_batch.py` ruff check + format 通过。
  - 补拉尝试（15:07–15:15，临时脚本，cmd UTF-8 日志）：2025Q3 的 yjbb（47,600 行）/ 资产负债表（31,003 行）/ 现金流量表（5,255 行）写库成功，但 `managed_session` 退出时才 commit，15:15 停止进程后事务回滚；15:15 复核 DB 仍为 2025Q3 6 指标 / 2026Q2 5 指标。
  - 恢复步骤：① 跑 `ensure_financial_periods(db, [(2025, "Q3"), (2026, "Q2")])` 并等 `managed_session` 正常退出提交（4 类全成功，约 10–15 分钟）→ ② 复核两期指标数达 35–37 → ③ 用 `--skip-financial` 依次重跑：
    - `.venv\Scripts\python tools\run_backtest_queue.py --start 2010-09-01 --end 2026-12-15 --tag v8main`
    - `.venv\Scripts\python tools\run_backtest_queue.py --start 2015-01-01 --end 2026-12-15 --tag v8w2015`
    - `.venv\Scripts\python tools\run_backtest_queue.py --start 2018-01-01 --end 2026-12-15 --tag v8w2018`
    日志用 `cmd /c "set PYTHONIOENCODING=utf-8&& .venv\Scripts\python tools\run_backtest_queue.py ... > log 2>&1"`（保持 UTF-8 且避免乱码）；每窗口确认 8 份 JSON 落盘、无预设失败；akshare 基准/国债拉取失败则停下汇报重试，不伪造数据。
  - 2026-12-24 恢复执行：Docker 恢复（PG/Redis healthy）→ 财务补拉完成（2025Q3：143,820 行 / 35 指标；2026Q2：194,108 行 / 35 指标）→ 重跑 v8main 时在 `_load_financials_by_period` 30 分钟超时被 SIGTERM（49 期 444 万行 ORM 实体水合，内存 11GB）。
  - 2026-12-24 性能优化（用户确认方案 A）：`_load_financials_by_period` 新增 `metric_names` 过滤 + 改为 6 列元组查询（分批 8 期）+ 仅对通过 PIT 过滤的行构造 dataclass；`run_backtest_queue.py` 新增 `collect_needed_metrics(presets)`（8 预设 quant_rules 经 `required_data_metrics` 换底层指标 + qualitative fact_check 指标 + 回测内部 net_income/eps/金融类型识别指标，剔除快照/派生名，共 23 个）。TDD：`TestLoadFinancialsByPeriodMetricFiltering` 先 RED（TypeError）→ GREEN；`TestCollectNeededMetrics` 新增；`test_screener_backtest_data.py` + `test_backtest_queue_settle_prices.py` 74 passed，改动 4 文件 ruff check + format 通过。真实库验证（49 期）：新实现 136.6s / 4,447,452 行，与 SQL count 完全一致（旧实现 >30 分钟 / 11GB）。
  - 2026-12-24 10:5x 启动主窗口 `v8main` 后台重跑（`--skip-financial`，PID 29028，日志 `%TEMP%\s4_run_v8main.log`）。
  - 已知性能问题（后续单独优化，不混入本次修复）：`_load_financials_by_period` 拉 49 期约 900 万行 ORM 对象需约 30 分钟 / 11GB 内存（可改列查询 / 只取回测规则用到的指标）；临时文件 `%TEMP%\s4_run_v8main.log`（123MB）、`%TEMP%\opencode\s4_backfill.py` 可删。
  - 当前未提交改动：`screener/backtest_data.py`（列查询 + metric_names）、`tools/run_backtest_queue.py`（collect_needed_metrics + 透传 metric_names）、`tests/test_screener_backtest_data.py`、`tests/test_backtest_queue_settle_prices.py`；文档：本计划。
- [ ] **Step 4（汇总与验收门槛 1–5）— 门槛 1–4 通过，门槛 5 失败（2026-12-24）：**
  - 三窗口重跑完成：v8main（49 期，8/8 成功）、v8w2015（36 期，8/8 成功）、v8w2018（27 期，8/8 成功），共 24 份 JSON + `summary-v8main-v8w2015-v8w2018.md` 落盘；v8main 日志 `%TEMP%\s4_run_v8main.log` 等（UTF-8）。
  - 门槛 1（close<=0=0）：PASS；门槛 2（同窗口 bench_cagr 极差 0）：三个窗口 PASS；门槛 3（CAGR 手算 ±0.1pp）：24 份报告最大误差 0.0000pp PASS；门槛 4：298 个 |单期收益|>60% 样本（跨窗口重复计数）程序化核对为 245 真实涨跌 + 53 除权除息/送转复权修正（无负/零价、无缺失，最大 +369.09% 300308 2025-05~09），可解释；门槛 5：**FAIL**。
  - 门槛 5 失败分布：v8main 中 核心资产 6.86 / 质量价值 GARP 5.52 / 银行价值 4.93 / 保险价值 3.38（v8w2015 金融价值 3.40、v8w2018 金融价值 4.66、银行价值 8.50、核心资产 6.35、GARP 5.68）；深度价值 / 周期反转 / 高成长（多数窗口）PASS。
  - 根因：**设计文档 2026-12-14 的 Q6 未修复（WP-D 未实施）**——`roe` / `roic` 是报告期累计值，却直接比年度阈值（核心资产 roe>15、GARP roe>15+roic>10、银行/保险/金融 roe>8、高成长 roe>12）。DB 实测 2024 年 `roe` P90：Q2=9.70 / Q3=11.93 / Q4=20.27；`roic` P90：Q2=6.75 / Q3=10.12 / Q4=13.09。故 9 月（H1，累计约 50%）与 11 月（Q3，约 75%）系统性误杀候选，5 月（年报）正常；无 roe/roic 规则的深度价值、周期反转、高成长候选平稳。
  - 当前停点：按设计文档「验收门槛任一不过 → 不进预设裁决，回到对应 WP」，Step 5 证据重裁暂停，待用户拍板是否在本次 S4 内补 WP-D（TTM/归母口径）后重跑，或采用其他处理。
  - 2026-12-24 用户拍板：采用「补 WP-D 后重跑」（不做最小年化归一、不接受失败继续重裁）。WP-D 细化步骤见下方 Step 4b。
- [ ] **Step 4b（补 WP-D：Q6 TTM 归一 + Q11 归母 PB，TDD）：**
  - 设计依据：`docs/archive/superpowers/specs/2026-12-14-backtest-validity-fix-design.md` WP-D / 9.7 / D3 / D8。
  - 改动文件：`backend/screener/registry.py`、`valuation.py`、`ingest.py`、`seeds.py`、`service.py`、`backtest_data.py`、`backend/tools/run_backtest_queue.py`；测试：`tests/test_screener_valuation.py`、`test_screener_registry.py`、`test_screener_ingest.py`、`test_screener_backtest_data.py`、`test_backtest_queue_settle_prices.py`、`test_screener_presets_models.py`、`test_screener_screening.py`（如 pb 用例受影响）。
  - Q6：新增派生 `roe_ttm`（TTM 归母净利 / 平均归母净资产，归母净资产 = 每股净资产 × (归母净利/eps)）、`fcf_yield_ttm`（TTM FCFF / 总市值）、`roic_ttm`（F10 ROIC 为报告期累计比率，按 ttm_value 拼合；门槛 5 实测 Q2/Q3 roic 同样系统性偏低，属 Q6 同源缺陷，补此指标并在汇报中列为对设计文档的扩展）；`roic` 原 F10 累计值与旧 `roe` 保留不动；预设 `roe`→`roe_ttm`、`roic`→`roic_ttm`、`fcf_yield`→`fcf_yield_ttm`。
  - Q11：`pb = 不复权价 / 每股净资产（bvps）`（归母口径，免股本解，D3 已接受断点）；`ingest.YJBB_ROW_MAP` 增 `bvps: 每股净资产`；注册 `net_income_adj` / 派生 `pe_adj` 纯函数与单测（D8 路线①需逐票拉取，当前全市场量化规则在初筛前求值、无全市场扣非字段 → 扣非整项挂观察，不挂进预设规则，在 roadmap/disclaimers 声明口径差，完成 WP-D 后向用户汇报并确认是否单开）。
  - 数据回补：为回测/实时链路补齐历史期 `bvps`（yjbb 历史期只补 bvps，不重灌其他 yjbb 指标）；实时 `_ensure_history_data` 增 F10 历史期补拉（fcff/roic/eps）；回测 `expand_financial_periods` 为每期追加 上年Q4 / 上年同期 切片，`run_preset_backtest` 仅对 `select_portfolio` 传入「当期+历史切片」合并财务，快照/总股本反推仍用当期。
  - 种子入库：新增迁移刷新内置预设规则与新指标定义（`insert_builtin_seeds`，`down_revision="b8e2f4c6d1a3"`，`alembic upgrade head` 单 head）。
  - 验证：`pytest` 定向（valuation/registry/ingest/backtest_data/settle_prices/presets_models/screening/market_data）先 RED 后 GREEN；改动文件 ruff check + format；随后 Step 4 三窗口重跑与门槛 1–5 复核（回测期间不改 `backend/`、不跑 pytest）。
- [ ] **Step 5（证据重裁）：** 按待确认项 2 的规则从 v8 三窗口结果生成 `evidence {grade, note}` 文案（写主窗口超额与子窗口方向）并更新 `is_active`；如需入库字段变化则新增迁移并 `alembic upgrade head`；按规则更新 `SCREENER_SCHEDULE_PRESETS`；先向你汇报裁决结果（各预设 grade / 启用 / 默认预设）再继续落测试与文档。
- [ ] **Step 6（测试与文档）：** 更新/新增 seeds、report、schedule 测试并跑定向 pytest；同步 `backend/README.md`（预设证据表、回测结论）、`USAGE.md`、`docs/ARCHITECTURE.md`、audit 文档、`memory/ai-research-os-session.md`、本计划勾选。
- [ ] **Step 7（门槛 6 验证）：** 改动文件 ruff check + format --check；分块顺序跑全量 pytest（记录通过数/skip 数，禁止并发）；确认 `alembic heads` 单 head；把验证结果记入计划。

---

### Task 2: 回测方法学剩余项（C 类）

**Files:**
- Create/Modify（待确认项 3）：`backend/market/sina_daily.py`（或现有 `market` 层取数模块，把新浪日线 raw + hfq 因子 + 流通股本解析抽成 market 层共享函数；`screener/backtest_data.py` 改为复用，保持 `market → screener` 依赖方向正确）
- Modify: `backend/market/service/price_service.py`（A 股补采改为新浪日线主口径：写 `close`/`adjusted_close`/`outstanding_share`/真实 `volume`；HK 分支保持；`PriceEntry` 含 `outstanding_share`）
- Modify: `backend/market/domain.py` / `backend/market/repositories.py`（`PriceEntry` 与 ORM 映射补齐 `outstanding_share`、`source`、`adj_type`；如确认加列）
- Create: `backend/alembic/versions/<rev>_stock_price_source_adj_type.py`（仅待确认项 3 通过时：加 `source` / `adj_type` 列并设默认值，`down_revision` 接 Task 1 后的 head；同步 `screener/price_staging.py` 的 `COPY_COLUMNS`/建表验收如受影响）
- Modify: `backend/screener/backtest_data.py`（基准 `fetch_index_daily(symbol=...)` 支持可配置基准（待确认项 4）；`meta`/`disclaimers` 补基准符号、历史 ST 未评估、2013 前旧行业代码回退当前行业、退市票覆盖范围等声明）
- Modify: `backend/tools/run_backtest_queue.py`（`--benchmark` / 成本与无风险利率 CLI 覆盖写入 `meta`；缺省仍读 `settings`）
- Modify: `backend/core/config.py`（`BACKTEST_BENCHMARK` 默认 `H00300`，如需要）
- Test: `backend/tests/test_market.py` / 新增 `test_price_service.py`（新浪解析映射、`outstanding_share`、源/口径字段、缺失回退语义）、`backend/tests/test_screener_backtest_data.py`（基准符号/缺数据报错、声明文案）、`backend/tests/test_screener_backtest_core.py`（回测/实时期 `pick_financial_period`、卫生过滤与实盘 `filter_pool` 代表样本一致性）
- Docs: `backend/README.md`、`USAGE.md`、`docs/ARCHITECTURE.md` §9（数据不可得项明确降级并声明）、audit 文档 §6.1/§六、本计划

**Interfaces:**
- Consumes: `market/akshare_executor.py`、`backtest_data.fetch_daily_from_sina`/`fetch_index_daily`、`pool.hygiene_reason`、`screener.backtest.pick_financial_period`
- Produces: 价格写入统一为新浪 raw+hfq+流通股本口径（+ 显式 `source`/`adj_type`）；可配置基准与成本 meta；回测与实盘一致性测试；数据不可得项声明

- [ ] **Step 1：** 只读盘点 `price_service` 调用链与现有测试，确认新浪单票取数与 `backtest_data` 可复用边界；探明中证 500 全收益符号可得性；把结论写计划。
- [ ] **Step 2（RED）：** 写测试固定新口径：新浪 A 股解析输出 `close`（不复权）、`adjusted_close`（乘法后复权）、`outstanding_share`、`volume`；`PriceService` 缓存 miss 后台补采写入口径正确；基准符号 meta 与缺数据报错；回测与实时报告期/卫生规则一致性。
- [ ] **Step 3（GREEN）：** 实现 market 层共享取数与 `price_service` 切换；如需加列写迁移并同步 `price_staging.py`；基准/成本 CLI 与 meta/声明；保持既有 HK 与腾讯退市票重建路径可用。
- [ ] **Step 4：** 跑定向 pytest（`test_market*`、`test_price_service*`、`test_screener_backtest_data*`、`test_screener_backtest_core*`、`test_screener_pool*`）；如有迁移在 dev 库 `alembic upgrade head` 并确认单 head；改动文件 ruff。
- [ ] **Step 5：** 同步文档与 §9 已知缺口（明确哪些因数据源不可得而降级声明，不再假装可修）；更新本计划并汇报。

---

### Task 3: 前端缺陷修复（§6.3）

**Files:**
- Modify: `frontend/src/components/StockChart.vue`（成交量柱颜色与 K 线同用排序后的数据，不再用倒序前的 `props.prices[i]`）
- Modify: `frontend/src/components/FinancialBars.vue`（label 带年份避免重复；`metric_value` null 安全；负值宽度/文案正确；A 股「元」单位不再显示 `$B`）
- Modify: `frontend/src/views/Market.vue`（去掉后端不存在的 `operating_margin` 死卡片；自动拉取失败给出可见错误且允许后续重试，不在会话内永久静默；ticker 用 `encodeURIComponent`）
- Modify: `frontend/src/views/System.vue`（同一接口去重请求；加载失败不显示「已停止」；单卡布局 span 合理）
- Modify: `frontend/src/views/Screener.vue`（轮询终态判断完整：completed/failed 等停止轮询；错误提示）
- Modify: `frontend/src/stores/api.ts`（`useRunScreenerSchedule` 返回类型与后端一致；`ScreenerJudgement` 补 `recommend`；去掉不必要 `any`；`headers` 合并不被 `...options` 覆盖；支持 `AbortSignal`/超时）
- Modify: `frontend/src/router/index.ts`（404 兜底路由 + 页面标题）
- Modify: `frontend/src/components/CommandPalette.vue`（dialog 语义/aria-modal/焦点陷阱与归还）
- Modify: `frontend/src/components/StockSearch.vue`（卸载清理防抖定时器）
- Modify: `frontend/index.html`（读取主题值时校验合法值）
- Modify: `frontend/src/main.ts` / echarts 引入处（echarts 按需引入，零新依赖；Element Plus 维持全量，待确认项 5）
- Modify: `frontend/README.md`（移除 `src/types/`/`npm run gen`/`vue-echarts` 等旧描述，补 `FinancialBars.vue` 与现有结构）
- Test: 无前端单测框架；验证以 `cd frontend && npm run build`（vue-tsc -b + vite build）为准，逐文件检查不新增依赖

**Interfaces:**
- Consumes: 现有 `/api/v1` 接口与 `src/stores/api.ts` 手写类型
- Produces: 图表/展示/错误态/权限语义/类型与打包修复；构建通过

- [ ] **Step 1：** 逐个对照 audit §6.3 确认缺陷位置与后端实际字段（尤其 Market 卡片指标、System 接口、schedule 返回字段），列出改动点。
- [ ] **Step 2：** 按文件实现修复；echarts 按需导入；不引入新依赖；同步 README。
- [ ] **Step 3：** 运行 `cd frontend && npm run build`，修复类型/构建错误直至通过；检查 `git diff` 无无关改动。
- [ ] **Step 4：** 通读检查关键交互回归风险（图表红绿、null、轮询停止、错误重试、404），更新本计划并汇报。

---

### Task 4: 运维 / 配置 / 文档 / P2 清理（§6.4 / §6.5）

**Files:**
- Modify: `backend/tools/backup_db.ps1`（注释 `.sql.gz`、先判断容器运行）、`backend/tools/backup_pg.ps1`（备份目录参数化/默认相对路径，不硬编码 `E:\Project\ai_research_OS\backups`）
- Modify: `start-dev.cmd`（等 PG 健康检查、提示/执行迁移，保持 Windows 可用）
- Modify: `USAGE.md`（备份恢复步骤宿主机/容器路径一致）、`README.md` / `backend/README.md`（Windows 启动命令、Python 版本统一、tools/scripts 路径）
- Modify: `docker/docker-compose.yml`（端口绑 `127.0.0.1`；镜像不换仅注释说明）
- Modify: `backend/main.py`（默认 host `127.0.0.1`）
- Modify: `backend/core/scheduler.py` / `backend/core/scheduler_routes.py`（手动触发不阻塞请求且走 `max_instances`/并发保护；`add_job` 设 `misfire_grace_time`；关闭流程 `wait` 合理并释放 `RedisCache`）
- Modify: `backend/api/app.py`（`/health` 检查 DB 可用性并返回 degraded/503 等；启动 DB 失败行为明确；通用 500 结构化 JSON handler；请求日志含状态码/耗时）
- Modify: `backend/core/logging.py`（显式配置 root logger；`DATABASE_ECHO=true` 时不被强制压到 WARNING）
- Modify: `backend/alembic/env.py`（URL 中 `%` 转义避免 ConfigParser 插值错误）、`backend/core/config.py`（`.env` 相对文件路径解析、清理 `/home/wsm/...` 默认值）
- Modify: `backend/core/exceptions.py`（删除生产零引用的 `ConfigurationError`/`DocumentParsingError`/`AuthenticationError`/`AuthorizationError`，同步测试）、`backend/core/adapters/cache.py`（仅删除确认零调用方法，保留被调用路径）
- Modify: 残留旧模块注释的少量文件（`core/background.py`、`core/market_sync.py`、`market/routes/__init__.py`、`market/service/freshness_service.py` 等）
- Modify: `backend/tests/`（补 `_percentile` 并列、`float_market_cap` 规则、`PriceService._background_refill` 真实 session 生命周期、`RedisCache` 坏 JSON/ttl=0、`get_container` 异常回滚；并覆盖 health/500/调度/配置新行为）
- 不改：`docker-compose.yml` 镜像；全仓 ruff 历史债（仍只对改动文件跑）；`.env` 旧变量（仅提醒用户手工清理）

**Interfaces:**
- Consumes: 现有 APScheduler/DI/日志/健康检查入口与 `core/config.py`
- Produces: 可执行的备份恢复与 Windows 启动、非阻塞手动调度与 misfire 保护、可观测健康/错误/日志、安全默认绑定、更全的测试护栏

- [ ] **Step 1：** 逐项核对当前实现与文档，先把可立即验证的测试缺口写成 RED 用例（`_percentile` 并列、`float_market_cap`、`RedisCache`、`get_container` 回滚等）并跑对应文件确认失败。
- [ ] **Step 2：** 实现配置/日志/健康/500/调度/关闭/安全边界与死代码清理；同步 `start-dev.cmd`、备份脚本与文档；删除项先确认零引用再删。
- [ ] **Step 3：** 补/改运维相关测试（health、500、scheduler 手动触发非阻塞/并发保护、misfire 配置、config `.env` 路径与 URL `%`）；跑定向 pytest。
- [ ] **Step 4：** 改动文件 ruff check + format --check；更新 `USAGE.md`/`README.md`/`backend/README.md` 与残余注释；改 config/env 后确认测试仍用 `airesearch_test` 且不碰 dev 数据。
- [ ] **Step 5：** 与 Task 3 一起在批次末尾跑 `cd frontend && npm run build` 与分块全量 pytest（记录结果），更新本计划并汇报；完成后按规范拟提交信息给用户过目。

---

## 收尾与验收（S4 整体）

- [ ] Task 1 门槛 1–6 全部通过并记录证据；v8 汇总与 v6/v7 历史基线并存。
- [ ] Task 2–4 各自定向测试通过、改动文件 ruff 通过；前端 `npm run build` 通过；批次末尾分块全量 pytest 通过（禁止并发）。
- [ ] 文档同步：`backend/README.md`、`USAGE.md`、`docs/ARCHITECTURE.md`、`docs/audit/2026-12-22-value-investing-architecture-review.md`、`memory/ai-research-os-session.md`、本计划全部勾选/记录。
- [ ] 遗留外置待办单独提醒：外部 MySQL 旧密码轮换、本机 `.env` 旧变量清理、Element Plus 按需打包（需新依赖另行确认）。
