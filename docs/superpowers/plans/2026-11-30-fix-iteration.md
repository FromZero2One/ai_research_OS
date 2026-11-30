# 修复与优化迭代计划（2026-11-30）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans（本仓单用户，任务间耦合低，native 执行即可）。Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 修复 2026-11-30 全库审计发现的正确性 bug、静默失败、性能热点与运维缺口，不新增产品功能。

**Architecture:** 纯修复包——改行为、提性能、补可观测，不改模块边界、不新增 API 能力。按「正确性 → 可观测 → 性能 → 运维 → 清理」五个批次推进，每批独立提交，每批做完跑一次对应回归。

**Tech Stack:** FastAPI + SQLAlchemy/PG、Vue3 + TanStack Query、pytest、docker compose。

**Spec:** 本文档即规格（来自三个 explore 代理审计 + 人工核验 + 2026-11-30 高级金融分析师评审修订），行号是审计时快照，**动手前先 grep 校准**。

> **评审修订记录（2026-11-30）**：①Task 2 审计意见由五类扩为六类三态（补强调事项段/持续经营 → insufficient）；②诉讼否定句由「跳过」改为「降级 insufficient」；③market_sync 测试补同票脏未来日期用例；④砍事实检查跨候选并行（过度优化）；⑤BM25 落盘缓存降级为 TTL 调优（过度优化）；⑥/prices 后台化提前至批次三首位（日常体验优先于一次性批处理）。

## Global Constraints

- 遵守 AGENTS.md：market 是数字唯一事实源；依赖只准向上（company → market/document → knowledge → screener）；时间戳 UTC ISO-8601。
- **只减不增纪律**：本计划全部为修复/优化，任何任务不得顺手加新功能、新端点、新前端交互。
- ruff 只对触碰文件跑，不跑全仓。
- 测试注意：全量 pytest 与后台批处理严禁并发（DB 锁互踩）。
- 提交规范：「主题 + 冒号」风格、正文按件事编号、**提交信息先给用户过目再 commit**、不 push。
- 如需迁移，用 alembic autogenerate 后人工核对，删类留表约定不动。`DataFreshness` 唯一约束项**不在本计划**（属灰色地带，评审时已裁撤）。

## Review Focus

- 审计行号可能已漂移：每任务第一步是 grep 定位，找不到原文即停下报告，不猜测。
- `fact_checks` 关键词改动会直接影响判定结果（reject/insufficient 数量变化）：改后必须跑 fact_checks 全部用例，并对比一次真实 run 的报告分区统计。**审计意见六类三态与诉讼否定降级是金融语义决策**：强调事项段/持续经营 → insufficient，否定句 → insufficient，两者都不得静默 pass。
- `market_sync` 跳过逻辑改动影响日更幂等：改后确认同日重跑仍幂等（不重复写 bar）。
- 批量 upsert 改造不得改变落库行数与字段值：改前后对同一 ticker 的 `financial_metrics` 行数做对比。
- 前端改动只碰列出的 hook/视图，不引入新依赖。

---

## 批次一：正确性修复（P0）

### Task 1: market_sync 日更跳过逻辑修复

**Files:**
- Modify: `backend/core/market_sync.py`（审计位置 :96-103，全表 `max(StockPrice.date)` 判断）
- Test: `backend/tests/test_market_sync.py`（若无则新建）

**Interfaces:**
- Produces: `_is_market_up_to_date(target_date)` 改为只看 A 股范围（ticker 以 6/0/3 开头且已存在的快照股），或直接对比快照首行日期——实现者二选一，以测试为准。

- [ ] **Step 1: grep 定位** `max(StockPrice.date)` 相关判断，确认审计行号
- [ ] **Step 2: 写失败测试**，两个用例：①非 A 股格式 ticker（如 `TESTUS`）有未来日期 bar 时，目标日的 A 股快照**仍会执行**（旧逻辑会跳过）；②**同一只 A 股票存在未来日期脏 bar（外部库灌入的脏数据，如 2099 年）时，其他票的正常日更不被跳过**——这是当年故障的真实根因路径，用例 1 无法覆盖
- [ ] **Step 3: 跑测试确认 FAIL**
- [ ] **Step 4: 实现修复**（A 股范围过滤需同时排除「A 股票自身的脏未来日期」——过滤条件为 `ticker A股格式 AND date <= today`）
- [ ] **Step 5: 跑测试 PASS + 同日重跑幂等断言（再执行一次不产生重复行）**
- [ ] **Step 6: Commit** `行情日更 :` `1 修最新日期判断被脏数据顶掉导致快照跳过`

### Task 2: fact_checks 审计意见补全 + 诉讼否定句检测

**Files:**
- Modify: `backend/screener/fact_checks.py`（审计位置 :50-82 审计意见分支、:94-105 诉讼关键词）
- Test: `backend/tests/test_fact_checks.py`

**Interfaces:**
- Produces: 审计意见识别**六类三态**——
  - 无保留且无强调事项段 → pass
  - **带强调事项段的无保留意见 / 持续经营重大不确定性 → insufficient（不是 pass 也不是 fail）**：这是退市前 1-2 年的高频前置信号（大量 ST 票先兆），干净票判定不能吞掉它；实现走现有 `insufficient` 语义 + note 标注关键词
  - 保留 / 否定 / 无法表示意见 → fail
  - 未提及 → not_found
- 诉讼否定检测新增 `_is_negated(text, match_pos)`：命中否定语（向前 ~20 字符内「未/无/不存在/没有」）时**该命中降级为 insufficient（存疑），不是静默跳过**——「文本自述没有」≠「确认没有」，期后事项/问询函打脸都靠这个区分兜住。

- [ ] **Step 1: grep 定位 `_LITIGATION_KEYWORDS` 与审计意见分支**
- [ ] **Step 2: 写失败测试**，六个用例：①「无法表示意见」→ fail；②「否定意见」→ fail；③「保留意见」→ fail（既有）；④「无保留意见，带强调事项段（持续经营）」→ insufficient 且 note 含关键词；⑤「报告期内未发生重大诉讼」→ 不 fail，判 insufficient；⑥「公司涉及重大诉讼」→ fail（否定检测不误伤）
- [ ] **Step 3: 跑测试确认 FAIL**
- [ ] **Step 4: 实现**（六类分类 + 否定降级 insufficient）
- [ ] **Step 5: 跑 `pytest tests/test_fact_checks.py -v` 全绿（18 既有用例不许破；既有用例若断言了旧的两类行为，属预期修正，改用例并注明）**
- [ ] **Step 6: Commit** `事实检查 :` `1 审计意见六类三态补强调事项与持续经营 2 诉讼否定句降存疑不再误杀`

### Task 3: Documents.vue 类型筛选失效修复 + api.ts 类型残留清理

**Files:**
- Modify: `frontend/src/views/Documents.vue:28`（`useDocuments(docType.value ...)` 非响应式）
- Modify: `frontend/src/stores/api.ts`（`ScreenerJudgement` 补 `verdict` 字段；`Company` 删 `target_price/reason/priority` 死字段）
- Verify: `cd frontend && npm run build`（vue-tsc 闸）

- [ ] **Step 1: 改 Documents.vue 为响应式传参**（`computed(() => docType.value === 'all' ? undefined : docType.value)`，hook 入参同步改收 ref/computed 或在 hook 内 unref——以 api.ts 现有模式为准）
- [ ] **Step 2: api.ts 类型清理**
- [ ] **Step 3: `npm run build` 绿 + 手测：切 docType 列表刷新**
- [ ] **Step 4: Commit** `前端 :` `1 文档类型筛选改响应式传参 2 api类型残留清理`

### Task 4: screening 坏规则值友好失败

**Files:**
- Modify: `backend/screener/screening.py:209` 附近（`float(rule["value"])`、`_OPS` KeyError）
- Test: `backend/tests/test_screening.py`（或最贴近的既有文件）

**Interfaces:**
- Produces: 非法 value/op 抛 `ScreeningError`（若模块已有专用异常则复用；没有则在 screening.py 定义 `class ScreeningError(Exception)`），消息含 ticker/preset/rule 原文，不再裸 ValueError/KeyError 冒成 500。

- [ ] **Step 1: grep 定位 float() 与 _OPS 取用点**
- [ ] **Step 2: 失败测试**：value="abc" 与 op="≤≠" 各断言抛 ScreeningError 且消息含规则内容
- [ ] **Step 3: FAIL → 实现 → PASS**
- [ ] **Step 4: Commit** `初筛 :` `1 非法规则值改友好报错不再裸抛`

---

## 批次二：静默失败可观测（P0）

### Task 5: 调度失败写 event_log + 状态暴露 last_result

**Files:**
- Modify: `backend/core/scheduler.py`（:41-43 run_job 吞异常；:137-152 get_scheduler_status；:102-115 add_job）
- Test: `backend/tests/test_scheduler.py`（若无则新建，复用 conftest）

**Interfaces:**
- Produces: ①run_job 异常路径调 `EventLogger.record`（复用 core/exceptions 现有事件写法）记 job 名+错误摘要；②模块级 `_last_results: dict[str, dict]` 记录每 job 的 last_run_at/status/duration/error，`get_scheduler_status` 透出；③`add_job` 加 `max_instances=1, coalesce=True`。

- [ ] **Step 1: grep 校准三处位置**
- [ ] **Step 2: 失败测试**：①job 抛异常后 event_log 有对应事件行；②status 响应含 last_result；③add_job 调用参数含 max_instances=1（inspect 断言）
- [ ] **Step 3: FAIL → 实现 → PASS**
- [ ] **Step 4: Commit** `调度 :` `1 任务失败落审计日志 2 状态接口透出上次运行结果 3 防任务并发重入`

### Task 6: 采集失败落 freshness error + akshare 执行器日志

**Files:**
- Modify: `backend/market/service/price_service.py`（:102-103,:146 except 分支）
- Modify: `backend/market/service/financial_service.py`（:104-106 except 分支；:38-40 financial_sync 单源失败）
- Modify: `backend/market/akshare_executor.py:75-76`（`except Exception: return None` 加日志）
- Test: `backend/tests/test_market.py` 追加

**Interfaces:**
- Consumes: 现有 `record_freshness(...)`（freshness_service）。
- Produces: 三个 except 分支都补 `record_freshness(status="error")` 或 logger.warning（akshare_executor 无 DB 会话，只加日志）；`_latest_report_date()` 调用移入 try 内隔离。

- [ ] **Step 1: grep 校准四处**
- [ ] **Step 2: 失败测试**：mock akshare 抛错 → freshness 该 (ticker, data_type) 行 status == "error"
- [ ] **Step 3: FAIL → 实现 → PASS**
- [ ] **Step 4: Commit** `行情采集 :` `1 抓取失败落错误新鲜度不再静默 2 akshare异常补日志`

### Task 7: 前端全局错误提示 + 定时失败弹提示

**Files:**
- Modify: `frontend/src/stores/api.ts`（useList/useGet 加统一 onError → ElMessage.error，带 hook 名；可环境变量/常量关掉避免刷屏——同一 query 5 分钟内只报一次）
- Modify: `frontend/src/views/Screener.vue`（已有 activeRun watch 附近：轮询发现新 failed run 时 ElMessage 一次）
- Verify: `npm run build`

- [ ] **Step 1: api.ts 统一 onError（含去重节流）**
- [ ] **Step 2: Screener.vue failed run 提示（比对已提示 run id 集合）**
- [ ] **Step 3: build 绿 + 手测：停掉后端刷新页面，能看到错误提示而非永远加载中**
- [ ] **Step 4: Commit** `前端 :` `1 接口错误统一弹提示 2 定时运行失败弹提醒`

---

## 批次三：性能（P1）

### Task 8: 全市场财务入库接批量 upsert

**Files:**
- Modify: `backend/screener/ingest.py`（:377,:412,:433,:466 四个循环改收集后调 `upsert_metrics_batch`，:563 已存在）

**Interfaces:**
- Consumes: `upsert_metrics_batch(db, rows)`（已存在，先读签名）。
- Produces: 四个 ingest_marketwide_* 落库行为不变（行数/字段一致），仅从逐行改批量。

- [ ] **Step 1: 读 `upsert_metrics_batch` 签名，确认四循环可整批替换**
- [ ] **Step 2: 改四处；跑相关既有测试**（test 里已有 batch 用例）
- [ ] **Step 3: 手工冒烟一次小范围补采（可选，若测试覆盖足够则跳过）**
- [ ] **Step 4: Commit** `财务补采 :` `1 全市场入库改批量upsert消除逐行往返`

### Task 9: GET /prices 同步抓取移后台 + 负缓存

**Files:**
- Modify: `backend/market/service/price_service.py`（:96-99）
- Modify: `backend/market/routes/price_routes.py`（:15-31）

**Interfaces:**
- Produces: 缓存 miss 时不再请求内抓取：返回 404 + 提示「后台补采中」，抓取经现有后台任务机制（core 里 spawn_bg 或等价物，先读现有用法）；无数据 ticker 记 24h 负缓存（模块级 dict 即可），期内直接 404 不起子进程。

- [ ] **Step 1: 读现有后台任务入口，确认 spawn_bg 用法**
- [ ] **Step 2: 失败测试**：miss → 不阻塞、触发后台任务；二次请求 24h 内不再起子进程
- [ ] **Step 3: FAIL → 实现 → PASS**
- [ ] **Step 4: Commit** `行情接口 :` `1 缓存未命中改后台补采不再阻塞请求 2 无数据票加负缓存`

### Task 10: 回测日线批量拉取

**Files:**
- Modify: `backend/screener/backtest_data.py`（:130-135 循环、:44 连接）

**Interfaces:**
- Produces: `_fetch_daily_sync` 支持 `symbols: list[str]`（SQL 已有 `IN` 支持），外层按 500 只一批、每批一个连接；断点续传语义不变（≥200 根跳过逻辑保持逐只判断）。

- [ ] **Step 1: 读现函数与 SQL**
- [ ] **Step 2: 失败测试**：mock 外部 MySQL，断言一批只建一次连接且 SQL 含 IN
- [ ] **Step 3: FAIL → 实现 → PASS**
- [ ] **Step 4: Commit** `回测 :` `1 日线拉取改批量查询复用连接`

### Task 11: company_id 批量解析

> 评审裁定：原「事实检查跨候选并行」砍掉——串行等待只发生在后台定时任务里无人等待，并发改造判定链路的排查成本配不上省 2 分钟。只保留零风险的批量解析。

**Files:**
- Modify: `backend/screener/service.py`（:552 _resolve_company_id 在候选循环内）

**Interfaces:**
- Produces: company_id 在候选循环外一次 `ticker IN (...)` 查询批量解析，循环内查 dict。

- [ ] **Step 1: grep 定位循环内 resolve 调用**
- [ ] **Step 2: 改批量 + 既有 screener_api 用例回归**
- [ ] **Step 3: Commit** `事实检查 :` `1 公司ID批量解析省逐只查询`

### Task 12: BM25 缓存 TTL 调优

> 评审裁定：原「pickle 落盘 + 后台线程重建」砍掉——单用户工具里十秒级重建只在每天首次查询发生，新机制复杂度配不上痛点。降级为一行配置改动。

**Files:**
- Modify: `backend/knowledge/service.py`（:366-437 TTL 常量）

**Interfaces:**
- Produces: BM25 语料缓存 TTL 从 5 分钟调到 30 分钟（若为常量则提升为 `KNOWLEDGE_BM25_TTL` 配置项，默认 1800，读 core/config.py 现有配置模式）。

- [ ] **Step 1: grep 定位 TTL**
- [ ] **Step 2: 改值/加配置项 + 相关既有测试回归**
- [ ] **Step 3: Commit** `知识检索 :` `1 BM25缓存TTL延长减少请求内重建频率`

---

## 批次四：运维加固（P1）

### Task 13: start-dev.cmd 修复 + compose 加固 + init 清理

**Files:**
- Modify: `start-dev.cmd`（backend 行加 `--reload`、`python` 改 `.venv\Scripts\python.exe`）
- Modify: `docker/docker-compose.yml`（每服务 `restart: unless-stopped` + json-file 日志 max-size 10m/max-file 3；qdrant `latest` 固定到当前实际版本）
- Modify: `docker/init.sql`（删 ai/research/portfolio 三 schema 创建）
- Delete: `docker/docker-compose.full.yml`（已腐烂，主路径文档同步一句）

- [ ] **Step 1: qdrant 实际运行版本确认（`docker exec` 查版本或 image digest），固定 tag**
- [ ] **Step 2: 三个文件改完；`docker compose config` 校验语法**
- [ ] **Step 3: start-dev.cmd 起一遍确认 uvicorn 带 --reload、venv python**
- [ ] **Step 4: Commit** `运维 :` `1 启动脚本补reload与venv 2 compose加重启策略与日志轮转 3 清理过时compose与init`

### Task 14: pg_dump 备份脚本 + 文档

**Files:**
- Create: `backend/tools/backup_db.ps1`（pg_dump postgres_data 卷 → `backups/` 保留最近 4 份）
- Modify: `USAGE.md` 备份一节（含恢复命令示例）

- [ ] **Step 1: 写脚本（容器内 pg_dump → 宿主机目录，日期命名，轮转）**
- [ ] **Step 2: 手跑一次验证产出可 gz 文件**
- [ ] **Step 3: USAGE.md 记录 + 建议用户自建 Windows 计划任务**
- [ ] **Step 4: Commit** `运维 :` `1 新增数据库备份脚本与说明`

---

## 批次五：死代码清理（P2）

### Task 15: 后端死代码 + 陈旧产物

**Files:**
- Delete: `backend/market/service/price_service.py` `fetch_yfinance`（:222-261）；yfinance 依赖从 pyproject 移除（先确认无他处引用）
- Delete: `backend/market/akshare_executor.py` `fetch_news_via_mcp_cloud` / `_parse_news_table_from_mcp`（:173-233）
- Modify: `backend/screener/service.py:607` 删 `knowledge_docs=None` 死参数 + report.py 对应分支
- Delete: `backend/tools/__pycache__/` 陈旧 .pyc
- Verify: 触碰文件 ruff + 相关 pytest + `npm run build` 不涉及

- [ ] **Step 1: grep 确认三处零调用（含 frontend、tools、archive）**
- [ ] **Step 2: 删除 + pyproject 移依赖 + `uv sync`/pip 同步**
- [ ] **Step 3: 回归（market + screener 关键文件 pytest）**
- [ ] **Step 4: Commit** `死代码清理 :` `1 删yfinance与云MCP新闻死链 2 删报告死参数 3 清陈旧pyc`

---

## 完成判据

- 全量 pytest：无新增失败（对照既定豁免清单）。
- `npm run build` 绿。
- 手测：Documents 筛选、行情错误提示、start-dev 启动。
- 每个任务独立提交（提交信息过目后落库），全程不 push。
