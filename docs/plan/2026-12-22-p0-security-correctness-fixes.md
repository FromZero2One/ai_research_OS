# P0 安全与正确性修复计划（2026-12-22）

来源：`docs/audit/2026-12-22-codebase-optimization-audit.md` 的 P0 项。范围限定为「明文凭据清理 + 后端 5 个正确性 bug + 前端 3 个交互 bug + 对应回归测试」，不顺手改 P1/P2。

## 决定

1. **HORIZONS 口径**：改为自然日 `{"1m": 30, "3m": 91, "6m": 182}`（用户已确认开始）。
2. **明文密码**：代码改占位符；**外部 MySQL 密码轮换由用户完成**；是否清理 git 历史（filter-repo）不在本次范围，另行确认。

## 任务拆解

### Task 1: 清除归档脚本明文凭据
- [x] 修改 `backend/tools/archive/demo_backtest_data.py:13`、`backend/tools/archive/diag_distinct_symbols.py:8`：密码/主机改为占位符。
- [x] 验证：`git grep "root1314pwd"` 无结果；`8.137.104.120` 仅剩文档/示例中的非密码说明。

### Task 2: 后台补采使用独立 session
- [x] 修改 `backend/market/service/price_service.py`：`_background_refill` 改为 `async with managed_session() as session:` 内新建 `PriceService(session).upsert_prices(...)`；失败路径也用独立 session 写 `record_freshness(..., status="error")`。
- [x] 测试 `backend/tests/test_market.py`：更新失败路径测试；新增成功路径测试断言落库用的是新 session 而非请求 session。
- [x] 验证：`pytest tests/test_market.py -q` → 12 passed。

### Task 3: 最新报告期按 `_PERIOD_RANK` 比较
- [x] 修改 `backend/screener/service.py:161` `_latest_financials`：key 改为 `(e.fiscal_year, _PERIOD_RANK.get(e.fiscal_period, 0))`。
- [x] 测试：`backend/tests/test_screener_ingest_service.py` 新增 `TestLatestFinancials`。
- [x] 验证：定向 pytest 通过（见 Task 8 汇总）。

### Task 4: 前瞻跟踪 HORIZONS 改自然日
- [x] 修改 `backend/screener/outcomes.py:19-23`：`1m=30, 3m=91, 6m=182`。
- [x] 测试 `backend/tests/test_outcomes.py`：断言 HORIZONS 值与 30 自然日窗口。
- [x] 验证：`pytest tests/test_outcomes.py -q` 通过。

### Task 5: 基准指数日期动态化
- [x] 修改 `backend/screener/backtest_data.py:696-697`：`start_date`/`end_date` 由 `start`/`end` 动态生成。
- [x] 测试 `backend/tests/test_screener_backtest_data.py`：补断言 `start_date='20240101'`、`end_date='20241231'` 且无 `20261231`。
- [x] 验证：定向 pytest 通过。

### Task 6: 快照字段白名单单一来源
- [x] 修改 `backend/screener/screening.py:89` 导出 `SNAPSHOT_FIELDS`（含 `float_market_cap`）；`backend/screener/service.py:77` 引用同一集合。
- [x] 测试 `backend/tests/test_screener_metric_coverage.py`：新增 `float_market_cap` 快照指标用例。
- [x] 验证：定向 pytest 通过。

### Task 7: 前端三处修复
- [x] `frontend/src/stores/api.ts`：错误信息优先取 `detail`，其次 `error`（字符串或 `.message`/JSON）。
- [x] `frontend/src/views/Screener.vue`：run 终态时 `refetchRuns()` 同时 `invalidateQueries` `['screener-latest-report']`、`['screener-report', run.id]`、`['screener-data-quality']`。
- [x] `frontend/src/views/Screener.vue`：失败 toast 首次加载只建立基线不弹窗，之后只提示新增 failed run。
- [x] 验证：`cd frontend && npm run build` 成功。

### Task 8: 汇总结算
- [x] 定向测试：`test_market / test_screener_metric_coverage / test_outcomes` 27 passed；另 `test_screener_ingest_service / test_screener_backtest_data / test_screener_screening` 已随批跑通（首轮唯一失败为测试桩参数，修复后 `test_market.py` 12 passed）。
- [x] 变更文件 ruff check + ruff format --check：10 个后端文件全部通过（归档脚本属历史归档，未强制格式化）。
- [x] 更新排查报告状态；汇报改动；未提交、未推送。

## 验证分层
- 代码：`backend` 定向 pytest + 前端 `npm run build` + ruff 改动文件。
- 文档/计划：通读检查。
