# 架构优化 P1-2（2026-12-25）：运行态持久化与重启恢复

> **For agentic workers:** 按任务逐项执行；每项完成即时勾选并运行对应验证。涉及新增表/迁移/行为变更的待确认项须先经用户拍板。提交按项目规范：先给用户过目提交信息，再本地 `git commit`（不推送；本轮累积提交，稍后由用户统一推送）。

**Goal:** 进程重启后不再丢失采集运行记录、不再遗留僵尸 `ScreenerRun`；采集运行落库可查、日志尾可恢复；关闭时后台任务/子进程被取消并落中断态。

**Architecture:** 新增 `core.collect_runs` 持久运行态（内存只做实时日志缓冲，DB 为权威记录）；`collect/runner.py` 写穿 DB 并在终态写 `core.event_log`；应用 lifespan 启动时收敛残留 `running` 采集运行与 `pending/screening` 选股运行，关闭时依次停调度 → 终止采集子进程并标记 `interrupted` → 取消并限时等待后台任务 → 将残留活跃选股运行标 `failed`。不改变选股/行情/财务业务逻辑与 API 字段形态（仅新增 `interrupted` 状态值）。

**Tech Stack:** FastAPI + SQLAlchemy/Alembic + APScheduler + pytest（后端）；Vue 3/TypeScript（仅状态类型与标签映射）；无新增第三方依赖。

**Spec:** `docs/plan/2026-12-25-p0-quality-gate-and-optimization.md` §5 P1-2（运行态持久化与重启恢复）；验收口径 ①–⑤。

## Global Constraints

- 不新增第三方依赖；不改选股/行情/财务业务规则与既有 API 字段名（只新增 `interrupted` 状态值）。
- 依赖只向上：`core/` 不 import 业务模块；选股恢复放 `screener/recovery.py`，采集恢复放 `collect/store.py`，`api/app.py` 作为组合根调用。
- 时间戳统一 UTC ISO-8601；DB 用 `DateTime(timezone=True)`；单用户无认证，不加 JWT。
- 新增表/迁移须经用户确认后执行（本计划 §1 待确认项）；`downgrade` 可逆；保持 Alembic 单 head。
- 禁止并发运行多个 pytest（共享 `airesearch_test`）；Windows 下 `PYTHONIOENCODING=utf-8`。
- 提交规范：主题 + 冒号 + 件事编号（非 Conventional Commits）；提交前先给用户过目；不推送；不提交密钥。

## Review Focus

1. **硬崩溃重启时 DB 残留 `running` 采集运行（子进程已死）**：启动应收敛为 `interrupted` 并写 event_log，不自动重跑旧任务（`test_collect_store` 的 recover 用例 + `test_lifecycle` 启动收敛用例）。
2. **`log_tail` 为空 / 超长 / 多行中文**：API detail 的 `output` 由 `log_tail.splitlines()` 恢复且长度受 `LOG_TAIL_MAX_CHARS` 限制（`test_collect_store` truncate + detail 用例）。
3. **关闭时 `job` 类型采集运行没有子进程**：同样要落 `interrupted` 与 event_log；`script` 型需杀树（`test_collect_shutdown` 同时覆盖 job 与 script）。
4. **取消与关闭并发 / 重复 finalize**：同一 run 只写一次终态与 event_log，状态不被覆盖（`test_collect_shutdown` 幂等断言）。
5. **后台任务在关闭限时内未退出**：`cancel_all(timeout)` 不得无限阻塞关闭，记 warning 并可继续关闭（`test_core` 慢任务超时用例）。
6. **同时存在 `pending` 与 `screening` 两条活跃选股 run**（部分唯一索引按 status 分键）：启动恢复需全部标 failed 并写两条 event_log（`test_screener_recovery` 已覆盖）。

**基线状态（2026-12-25，P1-1 收口后核实）：**
- `main` 分支，HEAD `1ab450d`，领先远端 9 个提交（未推送）；工作区干净。
- Alembic 单 head：`c4e8f2a1b9d3`（线性 51 版本）。
- 测试基线：全量 **589 passed, 2 skipped**；fast **280 passed, 2 skipped, 309 deselected**。
- 当前行为：`collect/runner.py` 运行记录/日志仅存内存（重启清空，无 DB）；`ScreenerRun` 残留 `pending/screening` 需手工 `tools/reset_stuck_runs.py --apply`；`core/background.py` 仅强引用任务，不跟踪取消；应用关闭不做恢复清理。

---

## 1. 待确认项（进入执行前请拍板）

1. **新表位置与结构**：新增 `core.collect_runs`（沿用现有 `core` schema，不新开 `ops` schema）；迁移 `e9a3c5d7b1f2`（`down_revision = c4e8f2a1b9d3`）建表：`run_id VARCHAR(64) PK`（uuid4().hex，沿用 API `id` 语义）、`task_id VARCHAR(64)`、`task_name VARCHAR(256)`、`kind VARCHAR(16)`、`status VARCHAR(16)`、`started_at/finished_at TIMESTAMPTZ`、`duration_ms INTEGER`、`exit_code INTEGER`、`error_message TEXT`、`log_tail TEXT`、`output_truncated BOOLEAN NOT NULL DEFAULT false` + `created_at/updated_at`（`TimestampMixin`）；索引 `(task_id, started_at)`、`(started_at)`、`(status)`。不新增 `screener_runs` 列。是否确认？（推荐：确认；只加表，`downgrade` 可逆）
2. **collect_runs 日志尾与保留**：`log_tail` 限最后 `_LOG_TAIL_MAX_CHARS = 8000` 字符（`output` 由 `log_tail.splitlines()` 恢复，`output_truncated` 保留现有「超过 400 行」语义）；`core.collect_runs` 行不自动清理（个人工具量小；后续如需再立项 prune 工具）。是否确认？（推荐：确认）
3. **新增状态 `interrupted`**：采集运行状态集合变为 `running/success/failed/cancelled/interrupted`；启动残留 `running` 与优雅关闭中断均写 `interrupted`（错误文案分别「服务重启中断」/「服务关闭中断」）。前端 `frontend/src/stores/api.ts` 的 `CollectRunStatus` 与 `frontend/src/views/Collect.vue` 的 STATUS 映射同步新增（标签「已中断」/`warning`）。是否确认？（推荐：确认）
4. **启动/关闭收敛语义（应用 lifespan）**：
   - 启动（DB 连接检查之后、调度器启动之前）：残留 `ScreenerRun.status IN ('pending','screening')` → `failed`（`error = error or "服务重启中断"`，`finished_at = UTC ISO`，写 `core.event_log` `screener.failed` payload `{"reason": "restart_recovery"}`）；残留 `core.collect_runs.status='running'` → `interrupted`（`error_message = "服务重启中断"`，写 `core.event_log` `collect.interrupted`）。启动恢复异常只 `logger.warning`，不阻断启动（DB 不通时 health 仍报 degraded）。
   - 关闭顺序：`stop_scheduler()` → `await collect.runner.shutdown()`（终止子进程并 finalize `interrupted`）→ `await background.cancel_all(timeout=5.0)`（取消并限时等待后台任务）→ `await fail_active_runs("服务关闭中断")`（残留 active 选股运行标 `failed` + event_log）→ close Redis cache → `engine.dispose()`。手工 `tools/reset_stuck_runs.py` 保留作兜底。是否确认？（推荐：确认）
5. **collect 写穿时机**：`start_task` 时插入 `running` 行；终态（`success/failed/cancelled/interrupted`）在同一短事务更新行并写 `core.event_log`（`collect.completed` / `collect.failed` / `collect.cancelled` / `collect.interrupted`）；运行中日志仅内存实时缓冲，不逐行写库，终态/关闭时写截断后的 `log_tail`；`GET /collect/tasks|runs|runs/{id}` 读 DB（detail 运行中合并内存 `output`，重启后从 `log_tail` 恢复）。是否确认？（推荐：确认）

---

## 2. 目标数据流与状态机（设计固化）

```text
collect.start_task(task_id)
  │ 校验 registry / manual / 已在运行（内存 active）
  ▼
insert core.collect_runs(status=running, started_at, log_tail="")
  ▼
background.spawn_bg(_execute(task, record_id))
  ├─ job    → core.scheduler.run_job
  └─ script → subprocess.Popen + reader thread 实时 output 缓冲（内存）
  ▼ 终态（_finalize 幂等，只执行一次）
update core.collect_runs(status, finished_at, duration_ms, exit_code, error_message,
                          log_tail=truncate(output), output_truncated)
+ insert core.event_log(collect.completed|collect.failed|collect.cancelled|collect.interrupted)

cancel_run(script) → _cancel_requested=True + taskkill → _execute 返回 cancelled → _finalize
runner.shutdown()  → _shutting_down=True + 终止所有子进程 → _finalize(interrupted)；
                     后续 background.cancel_all 取消 _execute 时 _finalized 幂等跳过

app lifespan startup:
  DB ping → recover_interrupted_runs()（ScreenerRun active → failed + event_log）
          → collect.runner.recover_interrupted_runs()（collect_runs running → interrupted + event_log）
          → register jobs + start scheduler

app lifespan shutdown:
  stop_scheduler → collect.runner.shutdown()
                 → background.cancel_all(timeout=5.0)
                 → fail_active_runs("服务关闭中断", 写 event_log)
                 → cache.close → engine.dispose
```

- 所有时间戳数据库用 `DateTime(timezone=True)`（UTC）；API/`screener_runs.started_at/finished_at` 维持 ISO-8601 字符串，不改变前端已消费字段名（`id/task_id/task_name/kind/status/started_at/finished_at/duration_ms/exit_code/error`，detail 加 `output/output_truncated`）。
- 采集运行 DB 写入失败：终态写失败只 `logger.warning`，内存记录仍可读；`start_task` 首次 insert 失败直接抛出（避免无记录的“幽灵运行”）。

---

## 3. 文件结构

| 文件 | 职责 |
|---|---|
| `backend/collect/models.py`（新建） | `CollectRun` ORM（schema `core`，表 `collect_runs`） |
| `backend/collect/store.py`（新建） | 运行记录 DB 读写、日志尾截断、终态事件、启动 stale 收敛 |
| `backend/collect/runner.py`（改） | 异步 API + DB 写穿 + 幂等 finalize + shutdown + 恢复入口；内存仅实时 output/进程句柄 |
| `backend/collect/routes.py`（改） | 路由改为 `await` runner 异步函数 |
| `backend/screener/recovery.py`（新建） | `fail_active_runs(reason)` / `recover_interrupted_runs()` |
| `backend/core/background.py`（改） | `active_count()` + `cancel_all(timeout)` |
| `backend/api/app.py`（改） | 注册模型、启动恢复、关闭顺序接线 |
| `backend/alembic/versions/e9a3c5d7b1f2_add_collect_runs.py`（新建） | `core.collect_runs` 建表迁移 |
| `backend/alembic/env.py` / `tests/conftest.py`（改） | 导入 `collect.models`、ALL_TABLES 加 `core.collect_runs`、测试期绑定 `collect.store.managed_session` 到测试库 |
| `frontend/src/stores/api.ts` / `frontend/src/views/Collect.vue`（改） | `CollectRunStatus` 增加 `interrupted` + 状态标签 |
| 测试 | `tests/test_collect_store.py`、`tests/test_collect_api.py`（改）、`tests/test_collect_shutdown.py`、`tests/test_screener_recovery.py`、`tests/test_lifecycle.py`、`tests/test_core.py`（补 background 用例） |
| 文档 | `docs/ARCHITECTURE.md`、`backend/README.md`、`USAGE.md`、`backend/tools/README.md`、`memory/ai-research-os-session.md`、本计划 |

---

## 4. 任务分解

### Task P1-2-A：`core.collect_runs` 表 + store 读写/日志尾/启动 stale 收敛

**Files:**
- Create: `backend/collect/models.py`
- Create: `backend/collect/store.py`
- Create: `backend/alembic/versions/e9a3c5d7b1f2_add_collect_runs.py`（`down_revision = "c4e8f2a1b9d3"`）
- Modify: `backend/alembic/env.py`、`backend/api/app.py`（仅模型 import）、`backend/tests/conftest.py`（`_ensure_test_db` import `collect.models`；ALL_TABLES 加 `"core.collect_runs"`；autouse fixture `_bind_collect_store_to_test_db` 将 `collect.store.managed_session` 绑定到 `test_async_engine`，同 `_isolate_ingest_log` 模式）
- Test: `backend/tests/test_collect_store.py`（DB 用例）

**Interfaces:**
- `CollectRun`（schema `core`，表 `collect_runs`，`TimestampMixin`，无 UUIDMixin）：
  - `run_id: str` PK `String(64)`；`task_id String(64) NOT NULL`；`task_name String(256) NOT NULL default ""`；`kind String(16) NOT NULL`；`status String(16) NOT NULL`；`started_at DateTime(timezone=True) NOT NULL`；`finished_at DateTime(timezone=True) NULL`；`duration_ms Integer NULL`；`exit_code Integer NULL`；`error_message Text NULL`；`log_tail Text NULL`；`output_truncated Boolean NOT NULL default False server_default="false"`
  - 索引：`ix_core_collect_runs_task_started (task_id, started_at)`、`ix_core_collect_runs_started_at (started_at)`、`ix_core_collect_runs_status (status)`
- `collect/store.py`：
  - `LOG_TAIL_MAX_CHARS = 8000`
  - `def truncate_log_tail(output: list[str], *, max_chars: int = LOG_TAIL_MAX_CHARS) -> str`（`"\n".join(output)` 取最后 `max_chars` 字符）
  - `async def insert_run(*, run_id: str, task_id: str, task_name: str, kind: str, started_at: datetime, status: str = "running") -> None`（`managed_session`；`log_tail=""`、`output_truncated=False`）
  - `async def finalize_run(*, run_id: str, task_id: str, kind: str, status: str, finished_at: datetime, duration_ms: int | None, exit_code: int | None, error_message: str | None, log_tail: str, output_truncated: bool) -> None`（同一 `managed_session` 更新行 + 写 `EventLogger`：`source="collect"`、`entity_type="collect_run"`、`entity_id=run_id`、`event_type` 映射 `success→collect.completed / failed→collect.failed / cancelled→collect.cancelled / interrupted→collect.interrupted`、payload `{run_id, task_id, kind, status, exit_code, duration_ms}`）
  - `async def list_run_summaries(limit: int = 20) -> list[dict]`（按 `started_at DESC`；返回 API 键：`id, task_id, task_name, kind, status, started_at, finished_at, duration_ms, exit_code, error`，时间为 ISO 串，无 `output`）
  - `async def latest_run_by_task() -> dict[str, dict]`（每个 task_id 最近一条 summary，无 output）
  - `async def get_run_detail(run_id: str) -> dict | None`（summary + `output: list[str]`（`(log_tail or "").splitlines()`）+ `output_truncated`）
  - `async def recover_stale_running(reason: str = "服务重启中断", *, session: AsyncSession | None = None) -> list[str]`（`status='running'` → `interrupted`、`finished_at=now UTC`、`error_message=reason`、`log_tail` 保留；每条写 `collect.interrupted` event；不传 session 用 `managed_session` 自动提交，传入时不提交由调用方处理；返回 run_id 列表）

- [x] **Step 1（TDD RED）** 新建 `tests/test_collect_store.py`：`truncate_log_tail` 限长与保留尾部；`insert_run`+`finalize_run` 写行与 `collect.completed` event_log（字段齐全、时间 UTC）；`list_run_summaries` 排序/limit；`latest_run_by_task` 只取最新；`get_run_detail` 从 `log_tail` 恢复 `output`、`output_truncated`；`recover_stale_running` 仅把 `running` 改 `interrupted` 并写 event_log、终态行不动；未传 session 自动提交。跑定向 pytest 确认 RED（模块/模型不存在）。
- [x] **Step 2** 实现 `collect/models.py`、`collect/store.py`，并在 `alembic/env.py` / `api/app.py` / `tests/conftest.py` 注册模型与测试绑定。
- [x] **Step 3** 新增迁移 `e9a3c5d7b1f2_add_collect_runs.py`（`op.create_table("collect_runs", ..., schema="core")` + 3 个索引；`downgrade` 反向 drop index/drop table）；`cd backend && PYTHONPATH=. alembic upgrade head` → `alembic heads` 单 head `e9a3c5d7b1f2`。
- [x] **Step 4** 跑定向 pytest `tests/test_collect_store.py` 至 GREEN；改动文件 ruff check/format。

**估计：** 0.5 天。**风险：** 测试库 `create_all` 会建 `core.collect_runs`（模型已注册）；`managed_session` 测试绑定须覆盖所有 runner/store 写路径，防止测试写开发库。

---

### Task P1-2-B：collect runner 持久化写穿 + 异步 API + shutdown + 前端 `interrupted`

**Files:**
- Modify: `backend/collect/runner.py`
- Modify: `backend/collect/routes.py`
- Modify: `frontend/src/stores/api.ts`、`frontend/src/views/Collect.vue`
- Test: `backend/tests/test_collect_api.py`（改为 async/DB 断言）、`backend/tests/test_collect_shutdown.py`（新建）

**Interfaces:**
- `collect/runner.py`（公开函数全部改 async；`reset_state()` 仍同步清内存）：
  - `async def start_task(task_id: str) -> dict`（校验 registry/manual/active → `store.insert_run` → 注册内存记录 → `background.spawn_bg(_execute(...))` → 返回 `_public(record)`）
  - `async def list_tasks() -> list[dict]`（DB `latest_run_by_task` 提供 `latest_run`，`running = latest.status == "running"`，其余字段原样）
  - `async def list_runs(limit: int = 20) -> list[dict]`（`store.list_run_summaries`）
  - `async def get_run(run_id: str) -> dict | None`（内存命中返回实时 `_public(record)` 含 output；否则 `store.get_run_detail`）
  - `async def cancel_run(run_id: str) -> dict`（内存无记录→查 store：不存在 `KeyError`、存在 `RuntimeError("该运行已结束，无需取消")`；job 不可中断保持原错误；script 置 `_cancel_requested` + 线程 kill 树，返回当前 public 记录）
  - `async def shutdown(reason: str = "服务关闭中断") -> int`（置 `_shutting_down=True`；对每个 `running` 内存记录：置 cancel_requested、`await asyncio.to_thread(_kill_tree, proc)`（若有）、`await _finalize(record, "interrupted", None, reason)`；清 `_procs`；返回中断个数）
  - `async def recover_interrupted_runs() -> list[str]`（委托 `store.recover_stale_running()`）
  - 内部 `_finalize(record, status, exit_code, error)` 幂等（`record["_finalized"]` 标记；计算 `duration_ms`/`finished_at`；`store.truncate_log_tail(record["output"])`；调 `store.finalize_run`，DB 失败仅 warning；清理 `_active_by_task`）；`_execute` 的 `finally` 仅在未 finalize 时调用它；`CancelledError` 时 `status = "interrupted" if _shutting_down else "cancelled"`。
- `collect/routes.py`：`tasks = await runner.list_tasks()`、`runs = await runner.list_runs(limit)`、`run = await runner.get_run(run_id)`、`return await runner.start_task(task_id)`、`return await runner.cancel_run(run_id)`（响应字段不变）。
- 前端：`CollectRunStatus = 'running' | 'success' | 'failed' | 'cancelled' | 'interrupted'`；`Collect.vue` STATUS 加 `interrupted: { label: '已中断', type: 'warning' }`。

- [x] **Step 1（TDD RED）** 更新/新建测试：
  - `test_collect_api.py`：`_reset_runner(clean_tables)` 清内存+DB；所有 runner 调用 `await`；脚本/任务生命周期断言 DB `CollectRun` 行终态 + `log_tail` 含输出 + `EventLog` `collect.completed/collect.failed`；`list_tasks/list_runs` 从 DB 读取；`get_run` 内存输出与 DB detail 一致；`cancel_run` 取消运行中脚本后终态 `cancelled` + `collect.cancelled` event；job 不可取消保留 409 语义。
  - `test_collect_shutdown.py`：启动 `sleep` 脚本并等其运行 → `await runner.shutdown()` → 返回 1、记录 `interrupted` + `log_tail` 落库 + `collect.interrupted` event、子进程 `proc.poll() is not None`、`_procs` 清空；另造一条运行中的 `job` 内存记录（无子进程）→ shutdown 同样 finalize `interrupted`；再次调用 `_finalize`/后续 `_execute` 取消不重复写 event（幂等），event_log 仅 1 条/run。
  - 跑定向 pytest 确认 RED（runner 仍同步/无 DB）。
- [x] **Step 2** 实现 runner 异步化 + 写穿 + 幂等 finalize + shutdown；改 routes await；改前端两处类型/映射。
- [x] **Step 3** 跑定向 pytest `tests/test_collect_store.py tests/test_collect_api.py tests/test_collect_shutdown.py` 至 GREEN；`cd frontend && npm run build` 通过；改动文件 ruff check/format。

**估计：** 0.75 天。**风险：** 现有测试大量同步调用 runner；逐条改 `await`。Windows 子进程终止沿用 `_kill_tree`（taskkill /F /T）避免进程残留；cancel 线程与 shutdown 不双杀（`proc.poll()` 判空）。

---

### Task P1-2-C：选股僵尸 run 收敛（`screener/recovery.py`）

**Files:**
- Create: `backend/screener/recovery.py`
- Test: `backend/tests/test_screener_recovery.py`（新建，DB 用例）

**Interfaces:**
- `screener/recovery.py`：
  - `async def fail_active_runs(reason: str, *, session: AsyncSession | None = None) -> list[str]`：查 `ScreenerRun.status IN ("pending", "screening")`；逐条 `status="failed"`、`error = run.error or reason`、`finished_at = datetime.now(UTC).isoformat()`；写 `EventLogger`（`source="screener"`、`event_type="screener.failed"`、`entity_type="screener_run"`、`entity_id=str(run.id)`、`summary=f"服务中断：{reason}"`、`payload={"reason": reason, "run_id": str(run.id)}`）；返回 run_id 字符串列表。`session is None` 时用 `managed_session` 自动提交；传入 session 时不提交。
  - `async def recover_interrupted_runs(*, session: AsyncSession | None = None) -> list[str]`：`return await fail_active_runs("服务重启中断", session=session)`。

- [x] **Step 1（TDD RED）** 写 `tests/test_screener_recovery.py`：预置 `pending` 与 `screening` 各一条（唯一索引允许 pending+screening 各一）→ `recover_interrupted_runs(session=test_session)` → 两条均 `failed`、`error` 含「服务重启中断」、`finished_at` 非空、`core.event_log` 两条 `screener.failed`；`completed` run 不受影响；随后插入新的 `pending` run 成功（证明部分唯一索引已释放）。跑测试确认 RED（模块不存在）。
- [x] **Step 2** 实现 `screener/recovery.py` 至 GREEN；定向 pytest `tests/test_screener_recovery.py` + 改动文件 ruff。

**估计：** 0.25 天。**风险：** 仅匹配 `pending/screening`（`judging` 已退役且索引谓词不再含）；不触碰 `completed/failed` 历史运行。

---

### Task P1-2-D：`core.background` 取消 + app lifespan 启动恢复/关闭顺序接线

**Files:**
- Modify: `backend/core/background.py`
- Modify: `backend/api/app.py`
- Test: `backend/tests/test_core.py`（补 background 用例）、`backend/tests/test_lifecycle.py`（新建）

**Interfaces:**
- `core/background.py`：
  - `def active_count() -> int`（`len(_BG_TASKS)`）
  - `async def cancel_all(timeout: float = 5.0) -> int`：快照 `_BG_TASKS`，逐个 `cancel()`；`await asyncio.wait(tasks, timeout=timeout)`；移除已 done 任务，对仍未完成者 `logger.warning` 并保留/清理？约定：返回已发出取消的任务数；超时未退出的任务记 warning 并 discard（不无限阻塞关闭）。
  - `spawn_bg(coro)` 保持签名（返回 Task 可选，不影响现有 monkeypatch noop）。
- `api/app.py`：
  - 顶部模型注册加 `import collect.models  # noqa: F401`。
  - startup（DB `SELECT 1` 之后、模型/scheduler 之前）：
    ```python
    try:
        from collect import runner as collect_runner
        from screener.recovery import recover_interrupted_runs
        await recover_interrupted_runs()
        await collect_runner.recover_interrupted_runs()
    except Exception as e:
        logger.warning("启动恢复失败（不阻断启动）: %s", e)
    ```
  - shutdown（`stop_scheduler()` 之后、cache.close/engine.dispose 之前）：
    ```python
    from collect import runner as collect_runner
    from core import background
    from screener.recovery import fail_active_runs
    try:
        await collect_runner.shutdown()
    except Exception as e: logger.warning(...)
    try:
        await background.cancel_all(timeout=5.0)
    except Exception as e: logger.warning(...)
    try:
        await fail_active_runs("服务关闭中断")
    except Exception as e: logger.warning(...)
    ```
  - 顺序：stop_scheduler → collect shutdown → background cancel_all → fail_active_runs → cache close → engine.dispose。

- [x] **Step 1（TDD RED）** 写测试：
  - `test_core.py`：`background.spawn_bg` 长任务后 `active_count()==1` → `await cancel_all(timeout=1.0)` → 任务 cancelled、`active_count()==0`；自然完成的任务不影响 cancel_all；慢任务在短 `timeout` 下 `cancel_all` 仍能及时返回并告警、不挂起；`spawn_bg` 异常任务仍被 done callback 取出不炸循环（现有行为回归）。
  - `tests/test_lifecycle.py`：
    - 启动收敛（验收①/④ 自动化）：用 `clean_tables` + 测试库预置 `ScreenerRun(status="pending")` 与 `CollectRun(status="running")`；把 `screener.recovery.managed_session` 与 `collect.store.managed_session` monkeypatch 到测试库 session 工厂；`with TestClient(create_app())` 触发 lifespan → 查询确认 ScreenerRun `failed` + error 含「服务重启中断」+ `screener.failed` event、CollectRun `interrupted` + `collect.interrupted` event；新插入 active ScreenerRun 成功（索引释放）；退出 lifespan 无异常。
    - 关闭清理（验收③ 接线）：在 TestClient 内插入/保留一条 active ScreenerRun（不在 startup 前，避免被启动恢复）并 spawn 一个长后台任务（用真实 `asyncio.create_task` 走 `background._BG_TASKS` 或直接 monkeypatch）→ 退出 `with TestClient(...)` 触发 shutdown → 该 ScreenerRun 变 `failed` + error 含「服务关闭中断」+ event；后台任务被取消（gather 返回 cancelled / 标志位）；`collect.runner.shutdown` 被调用（可 patch 计数断言调用顺序或直接验证其效果）。
    - 手工冒烟步骤（验收④）：实现后执行脚本化冒烟（测试库 + 真实 lifespan 重复进入/退出）并在计划记录；可选本地 uvicorn 起停一次检查 `/health`。
- [x] **Step 2** 实现 `core/background.py` 与 `api/app.py` 接线至 GREEN。
- [x] **Step 3** 定向 pytest `tests/test_core.py tests/test_lifecycle.py tests/test_screener_recovery.py tests/test_collect_api.py`；改动文件 ruff check/format。

**估计：** 0.5 天。**风险：** TestClient lifespan 启动会注册 scheduler（`SCHEDULER_ENABLED=true` 默认）并打开 Redis cache；测试需沿用现有 client 模式（已可跑）或 `monkeypatch.setattr(settings, "SCHEDULER_ENABLED", False)` 降噪；Redis 关闭异常已 warning 兜底。关闭时 `fail_active_runs` 在测试库执行需 patch `screener.recovery.managed_session` 到测试库，避免写开发库。

---

### Task P1-2-E：文档同步、全量验收与收口

**Files:**
- Modify: `docs/ARCHITECTURE.md`（schema `core` 表补 `collect_runs`；lifespan 启动恢复/关闭顺序；`background.cancel_all`；迁移 head `e9a3c5d7b1f2` 52 版本；测试基线）
- Modify: `backend/README.md`（`collect_runs` 表、runner 写穿/日志尾、启动收敛、关闭顺序、`reset_stuck_runs.py` 保留兜底、测试基线）
- Modify: `USAGE.md`（数据采集页 `已中断` 状态说明；启动自动收敛僵尸 run、不再需要手工复位；故障排查）
- Modify: `backend/tools/README.md`（`reset_stuck_runs.py` 标注「启动已自动收敛，脚本保留兜底」）
- Modify: `memory/ai-research-os-session.md`（P1-2 完成、迁移 head、基线、下一步 P1-3）
- Modify: 本计划（勾选 + 执行记录）

- [x] **Step 1: 验收 ①（启动收敛）** `tests/test_lifecycle.py` 启动收敛用例通过；`tests/test_screener_recovery.py` 覆盖 active→failed + 索引释放 + event_log。
- [x] **Step 2: 验收 ②（collect 持久化与日志尾）** `tests/test_collect_store.py` + `tests/test_collect_api.py` 覆盖 insert/finalize/list/latest/detail/log_tail/event_log。
- [x] **Step 3: 验收 ③（关闭取消与中断态）** `tests/test_core.py` + `tests/test_collect_shutdown.py` + `tests/test_lifecycle.py` 关闭用例通过。
- [x] **Step 4: 验收 ④（手工冒烟）** 测试库脚本化模拟重启：预置 active ScreenerRun/CollectRun → 进入/退出 `TestClient(create_app())` → 查表确认收敛与索引释放，记录到执行记录。
- [ ] **Step 5: 验收 ⑤（质量闸门）** `powershell -NoProfile -File backend\tools\run_quality_gate.ps1 -Mode fast -BaseRef 1ab450d` 通过；最终 `-Mode full -BaseRef 1ab450d` 全量 pytest + 前端 build 通过；改动文件 ruff check/format；`alembic heads` 单 head `e9a3c5d7b1f2`；`git diff --check`。
- [x] **Step 6: 收口** 按主题拟提交信息（`采集运行持久化` / `启动收敛与优雅关闭` / `文档与验收`）给用户过目后本地提交，**不推送**；更新 memory 下一步 → P1-3。

**估计：** 0.5 天 + 闸门机时。

---

## 5. 执行顺序与依赖

```
Task A（collect_runs 表+store）→ Task B（runner 写穿+shutdown+前端 interrupted）→ Task C（screener recovery）→ Task D（background 取消+lifespan 接线）→ Task E（文档+验收）
```

- 串行原因：A/B 共享 `collect/*` 与 conftest 测试绑定；C/D 共享 `api/app.py` 与测试库 fixture；D 依赖 B 的 shutdown 与 C 的 fail_active_runs。禁止并发 pytest（共享 `airesearch_test`）。
- 迁移链：`c4e8f2a1b9d3` → `e9a3c5d7b1f2`，保持单 head。

## 6. 风险与回退

| 风险 | 影响 | 缓解 / 回退 |
|---|---|---|
| runner 由同步改异步，现有测试/调用方断裂 | 测试失败 / 路由未 await | 全仓 grep `runner.`（仅 routes + test_collect_api）；契约与路由一起改；现有响应字段保持不变 |
| 测试直接调用 runner 写生产 engine | 污染开发库 | conftest autouse 把 `collect.store.managed_session` 绑到测试 engine（同 ingest_log）；test_collect_api autouse 依赖 `clean_tables` |
| 子进程关闭未杀干净（Windows） | 残留 Python 进程 | 沿用 `_kill_tree`（taskkill /F /T）经 `asyncio.to_thread`；shutdown 后断言 `proc.poll() is not None` |
| 关闭顺序不当覆盖状态/重复 event_log | 状态抖动/重复审计 | `_finalize` 幂等标记 `_finalized`；先 runner.shutdown finalize 再 cancel_all；event_log 只由 finalize / recovery 各写一次 |
| 启动恢复写开发库 / 阻断启动 | 数据误改 / 服务起不来 | 恢复异常 try/except warning；测试 patch recovery 的 managed_session 到测试库 |
| 前端未识别 `interrupted` | 页面显示原始字符串 | api.ts 类型 + Collect.vue STATUS 映射同步；`npm run build` 闸门 |
| 迁移与现有 `core` schema 冲突 | 迁移失败 | 全新表名 `collect_runs`；`downgrade` 可逆；升级前确认 `alembic heads` 单 head |

## 7. 验收标准（P1-2 出口，对应 P0 计划 §5）

- [x] ① 启动收敛：预置 active `ScreenerRun` → 启动 app/恢复函数 → `failed` + 活跃索引释放 + `event_log`（`tests/test_lifecycle.py` / `tests/test_screener_recovery.py`）。
- [x] ② collect 运行持久化与日志尾：`core.collect_runs` 行/终态/`log_tail`/detail 恢复 + `event_log`（`tests/test_collect_store.py` / `tests/test_collect_api.py`）。
- [x] ③ 优雅关闭：后台任务被取消限时等待；collect 子进程终止并落 `interrupted`；残留 active 选股 run 落 `failed`（`tests/test_core.py` / `tests/test_collect_shutdown.py` / `tests/test_lifecycle.py`）。
- [x] ④ 手工冒烟：模拟重启收敛与索引释放通过并记录。
- [ ] ⑤ 全量闸门：fast/full 通过、前端 build 通过、`alembic heads` 单 head、`git diff --check`；新表/迁移经用户确认；提交按主题过目后本地提交不推送。

## 8. 执行记录

| 日期 | Task | 结果 / 证据 |
|---|---|---|

| 2026-12-25 | Task A（collect_runs 表+store） | 迁移 `e9a3c5d7b1f2` 已升 dev 库（单 head）；`tests/test_collect_store.py` 8 passed；改动文件 ruff 通过 |
| 2026-12-25 | Task B（runner 写穿+异步 API+shutdown+前端 interrupted） | 定向 pytest 18 passed（`test_collect_store`/`test_collect_api`/`test_collect_shutdown`）；前端 `npm run build` EXIT=0（43.79s）；改动文件 ruff 通过 |
| 2026-12-25 | Task C（选股僵尸 run 收敛） | `screener/recovery.py` + `tests/test_screener_recovery.py` 2 passed；改动文件 ruff 通过 |
| 2026-12-25 | Task D（background 取消 + lifespan 接线） | `test_core` + `test_lifecycle` + `test_screener_recovery` 20 passed；`test_collect_store` + `test_collect_api` + `test_collect_shutdown` 18 passed；改动文件 ruff 通过 |
| 2026-12-25 | Task E 验收①–④ | ① `tests/test_lifecycle.py` 启动收敛 + `tests/test_screener_recovery.py`（active→failed + 索引释放 + event_log）；② `tests/test_collect_store.py` + `tests/test_collect_api.py`（insert/finalize/list/latest/detail/log_tail/event_log）；③ `tests/test_core.py`（cancel_all 正常/超时/空）+ `tests/test_collect_shutdown.py`（脚本/任务子进程+job 中断幂等）+ lifespan 关闭；④ 手工冒烟（测试库 + 真实 `TestClient(create_app())`）：预置 pending ScreenerRun + running CollectRun → 启动后分别 `failed / 服务重启中断` 与 `interrupted / 服务重启中断`，event_log 两条（`screener.failed`/`collect.interrupted`），新 pending 插入成功（索引释放） |
| 2026-12-25 | Task E 验收⑤（进行中） | `-Mode fast -BaseRef 1ab450d` EXIT=0（ruff 16 文件 PASS；pytest 280 passed, 2 skipped, 328 deselected，14.85s；frontend npm run build PASS 19.16s）；full 全量闸门后台运行中（用户指示先提交推送，结果待补记）；`alembic heads` 单 head `e9a3c5d7b1f2`；`git diff --check` 通过 |

## 9. 相关文档

- P0 总路线与 P1 范围：`docs/plan/2026-12-25-p0-quality-gate-and-optimization.md` §5
- P1-1 计划：`docs/plan/2026-12-25-p1-1-data-source-decoupling.md`
- 架构总览：`docs/ARCHITECTURE.md`
- 当前进度快照：`memory/ai-research-os-session.md`
