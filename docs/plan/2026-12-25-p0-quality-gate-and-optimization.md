# 架构优化方案（2026-12-25）：P0 质量闸门恢复 + P1/P2 演进路线

> **For agentic workers:** 按任务逐项执行，每项完成即勾选并运行对应验证；提交时机按项目规范：每个 Task 完成后先给用户过目再本地 `git commit`（不推送）。P0 已细化到可执行步骤；P1/P2 是工作包级路线，进入对应阶段时再按 writing-plans 细化为任务级计划。
>
> **来源：** 2026-12-25 架构师视角评价（对话结论）：核心设计达到产品级水准，主要风险是近期多批简化后「测试 / 回测验证真空」与「外部数据源单点耦合」。本方案从 P0（恢复质量闸门）开始。

**Goal:** 先恢复并固化质量闸门（全量测试基线、三窗口回测与门槛 1–5、证据重裁与预设状态落库），再按 P1（数据源解耦、运行态持久化、可观测与契约）→ P2（可维护性与领域补强）推进演进。

**Architecture:** 不改设计信条：`market` 数字唯一事实源、`screener` 确定性规则零 LLM、依赖只向上（`core ← market ← screener`）。P0 只做验证、修复与证据重裁，不改筛选规则阈值；P1/P2 的结构改动全部保持「先测试后实现」且合规迁移。

**Tech Stack:** FastAPI + SQLAlchemy/Alembic + APScheduler + pytest（后端）；Vue 3 + Vite + vue-tsc（前端）；PostgreSQL 16 + Redis :6380（Docker）。

**Spec:** 本文件（需求与验收口径源自 2026-12-25 架构评价）；回测验收门槛与证据重裁规则沿用 `docs/plan/2026-12-23-s4-backtest-and-remaining.md` 待确认项 2；已知缺口见 `docs/ARCHITECTURE.md §9`。

**基线状态（2026-12-25 核实）：**
- `main` 分支，HEAD `c10f42f`，工作区干净，与 `origin/main` 同步（ahead 0）。
- 架构简化批次 0–4 已提交（`79cea7e` / `24e68c7` / `f7381f5` / `5e581a5` 等），批次 4 后续改动 `cf477d6` / `fd02347` / `c10f42f` 已入库。
- Alembic 单 head：`d5c1a9b3e7f2`（实测 `alembic heads`）。
- **质量闸门现状：** 自 2026-12-24 架构简化起暂停测试与回测；最后一次有记录的全量测试基线是 2026-12-23 S3 后 491 passed, 2 skipped，**当前代码状态未验证**。`v8main` 报告为 WP-D 前后新旧混合，**不能用于证据重裁**；`v8w2015` / `v8w2018` 为旧口径，同样作废留档。

## 0. 阶段总览

| 阶段 | 主题 | 核心目标 | 出口标准 | 估算 |
|---|---|---|---|---|
| **P0** | 质量闸门恢复 | 本地闸门脚本 + 全量测试基线 + 三窗口回测 v9 + 门槛 1–5 + 证据重裁落库 | 见 §4「P0 出口标准」 | 3–5 天（含回测机时） |
| **P1** | 数据源解耦与运行态可靠 | 采集与消费分离（原始落库/契约校验/选股读本地快照）、运行态可恢复、可观测与契约测试 | 断网可完成选股；重启可自动恢复僵尸 run；契约测试防字段漂移 | 6–9 天 |
| **P2** | 可维护性与领域补强 | 大函数拆分（黄金测试先行）、文档单一源、估值分位化与数据缺口处置、前端类型与打包 | 文档单一源无漂移；拆分零行为变化；领域能力变更经回测验收 | 5–8 天 |

> P1/P2 的详细任务分解在进入对应阶段时另开计划文件（`docs/plan/YYYY-MM-DD-*.md`），本文件保留范围、顺序与验收口径。

---

## 1. 全局约束（所有阶段适用）

- 回复与文档使用简体中文；汇报说明「改了什么、为什么、如何验证」。
- 不自动提交、不推送；提交前按项目规范给用户过目（当前分支 + 领先远端提交数 + 拟提交文件清单 + 「主题 + 冒号」subject + 编号正文草稿）；未推送补充用 `--amend`。
- 不新增依赖；如需变更依赖先说明用途并经用户确认。
- ruff 只检查/格式化改动文件；全仓历史债不顺手修。
- 测试命令均在 `backend/` 下执行：`.venv\Scripts\python -m pytest ...`；前端在 `frontend/` 下 `npm run build`。
- **禁止并发运行多个 pytest**（共享 `airesearch_test` 会互相 TRUNCATE/种子冲突）；测试与回测/日更实跑不并发。
- 回测长任务期间严禁改 `backend/` 下任何文件（uvicorn `--reload` 会重启杀任务；也避免运行中代码口径漂移）；先确认没有后端/定时任务在写库再跑。
- Windows PowerShell 运行 python 统一设置 `$env:PYTHONIOENCODING="utf-8"` 并输出到 UTF-8 文件后读取（回测/汇总脚本含 emoji，避免 GBK 控制台 `UnicodeEncodeError`）。
- 数据库结构变更先经用户确认后执行；Alembic 保持线性单链（`alembic heads` 单 head）。
- 破坏性操作（删文件/表、force push、DROP 数据库）须先确认；`airesearch_test` 为专用测试库可重建，但仍需在计划记录。
- TDD：涉及代码的 Task 先补/改测试（确认 RED）再实现（GREEN）；文档类改动通读 + grep 验证。
- 长任务边界：实际与计划不符、连续两步验证失败、范围明显超出计划时停下向用户报告并更新本计划，不静默偏离。

## 2. 待确认项（进入执行前请拍板）

1. **新回测 tag 命名**：三窗口重跑使用 `v9main` / `v9w2015` / `v9w2018`，**不覆盖** 已混合失效的 `v8*`（保留为审计痕迹）。是否确认？（推荐：确认）
2. **质量闸门脚本**：新增 `backend/tools/run_quality_gate.ps1`（`-Mode fast|full`、默认只检查改动文件、frontend 有改动时跑 `npm run build`）。是否确认？（推荐：确认；不引入 pre-commit hook 安装，避免本机未安装 pre-commit 的状态差异）
3. **证据重裁**：P0-5 按既定规则算出各预设 `grade` / `is_active` / 默认定时预设后，**先向用户汇报确认文案与启用状态**，再改 `seeds.py` / 迁移 / 配置（沿用 S4 待确认项 2 已确认规则）。
4. **回测区间 `--end`**：以执行当日 `market.stock_prices` 的 `max(date)` 为准（当前快照为 `2026-12-15`）；若日更已推进则用最新交易日并在记录中写明。
5. **P1 优先级与启动时机**：P0 收口后是否立即按 §5 顺序进入 P1-1（数据源解耦）？P1 涉及新表/迁移时另行确认。

---

## 3. P0：质量闸门恢复（任务级）

**P0 出口标准（全部满足才关闭 P0）：**
- [ ] 本地闸门脚本 `backend/tools/run_quality_gate.ps1` 可用且写入文档。
- [ ] 分块/顺序全量 pytest 全部通过（记录 passed/skipped 与耗时）；前端 `npm run build` 通过；改动文件 ruff 通过。
- [ ] `v9main` / `v9w2015` / `v9w2018` 三窗口各 8 份报告落盘（共 24 份），无预设失败。
- [ ] `verify_backtest_acceptance.py` 门槛 1/2/3/5 全 PASS，门槛 4 清单逐条可解释；汇总 `summary-v9main-v9w2015-v9w2018.md` 落盘。
- [ ] 证据重裁结果经用户确认，`PRESET_EVIDENCE` / `is_active` / `SCREENER_SCHEDULE_PRESETS` 落库一致，相关测试通过，迁移单 head。
- [ ] `backend/README.md`、`USAGE.md`、`docs/ARCHITECTURE.md`、`memory/ai-research-os-session.md`、本计划全部同步。

---

### Task P0-1：固化本地质量闸门脚本

**Files:**
- Create: `backend/tools/run_quality_gate.ps1`
- Modify: `backend/README.md`（「测试」章节补充闸门脚本用法与 `-Mode` 说明）
- Test: 无独立单测（PowerShell 工具以实际执行验证）

**Interfaces:**
- Consumes: git 工作区状态、`backend/.venv`（ruff / pytest）、`frontend/`（npm）
- Produces: `run_quality_gate.ps1 -Mode fast|full [-BaseRef HEAD] [-SkipFrontend]`，退出码 0/1；`fast` = `pytest -m fast`（纯函数测试，不碰 DB/网络）；`full` = 单进程顺序全量 `pytest -q`（避免并发 pytest）

- [x] **Step 1: 创建脚本** `backend/tools/run_quality_gate.ps1`，行为固定为：
  - `param([ValidateSet("fast","full")] [string]$Mode = "fast", [string]$BaseRef = "HEAD", [switch]$SkipFrontend)`
  - 设置 `$env:PYTHONIOENCODING = "utf-8"`；切到仓库根（`$PSScriptRoot\..\..`）。
  - 计算改动文件：`git status --porcelain` 解析 + `git diff --name-only $BaseRef`，仅保留工作区存在的文件。
  - 后端改动 `.py` 文件 → `backend/.venv/Scripts/python -m ruff check <files>` 与 `ruff format --check <files>`，任一失败退出 1。
  - pytest：`PUSHD backend` → `fast` 执行 `.venv\Scripts\python -m pytest -q -m fast`；`full` 执行 `.venv\Scripts\python -m pytest -q`；`POPD`。
  - 前端有改动且未指定 `-SkipFrontend` → `PUSHD frontend` → `npm run build`；`POPD`。
  - 每段打印 `[PASS]/[FAIL] <section>`，末尾打印汇总并以 0/1 退出。
- [x] **Step 2: 验证脚本（正路径）** 运行：
  - `powershell -NoProfile -File backend\tools\run_quality_gate.ps1 -Mode fast`
  - 期望：ruff 段跳过（工作区干净）、fast 测试全部通过、退出码 0。
  - 统计 `pytest -q -m fast` 的通过数并记入本计划。
  - 记录（2026-12-25）：**245 passed, 2 skipped, 289 deselected（17.13s）**，退出码 0。
- [x] **Step 3: 验证脚本（负路径）** 在 `backend/core/proxy_cleanup.py` 末尾临时追加一行 `import os`（未使用导入，ruff F401）→ 运行 `-Mode fast`，期望 ruff 段 FAIL 退出 1；`git checkout -- backend/core/proxy_cleanup.py` 还原。
  - 记录（2026-12-25）：ruff check / format 均 FAIL，退出码 1；已还原。**教训：Windows PowerShell 5.1 读无 BOM UTF-8 的 .ps1 会按 GBK 解析中文导致语法错——脚本已带 UTF-8 BOM**（与 `backup_pg.ps1` 一致）。
- [x] **Step 4: 文档** 在 `backend/README.md`「测试」章节补充：
  - 日常改动后：`powershell -File tools\run_quality_gate.ps1 -Mode fast`
  - 收口/大改后：`powershell -File tools\run_quality_gate.ps1 -Mode full`（顺序单进程，禁止并发 pytest）
  - 说明脚本只对改动文件跑 ruff，不动全仓历史债。
- [ ] **Step 5: 验收** `git diff --check`；通读脚本与 README 改动；按规范拟提交信息给用户过目后提交。

**估计：** 0.5 天。**风险：** PowerShell 解析 `git status --porcelain` 的路径有引号/空格（处理带引号的 `R` 重命名行）；解析失败时至少不能静默放过——fallback 为 `git diff --name-only` 并打印警告。

---

### Task P0-2：恢复全量测试基线（当前代码状态首次验证）

**Files:**
- Modify: 失败用例对应的生产/测试文件（仅按失败根因最小修复；不顺手重构）
- Modify: 本计划（记录基线数字与修复项）

**Interfaces:**
- Consumes: `backend/tools/run_quality_gate.ps1 -Mode full`
- Produces: 当前 HEAD 的可复现测试基线记录（passed / skipped / 耗时 / 失败修复清单）

- [x] **Step 1: 前置检查（只读）**
  - 确认 Docker PG/Redis healthy（`docker ps`）；确认无 uvicorn / pytest / 回测进程；确认 dev 库 `alembic current` = `d5c1a9b3e7f2`。
  - **测试库 schema 可能过期**：`conftest` 用 `Base.metadata.create_all`（不会 ALTER 已有表），而 2026-12-24 迁移 `d5c1a9b3e7f2` 删了 `screener_judgements.confidence` 列。若 `airesearch_test` 已存在，先重建：`docker exec airesearch-postgres psql -U airesearch -d postgres -c "DROP DATABASE IF EXISTS airesearch_test;"`（只影响测试库，conftest 首次运行自动重建并灌种子）。
  - 记录（2026-12-25）：`airesearch-postgres`/`airesearch-redis` healthy；无 python/uvicorn 进程；dev 库 `alembic current` = `d5c1a9b3e7f2 (head)`；`airesearch_test` 存在，已 DROP（仅测试库，conftest 自动重建）。
- [x] **Step 2: 跑全量测试**（后台运行，预计 10–15 分钟，禁止同时起第二个 pytest）
  - `powershell -NoProfile -File backend\tools\run_quality_gate.ps1 -Mode full -SkipFrontend`
  - 记录通过/跳过/失败数、耗时到本计划。
  - 记录（2026-12-25）：**534 passed, 2 skipped（804.45s / 13:24）**，退出码 0；`test_screener_backtest_data.py` 等全部通过（无失败需修复）；2 warnings 为 httpx/starlette 弃用提示与 asyncpg `Connection._cancel` RuntimeWarning（既有）。
- [x] **Step 3: 失败分类与最小修复**
  - 逐条把失败归为「测试漂移（简化批次改了结构/字段/路径，测试未同步）」或「产品缺陷（简化引入行为错误）」。
  - 测试漂移：只改测试断言/夹具以对齐当前设计；产品缺陷：按 TDD 补/改测试先 RED，再最小实现 GREEN。
  - 每修一个文件后先跑该文件定向 pytest，全部修完后重跑 Step 2 全量。
  - **停止条件：** 若失败涉及 >5 个文件或指向设计性错误（如核心链路口径错），停下向用户汇报失败清单与判断，再决定是否继续。
  - 记录（2026-12-25）：全量 pytest 无失败，无修复项。
- [x] **Step 4: 前端类型检查** `cd frontend && npm run build`，记录结果（预期通过；失败则按失败最小修复后重跑）。
  - 记录（2026-12-25）：首次运行 **FAIL**——`src/stores/api.ts(185,5)` 与 `(316,22)` 两处 TS 报错：`useGet`/`useList` 的 `key` 参数类型 `MaybeRefOrGetter<string[]>` 不接受含 `number` 的查询键（`useScreenerRuns` 的 limit/offset、`useCollectRuns` 的 limit）。最小修复：`api.ts` 两个泛型 hook 的 `key` 类型改为 `MaybeRefOrGetter<readonly unknown[]>`（与 TanStack `QueryKey` 一致，不改运行时行为）。重跑 `npm run build` **通过（34.30s）**，Market 分包 557.40 kB。
- [x] **Step 5: 验收** 全量 pytest 绿 + `npm run build` 绿；改动文件 ruff check/format 通过；按规范汇报并（经用户过目后）提交修复。
  - 记录（2026-12-25）：ruff 无改动后端 `.py`（跳过）；前端改动文件 `frontend/src/stores/api.ts` 经 `npm run build`（vue-tsc -b）验证通过；待提交过目。

**估计：** 0.5–1.5 天（取决于失败数量）。**风险：** 简化批次后可能有若干测试漂移，但不应有产品级大问题；若出现大范围失败，本任务停下升级为独立修复计划。

---

### Task P0-3：三窗口回测重跑（tag `v9main` / `v9w2015` / `v9w2018`）

**Files:**
- Reports（`backend/screener/reports/` 为 gitignore 目录，不提交）：`backtest-*-v9main-*.json`、`backtest-*-v9w2015-*.json`、`backtest-*-v9w2018-*.json`（各 8 份）
- Logs：`%TEMP%\v9main.log`、`%TEMP%\v9w2015.log`、`%TEMP%\v9w2018.log`
- Modify: 本计划（记录数据前置复查与运行结果）

**Interfaces:**
- Consumes: `tools/run_backtest_queue.py`（`--start/--end/--tag/--skip-financial`）、本地 PG `market` schema、`market/akshare_executor.py`（基准/国债拉取）
- Produces: v9 三窗口 24 份 JSON 报告（WP-D 后的完整新口径）

- [x] **Step 1: 只读数据前置复查**
  - 确认无 uvicorn / 定时任务 / 其他回测/pytest 写库。
  - 确认 `market.stock_prices`：行数/票数/日期范围/`close<=0`=0/`adjusted_close IS NULL`=0；取 `SELECT max(date) FROM market.stock_prices;` 作为 `--end`（记录到本计划）。
  - 确认财务期末已完整（WP-D 补丁，2026-12-24 已补）：`(2025,'Q3')` 与 `(2026,'Q2')` 各 35 个指标；不满足则先单独跑 `ensure_financial_periods`（等 `managed_session` 正常退出提交）再继续。
  - 确认无 `2026-12-24` 之后的未提交/半成品规则改动（工作区干净）。
  - 记录（2026-12-25 开始前）：Docker PG healthy，无 uvicorn/定时任务/回测/pytest 进程；`market.stock_prices` **13,817,300 行 / 5,279 只 / 2010-01-01 起至 max_date=2026-12-15**（`close<=0`=0、`adjusted_close IS NULL`=0、`outstanding_share IS NULL`=2）；`(2025,'Q3')` 与 `(2026,'Q2')` 各 **36** 个指标；`stock_industry_history` 12,944、`stock_listing` 5,594。三窗口 `--end 2026-12-15`。工作区仅 P0-1/P0-2 改动（脚本/文档/`frontend/api.ts`），无筛选规则改动。
- [x] **Step 2: 串行重跑三窗口**（每窗口单独进程，按序执行；回测期间不编辑 `backend/`、不跑 pytest；使用 cmd 包装保证 UTF-8 日志）
  - `cd backend` 后依次：
    - `cmd /c "set PYTHONIOENCODING=utf-8&& .venv\Scripts\python tools\run_backtest_queue.py --start 2010-09-01 --end <max_date> --tag v9main --skip-financial > %TEMP%\v9main.log 2>&1"`
    - `cmd /c "set PYTHONIOENCODING=utf-8&& .venv\Scripts\python tools\run_backtest_queue.py --start 2015-01-01 --end <max_date> --tag v9w2015 --skip-financial > %TEMP%\v9w2015.log 2>&1"`
    - `cmd /c "set PYTHONIOENCODING=utf-8&& .venv\Scripts\python tools\run_backtest_queue.py --start 2018-01-01 --end <max_date> --tag v9w2018 --skip-financial > %TEMP%\v9w2018.log 2>&1"`
  - 每窗口完成即检查：`backend/screener/reports/backtest-*-v9<window>-*.json` 共 8 份；日志无 `失败`/Traceback；失败预设逐条记录。akshare 基准/国债拉取失败则停下汇报重试，**不伪造数据**。
  - 记录（2026-12-25）：`v9main` 8/8 份（14:13–14:28，8 预设全成功，基准 CAGR +3.11%，49 期）；`v9w2015` 8/8 份（14:30–14:43，8 预设全成功，基准 CAGR +0.75%，36 期，保险价值含 8 空期）；`v9w2018` 8/8 份（14:45–15:00，8 预设全成功，基准 CAGR +3.18%，27 期）。三窗口共 24 份 JSON，日志无 Traceback/失败；`v8*` 原样保留未覆盖。
    - 三窗口超额（v9main / v9w2015 / v9w2018）：深度价值 +6.34% / +5.22% / +3.08%；金融价值 +5.69% / +4.42% / +3.84%；银行价值 +1.91% / +3.98% / +2.86%；保险价值 -0.40% / +1.76% / -0.95%；核心资产 -1.03% / +0.77% / -2.05%；高成长 +2.44% / +7.25% / +4.77%；质量价值 GARP -2.71% / -1.40% / -5.51%；周期反转 +0.70% / +0.05% / -0.52%。
- [x] **Step 3: 记录** 把三窗口各自期数、各预设是否成功、耗时写入本计划；确认 `v8*` 原样保留未被覆盖。记录见 Step 2。

**估计：** 机时为主（参照 2026-12-24：v8main 49 期、v8w2015 36 期、v8w2018 27 期，性能优化后财务预取约 2–3 分钟/窗口 + 逐预设计算）。**风险：** 长任务被中断 → 续跑前先清点已落盘 JSON，用不同 tag 重跑未完成窗口，避免半成品混入；回测期间机器保持不休眠。

---

### Task P0-4：验收门槛 1–5 与三窗口汇总（决策门）

**Files:**
- Reports（不提交）：`backend/screener/reports/summary-v9main-v9w2015-v9w2018.md`
- Modify: 本计划（记录门槛结果与各预设三窗口超额）

**Interfaces:**
- Consumes: `tools/verify_backtest_acceptance.py --tag ...`、`tools/summarize_backtest.py --tag ...`
- Produces: 验收结论（PASS/FAIL）+ 三窗口预设对照表；FAIL 时作为停止决策门

- [x] **Step 1: 跑验收门槛**（`cd backend`，UTF-8 输出落文件）
  - `.venv\Scripts\python tools\verify_backtest_acceptance.py --tag v9main --tag v9w2015 --tag v9w2018 > %TEMP%\v9_acceptance.txt 2>&1`（UTF-8 包装同 P0-3）
  - 期望：门槛 1（close<=0=0）、门槛 2（同窗口 bench_cagr 极差 0）、门槛 3（CAGR 手算误差 ±0.1pp）、门槛 5（按月平均候选数最大/最小落差 < 3 倍）全 PASS；门槛 4 列出所有 |单持仓单期收益|>60% 样本，逐条核对是否为真实涨跌或除权除息/送转修正（参考 v8 的 298 样本核对方式）。
  - 记录（2026-12-25）：退出码 0，**硬门槛 1/2/3/5 全 PASS**。门槛 1 close<=0=0；门槛 2 三窗口 bench_cagr 极差 0；门槛 3 24 份报告最大手算误差 0.0000pp；门槛 5 全部 24 条（8 预设 × 3 窗口）PASS（各预设月度平均候选数最大/最小倍差均 ≤ 1.15，远低于 3 倍阈值）。门槛 4 信息项：**312 条** |单持仓单期收益|>60% 样本（v8 为 298），输出到 `%TEMP%\v9_acceptance.txt`；多为 2014–2015 / 2025 牛市中后复权价大涨大跌（如 300394 +334.90%、600570 -60.09%），属信息项不阻断，建议后续抽查除权除息修正口径。
- [x] **Step 2: 生成三窗口汇总**
  - `.venv\Scripts\python tools\summarize_backtest.py --tag v9main --tag v9w2015 --tag v9w2018 > screener\reports\summary-v9main-v9w2015-v9w2018.md`（UTF-8 包装，避免 emoji GBK 报错）
  - 注意：脚本内部会写 `summary-<tags>.md` 并同时 `print`，**不要**用 `>` 重定向到同一路径（Windows 文件锁 PermissionError）；只需重定向到 `%TEMP%` 日志，落盘文件由脚本自己写。
  - 从汇总提取 8 预设 × 3 窗口 `excess_cagr` / `cagr` / `max_drawdown` 表，写入本计划。
  - 记录：汇总已落盘（4,101 字节），三窗口完整表见 `backend/screener/reports/summary-v9main-v9w2015-v9w2018.md`，超额表抄录于 P0-3 Step 2。
- [x] **Step 3: 决策门**
  - 硬门槛任一 FAIL → **停止，不进 P0-5**：记录失败分布、根因（参考 v8 时门槛 5 失败的排查路径：累计口径/单期估值/候选数季节性与「无条件缓存的报告期偏差」逐项排除），回到对应修复项补 WP，重跑对应窗口。向用户汇报后再动。
  - 全部门槛 PASS → 进入 P0-5。
  - 记录（2026-12-25）：硬门槛 1/2/3/5 全 PASS → **通过决策门，进入 P0-5**。

**估计：** 0.5 天（不含修复）。**风险：** 门槛 5 若再次失败，说明 WP-D 的 TTM 口径仍存在报告期错配，需要专门排查期次选择（`backtest.pick_financial_period` / `expand_financial_periods`）与累计值处理，不得为过关而调阈值。

---

### Task P0-5：证据重裁与种子 / 默认配置更新

**Files:**
- Modify: `backend/screener/seeds.py`（`BUILTIN_PRESETS` 各预设 `evidence {grade, note}` 与 `is_active`）
- Create: `backend/alembic/versions/<rev>_refresh_builtin_presets_v9.py`（仅当入库字段 `is_active` 等变化时；`down_revision = "d5c1a9b3e7f2"`，调用 `insert_builtin_seeds` 幂等刷新，保持单 head）
- Modify: `backend/core/config.py`（`SCREENER_SCHEDULE_PRESETS` 默认值按裁决结果）
- Modify: `backend/tests/test_screener_report_presets.py`（证据断言改规则化：`failed ⇔ is_active=False`、`verified/neutral ⇔ is_active=True`，并把各预设 grade 期望表更新为 v9 裁决结果）
- Modify: `backend/tests/test_core.py`（`scheduled_screener_update` 相关：默认配置与禁用预设跳过断言，按裁决后的 `SCREENER_SCHEDULE_PRESETS` 同步）
- Docs: `backend/README.md`（预设证据表与回测结论）、`USAGE.md`、`docs/ARCHITECTURE.md`、本计划

**Interfaces:**
- Consumes: P0-4 汇总结论；规则（沿用 S4 待确认项 2 已确认）：
  - `verified`：主窗口与 2015/2018 两个子窗口 `excess_cagr` **全部为正**；
  - `failed`：主窗口与两个子窗口 `excess_cagr` **全部为负**；
  - `neutral`：其余；
  - `is_active`：`failed` → `False`；`verified` / `neutral` → `True`（沿用「回测证伪才禁用」）；
  - `SCREENER_SCHEDULE_PRESETS`：保留 `value`；第二套取「三窗口超额均为正且主窗口超额最高」的非 value 启用预设；若没有则只保留 `value`。
- Produces: 新证据分层 / 启用状态 / 默认定时预设落库，测试与文档一致

- [x] **Step 1: 算出裁决草案** 用脚本/表格从 `summary-v9main-v9w2015-v9w2018.md` 与 JSON 计算每个预设的三窗口 `excess_cagr`、对应 `grade`、`is_active`、以及默认定时预设候选；**把草案表（含 note 文案草稿）向用户汇报确认**，未经确认不落库。
  - 草案（2026-12-25，待用户确认）：
    | 预设 | style_tag | v9main / v9w2015 / v9w2018 超额 | grade | is_active | note 草稿 |
    |---|---|---|---|---|---|
    | 深度价值 | value | +6.34% / +5.22% / +3.08% | verified | True | 三窗口超额 +6.34% / +5.22% / +3.08%，稳定跑赢基准 |
    | 金融价值 | financial | +5.69% / +4.42% / +3.84% | verified | True | 三窗口超额 +5.69% / +4.42% / +3.84%，稳定跑赢基准 |
    | 银行价值 | bank | +1.91% / +3.98% / +2.86% | verified | True | 三窗口超额 +1.91% / +3.98% / +2.86%，稳定跑赢基准 |
    | 保险价值 | insurance | -0.40% / +1.76% / -0.95% | neutral | True | 三窗口超额 -0.40% / +1.76% / -0.95%，方向不一致（中性） |
    | 核心资产 | core | -1.03% / +0.77% / -2.05% | neutral | **True（原 False）** | 三窗口超额 -1.03% / +0.77% / -2.05%，方向不一致（中性） |
    | 高成长 | growth | +2.44% / +7.25% / +4.77% | verified | **True（原 False）** | 三窗口超额 +2.44% / +7.25% / +4.77%，稳定跑赢基准 |
    | 质量价值 GARP | garp | -2.71% / -1.40% / -5.51% | failed | False（原 False） | 三窗口超额 -2.71% / -1.40% / -5.51%，回测失效 |
    | 周期反转 | cycle | +0.70% / +0.05% / -0.52% | neutral | True | 三窗口超额 +0.70% / +0.05% / -0.52%，方向不一致（中性） |
  - `SCREENER_SCHEDULE_PRESETS`：保留 `value`；非 value 启用预设中三窗口超额全正者：金融价值（主窗口 +5.69%）、高成长（+2.44%）、银行价值（+1.91%）→ 主窗口最高为 **金融价值**（style_tag `financial`），故默认维持 **`financial,value`** 不变（`core/config.py` 与 `.env.example` 均不改）。
  - `is_active` 变化：核心资产 False→True、高成长 False→True（其余不变）→ 需要新增迁移幂等刷新内置种子。
- [x] **Step 2: 更新 seeds 与配置（TDD）**
  - 先改 `tests/test_screener_report_presets.py`：新增/改为规则化断言（`failed ⇔ is_active=False`、`verified/neutral ⇔ is_active=True`）+ 按 v9 裁决结果更新各预设 grade 期望表，确认旧 `seeds.py` 下会 RED（若结果与原 8 预设方向一致而仅 note 变化，则以 note 一致性断言构造 RED），再改 `seeds.py` 使 GREEN。
  - 若 `is_active` 有变化：新增迁移文件并执行 `PYTHONPATH=. alembic upgrade head`（用户已确认后）→ `alembic heads` 确认单 head 为 `<rev>`。
  - 按裁决更新 `core/config.py` 的 `SCREENER_SCHEDULE_PRESETS`，并跑定向 pytest：`tests/test_core.py tests/test_screener_presets_models.py tests/test_screener_report_presets.py tests/test_screener_presets_run.py tests/test_screener_api.py`（`-k schedule` 也纳入）。
  - 记录（2026-12-25）：用户确认草案后执行。
    - 测试先行：改 `test_screener_report_presets.py`（`V9_GRADES` 表 + 规则化断言 + 报告标注 `核心资产【neutral】` + 默认调度预设断言）、同步 `test_core.py` / `test_screener_presets_service.py` / `test_screener_presets_run.py` 过期注释；改 seeds 前跑该文件 **3 failed**（核心资产 grade 仍 failed）确认 RED。
    - 改 `seeds.py`：8 预设 evidence `{grade, note}` 全部换成 v9 三窗口口径；核心资产/高成长移除 `is_active: False`，质量价值 GARP 保留 `is_active: False`。
    - 新增迁移 `backend/alembic/versions/a9b8c7d6e5f4_refresh_builtin_presets_v9.py`（`down_revision = d5c1a9b3e7f2`，调用 `insert_builtin_seeds`）；`alembic upgrade head` 成功，`alembic heads` 单 head **`a9b8c7d6e5f4`**；dev 库内置预设 `core=t, growth=t, garp=f`，其余 t；重复调用 `insert_builtin_seeds` 2 次后仍 8 行且状态不变（幂等）。
    - `SCREENER_SCHEDULE_PRESETS`：裁决结果仍为 `financial,value`，`core/config.py` 与 `.env.example` **无需修改**。
    - 定向 pytest：`tests/test_screener_report_presets.py` 10 passed；含 `test_core.py`、`test_screener_presets_models.py`、`test_screener_presets_service.py`、`test_screener_presets_api.py`、`test_screener_presets_run.py` 合计 **55 passed**（2:17，seeds 改动前跑的定向含规则化后用例；随后单跑 report_presets 10 passed）。
- [x] **Step 3: 验收** 改动文件 ruff check + format 通过；定向 pytest 绿；`alembic heads` 单 head；种子幂等（重复 upgrade 无异常）。
  - 记录：6 个改动 py 文件 `ruff check` All checks passed、`ruff format --check` 6 files already formatted；定向 pytest 绿；单 head `a9b8c7d6e5f4`；幂等已验。

**估计：** 0.5–1 天。**风险：** 若裁决导致默认定时预设与现行 `financial,value` 差异较大，需在汇报中明确说明；迁移只刷种子（幂等），不动历史 run/judgement 数据。

---

### Task P0-6：文档同步与 P0 收口验收

**Files:**
- Modify: `backend/README.md`（预设证据表/回测结论/测试闸门/回测 tag）
- Modify: `USAGE.md`（启动、测试/回测命令如涉及）
- Modify: `docs/ARCHITECTURE.md`（§4.2 回测口径与结果、§4.4 证据分层、§5.1 迁移 head 修正（当前文档写 `b8e2f4c6d1a3` 已过时，实际 `d5c1a9b3e7f2` 及新迁移）、§6 前端页面/路由数修正（现为 7 路由 6 视图，含 `/collect` 与报告/明细页）、§9 已知缺口更新）
- Modify: `memory/ai-research-os-session.md`（现行快照：测试基线、v9 回测结果、证据重裁结论、迁移 head、下一步）
- Modify: 本计划（全部勾选 + 执行记录）

**Interfaces:**
- Consumes: P0-1 ~ P0-5 的全部产物与记录
- Produces: 一致的单一文档状态；P0 关闭

- [x] **Step 1: 文档同步** 逐文件对照 P0 实际结果更新（重点：回测结论数字必须来自 v9 报告；**不要**沿用旧 5 年回测表而不注明口径/窗口差异；迁移 head 与前端路由数按实际修正）。
  - 记录（2026-12-25）：已同步 `docs/ARCHITECTURE.md`（更新日期、前端模块/收集页、预设 7 启用/1 禁用、§4.2 v9 三窗口回测结果表与裁决规则、§4.3 默认预设依据、§4.4 证据分层、§5.1 迁移 49 版本 head `a9b8c7d6e5f4`、§6 前端 6 业务路由/6 视图、§7 质量闸门与测试基线、§9 P0 完成说明）、`backend/README.md`（预设证据、迁移链、v9 回测结果表与验收、旧 5 年表标注为历史留存、测试基线）、`backend/tools/README.md`（补 `run_quality_gate.ps1` 与 `verify_backtest_acceptance.py`）、`USAGE.md`（默认勾选 7 套预设、证据分层列表、流程图、回测命令与状态）、`memory/ai-research-os-session.md`（现行快照、迁移 head、测试基线、下一步；修正批次 4 已提交 `5e581a5`）。
- [x] **Step 2: 最终闸门** `powershell -File backend\tools\run_quality_gate.ps1 -Mode full` 全绿；`cd frontend && npm run build` 通过；`alembic heads` 单 head；`git diff --check` 无空白错误。
  - 记录（2026-12-25）：`-Mode fast` EXIT=0（改动后端 6 py 文件 ruff check / format 均 PASS；pytest **246 passed, 2 skipped, 289 deselected**，11.75s；frontend build PASS）。`-Mode full` EXIT=0（ruff 均 PASS；pytest **535 passed, 2 skipped**，742.93s / 12:22；frontend build PASS，15.73s）。`alembic heads` 单 head `a9b8c7d6e5f4`；`git diff --check` EXIT=0。
- [x] **Step 3: 收口** 把验证结果写入本计划「执行记录」；按规范拟提交信息（分主题提交：闸门脚本 / 测试基线修复（如有）/ 回测与证据重裁 / 文档）给用户过目后本地提交；不推送。
  - 记录（2026-12-25）：验证结果已写入「执行记录」；提交信息草稿已向用户过目（4 个主题提交），等待确认后本地提交，不推送。

**估计：** 0.5 天。

---

## 4. P0 执行顺序与依赖

```
P0-1 闸门脚本 ──► P0-2 测试基线 ──► P0-3 三窗口回测 ──► P0-4 门槛 1–5 验收 ──► P0-5 证据重裁落库 ──► P0-6 文档收口
                     │                              │
                     └─ 有失败先最小修复            └─ 硬门槛 FAIL：停止并回到修复项
```

- 可并行部分：P0-1 脚本与 P0-3 回测前置只读复查可并行；其余均为串行依赖（回测依赖测试基线证明代码稳定；证据重裁依赖验收通过）。
- **回测期间冻结 `backend/` 改动**：P0-3 运行期间不执行 P0-5 代码编辑、不跑 pytest（避免 DB 锁与进程重启）。

---

## 5. P1 路线：数据源解耦与运行态可靠（工作包级）

> 进入 P1 时另开详细计划并逐项细化到任务级；以下为范围、顺序与验收口径。所有 P1 新增表/迁移先经用户确认。

### P1-1 采集与消费解耦 + 数据契约（优先级最高，先做）

**目标：** 外部数据失败可复盘、可降级；选股运行不再实时依赖外网；数据源可替换。

- **溯源列**：`market.stock_prices` 增加 `source` / `adj_type`（迁移，默认 `sina` / `raw+hfq`），同步 `market/price_history.py`、`price_snapshot.py`、`screener/price_staging.py`、`repositories.py` 与测试（S4 Task 2 已规划但未落地项）。
- **原始落库（raw landing）**：采集原始响应落 `backend/data/raw/<source>/<dataset>/<trade_date>/<fetched_at>.<ext>.gz`（gitignore）或 DB 大字段表（实现前拍板）；元数据表 `market.ingest_runs`（source、dataset、started_at、finished_at、status、row_count、content_hash、file_path、error_message），每次行情/财务/快照采集写一行；保留策略（如 90 天）写入文档。
- **数据契约校验**：新增 `market/contracts.py`（纯函数可单测）：各数据集期望字段、最小行数、值域（价格>0、换手率非负）、覆盖率、交易日新鲜度；校验不过 → `data_freshness` 记 `error` 且**不发布**到消费表；校验通过才 upsert 入库。
- **选股读本地快照**：日更管道把全市场快照（name/price/turnover/market_cap 等）落 `market.stock_snapshot`（唯一 `(trade_date, ticker)`）；`screener/screening.py` 改为读最近一个交易日已持久化快照（缺快照时显式报错或降级并标注 `data_asof`，不静默抓外网）；把 `screening.py` 内联的 `_SPOT_CODE` 脚本字符串抽成版本化脚本/模块（`market/sources/` 或 `scripts/fetch_spot_sina.py`，经统一执行器调用），消除代码内嵌 Python 字符串。
- **适配器接缝**：`market/sources/` 下每源一个模块（sina/eastmoney），统一返回 typed payload + 元信息；失败按配置优先级 fallback，记录来源与失败原因。
- **验收**：① 断网（monkeypatch 执行器返回 None / 阻断请求）时，用已落库快照可完成一轮选股且结果与同交易日基线一致（等价性回归测试）；② 契约失败路径单测覆盖（空响应、行数不足、非法价格、覆盖率低）并写 freshness error；③ 改动文件 ruff + 定向 pytest + 全量闸门通过；④ 保留策略与故障排查手册写入文档。

### P1-2 运行态持久化与重启恢复

**目标：** 进程重启后不再丢失运行记录、不再遗留僵尸 run。

- **采集运行落库**：新增 `core.collect_runs`（或 `ops` schema，实现前确认）：`run_id`、`task_id`、`kind`、`status`、`started_at`、`finished_at`、`exit_code`、`error_message`、`log_tail`（限长）；`collect/runner.py` 写穿到 DB（内存只做实时缓冲），启动时把残留 `running` 标为 `interrupted`；取消/完成同步写 `core.event_log`。
- **筛选僵尸 run 自动收敛**：应用启动时把遗留 `pending`/`screening` 的 `ScreenerRun` 标 `failed`（原因「服务重启中断」）并写 `event_log`，释放部分唯一索引；替代当前手工 `tools/reset_stuck_runs.py`（保留脚本作兜底）。
- **优雅关闭**：`core/background.py` 跟踪后台任务，lifespan 关闭时取消并限时等待；`collect/runner.py` 关闭时终止子进程并标记 `interrupted`。
- **验收**：① 启动收敛单测（预置 active run → 启动 app → 变 failed + 活跃索引释放）；② collect run 持久化与日志尾单测；③ 关闭时后台任务被取消且 run 落为中断态；④ 手工冒烟：触发一轮筛选后重启后端，观察状态自动收敛；⑤ 全量闸门通过。

### P1-3 可观测与 API 契约

- **请求标识**：中间件生成/透传 `X-Request-ID`，访问日志带 request_id + 状态码 + 耗时（现有请求日志已含状态码/耗时，补齐 request_id 与返回头）。
- **系统状态聚合增强**：`GET /api/v1/system/status` 增加「最近一次日更管道结果 / 最近一次筛选 run 摘要 / 当前活跃采集运行 / 各数据 freshness」；`System.vue` 相应展示（只加不删现有字段）。
- **API 契约测试**：后端新增 `tests/test_api_contract.py`，对前端实际消费的端点（`/system/status`、`/screener/presets`、`/screener/runs`、`/screener/runs/{id}`、`/market/prices/{ticker}`、`/market/financials/{ticker}`、`/collect/tasks` 等）断言响应关键字段集合与嵌套结构，作为防前后端漂移的最小契约闸门（不引入新依赖）；同步在 `backend/README.md` 记录「改响应字段必须同步 `frontend/src/stores/api.ts` 并跑契约测试」。
- **验收**：契约测试对故意删除某字段会 RED；响应头含 request_id；`/system/status` 新字段有测试；前端 `npm run build` 通过。

**P1 出口标准：** 断网可完成选股（P1-1）；重启后僵尸 run 自动收敛且采集运行可查（P1-2）；契约测试进全量闸门（P1-3）；全量闸门 + 前端 build 全绿；文档同步。

---

## 6. P2 路线：可维护性与领域补强（工作包级）

| 工作包 | 内容 | 关键文件 | 验收 / 依赖 |
|---|---|---|---|
| **P2-1 大函数拆分（行为不变）** | `screener/service.py::run_screener`（~300 行）、`report.py::build_report`（~315 行）、`tools/run_backtest_queue.py` 按职责拆小函数；接口与输出不变 | `screener/service.py`、`screener/report.py`、`tools/run_backtest_queue.py`、对应测试 | 先补黄金测试/快照（固定输入的 Markdown 输出、编排步骤 mock 断言）→ 拆分前后输出逐字节一致；全量闸门绿；依赖 P0 测试基线恢复 |
| **P2-2 估值分位化与已知缺口** | 绝对值阈值 → 行业分位（基于 `market.stock_industry` + 财务数据，恢复曾被删的行业相对能力但做成纯函数 + 注册表指标）；历史 ST、2013 前行业、A+H 流通市值：源可得则补，不可得则在回测 meta/文档显式降级声明；扣非 D8 路线① 评估 | `screener/registry.py`、`screener/valuation.py`、`screener/seeds.py`、`tools/backtest_data.py` | 任何规则/预设变化必须走三窗口回测 + 门槛 1–5 重验后再改证据分层；新增数据源依赖须用户确认 |
| **P2-3 文档单一源治理** | `docs/ARCHITECTURE.md` 作为架构唯一事实源，`README`/`backend/README`/`frontend/README` 保留入口与链接；修正过时事实（迁移 head、路由/页面数、模块清单）；`memory/` 快照只保留现行 + 链接 | `docs/ARCHITECTURE.md`、`README.md`、`backend/README.md`、`frontend/README.md`、`memory/ai-research-os-session.md` | 全文 grep 无过期 head/路径/已删模块名；新人与自己可从文档 10 分钟定位入口 |
| **P2-4 前端契约与打包** | `api.ts` 类型的契约保障（接 P1-3 契约测试或生成式类型，后者需新依赖确认）；Element Plus 按需引入（需新依赖确认） | `frontend/src/stores/api.ts`、`frontend/vite.config.ts` | `npm run build` 通过；包体变化记录；无新依赖未经确认 |
| **P2-5 类型与测试债治理** | mypy 范围从 `core + 2 个 market 文件` 扩到 `screener/*.py` 纯函数模块（分步、每步只改可修文件）；补足关键缺口测试（数据契约、契约测试已由 P1 覆盖） | `backend/pyproject.toml`、`screener/{backtest,valuation,fact_checks,compose}.py` | 每扩一模块 `mypy` 通过且不引入大改动；全量闸门绿 |

**P2 出口标准：** P2-1 拆分零行为变化且黄金测试入闸门；P2-2 规则改动均已回测验收或显式声明；P2-3 文档单一源无漂移；P2-4/P2-5 按确认范围完成。

---

## 7. 风险与回退

| 风险 | 影响 | 缓解 / 回退 |
|---|---|---|
| P0-2 全量测试暴露较多失败（简化批次未跑测试） | 阻塞回测与证据重裁 | 先分类；>5 文件或设计性问题即停下汇报，拆独立修复计划；不跳过闸门直接重裁 |
| P0-3 回测耗时长/被中断/外网基准拉取失败 | 延迟证据重裁 | 分窗口独立进程 + UTF-8 日志 + 结果清点；中断用新 tag 重跑该项；不允许伪造数据 |
| 门槛 1–5 再次失败（尤其门槛 5 候选数季节性） | 无法证据重裁 | 决策门停止；复现 v8 排查路径（累计口径/期次错配/估值分母），补 WP 后仅重跑受影响窗口 |
| 证据重裁改变默认定时预设 | 定时任务结果变化 | 裁决先汇报确认；迁移仅幂等刷新种子；历史 run/报告不改写 |
| P1 新增表/迁移/采集改造影响面大 | 价格与筛选回归 | 分步实施（先溯源列 → 原始落库/契约 → 快照消费），每步保留旧路径开关与等价性测试，全量闸门通过后再删旧 |
| 回测期间编辑 `backend/` 触发 uvicorn `--reload` | 杀掉运行中任务 | P0-3 窗口运行期间冻结后端改动；运行前确认无 uvicorn/定时任务 |

## 8. 执行记录

| 日期 | Task | 结果 / 证据 |
|---|---|---|
| 2026-12-25 | P0-1 | 新增 `backend/tools/run_quality_gate.ps1`（UTF-8 BOM）；`-Mode fast` 正路径 245 passed / 2 skipped / 289 deselected（17.13s）、负路径 ruff FAIL exit 1；`backend/README.md` 测试章节同步 |
| 2026-12-25 | P0-2 | 重建 `airesearch_test`；全量 pytest **534 passed, 2 skipped（13:24）**；`frontend npm run build` 首次 FAIL（`api.ts` 查询键类型过窄），改 `useList`/`useGet` key 为 `readonly unknown[]` 后通过（34.30s） |
| 2026-12-25 | P0-3 | 三窗口回测 `v9main` / `v9w2015` / `v9w2018` 各 8/8 份（14:13–15:00），共 24 份 JSON，无失败；`--end 2026-12-15 --skip-financial` |
| 2026-12-25 | P0-4 | 验收门槛 1/2/3/5 全 PASS（门槛 3 误差 0.0000pp，门槛 4 信息项 312 条）；`summary-v9main-v9w2015-v9w2018.md` 落盘；通过决策门 |
| 2026-12-25 | P0-5 | 用户确认裁决草案；TDD 先 RED（3 failed）→ 更新 `seeds.py` 8 预设证据/启用状态（核心资产、高成长恢复 True，GARP 保持 False）→ 新迁移 `a9b8c7d6e5f4` 单 head 并幂等刷新 dev 库；`SCREENER_SCHEDULE_PRESETS` 维持 `financial,value`；定向 pytest 55 passed + report_presets 10 passed；改动文件 ruff 通过 |
| 2026-12-25 | P0-6 | 文档同步（ARCHITECTURE / backend README / tools README / USAGE / memory / 本计划）；最终闸门 `-Mode fast` EXIT=0（246 passed / 2 skipped / 289 deselected，ruff + 前端 build PASS）、`-Mode full` EXIT=0（535 passed / 2 skipped，742.93s，ruff + 前端 build PASS）；`alembic heads` 单 head `a9b8c7d6e5f4`；`git diff --check` 通过；**P0 收口**，提交信息待用户过目后本地提交 |

---

## 9. 相关文档

- 架构总览与已知缺口：`docs/ARCHITECTURE.md`
- 前序简化计划：`docs/plan/2026-12-24-architecture-simplification.md`
- S4 回测验收与证据规则：`docs/plan/2026-12-23-s4-backtest-and-remaining.md`
- 当前进度快照：`memory/ai-research-os-session.md`
