# 全仓可优化项排查报告（2026-12-22）

只读排查，未改动任何代码。对照当前现状：后端业务模块 `market`、`screener` + 基础设施 `core`、`api`；前端 3 个页面（`/screener`、`/market`、`/system`）；零 LLM、零 embedding、零向量库。

**核实方式**：5 个并行只读审查（后端基础设施、screener、market/采数、前端、运维/文档）+ 主会话抽查复核；标 ✅ 的已由主会话直接读代码/查库确认。

---

## P0 — 安全与正确性，建议优先处理

> 2026-12-22 更新：除「外部 MySQL 密码轮换」需用户操作外，以下 9 项均已在工作区修复并加回归测试，详见 `docs/plan/2026-12-22-p0-security-correctness-fixes.md`。

| # | 问题 | 证据 | 影响 / 建议 |
|---|------|------|------|
| 1 ✅ | **git 中残留明文外部 MySQL 密码** | `backend/tools/archive/demo_backtest_data.py:13`、`backend/tools/archive/diag_distinct_symbols.py:8`：`root:root1314pwd@8.137.104.120:3306` | 凭据已进入 git 历史，归档不等于删除。**先轮换该 MySQL 密码**；两处改占位符。是否用 filter-repo 清历史由你决定 |
| 2 ✅ | **后台补采复用已关闭的请求级 Session** | `backend/market/service/price_service.py:117` `spawn_bg(self._background_refill(...))`，内部 `:134 record_freshness(self.session, ...)` / `:125 upsert_prices`；`backend/core/database.py:50-58` 请求结束即 commit+close | 后台协程拿到的是响应返回后已关闭/被回收的 session，补采写库可能失败或竞态。改为 `async with managed_session() as s:` 新建独立 session |
| 3 ✅ | **事实检查取「最新报告期」按字符串比较** | `backend/screener/service.py:161-162` `key = (e.fiscal_year, e.fiscal_period)`，`key > best[...]` | 字典序 `Semi > Q4 > Annual > Q3`，多期并存时现金覆盖/红旗检查可能用旧期或半年度数。改用 `_PERIOD_RANK`（现有 4 处重复定义建议合并到一处） |
| 4 ✅ | **前瞻跟踪 HORIZONS 交易日数当自然日** | `backend/screener/outcomes.py:19-23` `1m=21, 3m=63, 6m=126`；`:51` `buy_date + timedelta(days=horizon_days)`；`:162` 到期判断同 | 1/3/6 个月实际只有约 3 周/2 月/4 月，命中率口径失真。改为自然日 30/91/182 或按交易日历取第 N 个交易日 |
| 5 ✅ | **基准指数拉取硬编码截止 `20261231`** | `backend/screener/backtest_data.py:696-697` `start_date='20100101', end_date='20261231'` | 2027 年起回测/跟踪基准静默截断在 2026 末。改为按调用参数/today 动态生成 |
| 6 ✅ | **`float_market_cap` 快照字段两处白名单不一致** | `backend/screener/screening.py:89` 含 `float_market_cap`；`backend/screener/service.py:77` `_SNAPSHOT_METRICS` 仅 3 字段 | 预设若引用 `float_market_cap`，`metrics_without_any_data` 判「无任何数据」直接失败。共享同一常量 |
| 7 ✅ | **前端拿不到后端错误信息** | `frontend/src/stores/api.ts:45` 只读 `errorBody.detail`；后端 `screener/routes/runs.py:157,160,278` 返回 `{"error": ...}` | 409「已有筛选进行中」/422 等只显示 `API error: 409`。改为 `detail ?? error` |
| 8 ✅ | **新运行完成后报告不刷新** | `frontend/src/views/Screener.vue:60` 只 `refetchRuns()`；`api.ts:194` 报告/数据质量 key 未失效 | 完成筛选后报告区仍是旧报告/暂无报告。完成时一并 invalidate `['screener-latest-report']`、`['screener-report', id]`、`['screener-data-quality']` |
| 9 ✅ | **打开首页被历史失败运行刷屏** | `frontend/src/views/Screener.vue:44-52` `watch(..., { immediate: true })` 遍历全部 failed | 历史有 N 条失败就弹 N 个 toast。首次加载不提示，只提示新增失败 |

---

## P1 — 数据质量、性能与工程一致性

### 数据库 / 数据质量
- ✅ **`market.stock_prices` 缺少 `(date)` 单列索引**：库里只有 `pkey` 与 `uq(ticker,date)`；`core/market_sync.py:60-65/197-215/259-265`、`screener/backtest_data.py:408-423`、`/data-quality`（`screener/routes/runs.py:112-121`）按 `date` 过滤/聚合会扫 1300 万行。建议迁移加 `(date)` 索引，并把 `ticker ~ '^[603]'` 改成可走索引的前缀条件。
- **两套价格口径混写同一张表**：`market/service/price_service.py:65-82,238` 用 `ak.stock_zh_a_hist_tx`（不复权、无 `adjusted_close`/`outstanding_share`，`amount` 当 `volume`），`POST /market/prices/{ticker}/ingest` 与 `tools/ingest_main_board_batch.py` 都走它；主口径是新浪 + hfq 因子（`screener/backtest_data.py:361-364`）。建议统一到新浪链路或至少补齐复权字段/显式 timeout。
- ✅ **`financial_metrics` / `data_freshness` 无唯一约束**：`market/models.py:109-111,137-140`；`repositories.py:148-175` 靠先查后插，并发/重复会重复行；建议加 `UNIQUE (ticker, fiscal_year, fiscal_period, metric_name)`、`UNIQUE (ticker, data_type)` 并配 `ON CONFLICT`。
- `FinancialRepository.get_for_ticker` 期间排序按字符串（`repositories.py:91-94` `fiscal_period.asc()`，`Annual < Q1`）；建议 `CASE` 或存排序键。
- `FinancialMetricEntry` DTO 丢 `announcement_date`/`metric_unit`，`PriceEntry` 丢 `outstanding_share`（`market/domain.py:107-128,60-70`）；`FreshnessEntry.from_model` 引用不存在的 `last_fetched_at`（应为 `checked_at`，`domain.py:156`）。
- 日更快照 OHLCV 未统一 `_as_float`、无 `raise_for_status()`、无最小行数校验、`on_conflict_do_nothing` 同日重跑无法纠错（`core/market_sync.py:88-131,282-292`）；且日更不写 `DataFreshness`，默认调度是选股 16:30 早于日更 18:00（`core/config.py:58-60`）。
- 新鲜度看板默认 `limit=100/1000` 截断（远超实际 5000+ 票）、空集合 `all_fresh=True`、`status` 过滤的是库内 ok/error 而非响应里的 health（`freshness_service.py:98,107,137`、`freshness_routes.py:20-30`）。
- ✅ **两套 akshare 子进程执行器不一致**：`market/akshare_executor.py:42-81`（不剥代理、返回 None）vs `screener/ingest.py:28-51`（剥代理、强制 IPv4、rc≠0 抛错）；建议统一。
- 采集失败静默成功路径丢 freshness error（`akshare_executor.py:71-81` + `financial_service.py:158-162`）；财务接口在 HTTP 请求内同步起子进程最长 60s（`financial_service.py:99-103,157-158`），与价格改后台补采不一致。
- `upsert_metrics_batch` 实为逐票逐期 DELETE + ORM add_all（`screener/ingest.py:942-954`，全市场 ~5000 次/期）；`backtest_data.py:535-547,595-610` 按报告期循环全表查且 `financial_metrics` 无 `(fiscal_year, fiscal_period)` 索引。

### screener 逻辑/性能
- ✅ **非 union 模式报告退化**：`service.py:635-650` 非 union 候选无 `presets/hits`，`report.py:80-82` `_preset_mode` 判 False → 走旧文本匹配，命中预设/标准吻合度落空。
- ✅ **触发并发竞态**：`trigger_run` 先查 active 再 add/flush（`service.py:418-424,482-483`），并发时唯一索引抛 `IntegrityError` → 500；应捕获并转 409。
- ✅ **`pool` 参数无校验**（`routes/runs.py:27`、`service.py:431-437`）：拼错静默 0 候选 completed；建议 `Literal`/白名单 422。
- 实时最新报告期按 `today-45天` 推断（`screener/ingest.py:571-579`），与回测法定披露截止日口径（`backtest.py:19-24`）不一致。
- TTM `values.get((year-1,"Q4")) or values.get((year-1,"Annual"))` 吞掉 0.0（`valuation.py:119`）。
- `_percentile` 用 `bisect_left/(n-1)`，并列值偏低（`industry_ranking.py:43`）；`industry_score` 默认值三处不一致且 `or 0.5` 吞 0.0。
- 热路径重复计算：行业分位全池算派生指标、`_rule_value` 每条规则每票重算、compose union 每预设再全池筛选（`industry_ranking.py:22-24`、`screening.py:198-202`、`compose.py:104-112`、`service.py:592,613,642`）→ 建议每票每轮预算一次指标字典。
- 报告「标准吻合度」遗漏 insufficient（`report.py:317`）。
- ✅ **三套金融预设 evidence 都写「5年超额 +11.45%」**（`seeds.py:530,573,589`），与口径修正后回测结论不符（`docs/plan/2026-12-14-backtest-validity-probe.md`），会误导报告。
- 入口细节：`/runs` 固定 50 无分页、`get_run` 返回绝对 `report_path`、`presets.py:36` `include_inactive` 默认 True 令过滤分支不可达。
- 事实检查细节：`pledge_ratio > threshold_low`（`fact_checks.py:252`）把 20.0 归 pass；`run_fact_checks` 声明 async 全同步；应收背离 `ratio_floor` 不可配；`_UNIT_MAP` 缺多个指标单位。
- `seeds.insert_builtin_seeds` 每次全删 `metric_defs` 重插（`seeds.py:636-638` 与注释不符）；`compose_rules` union 仍拼接 quant_rules 与 docstring 不符。
- 死代码：`backtest_data.py:745,840 _load_day_closes/_load_day_volumes`、`ingest.py:528 _child_single` 无调用方；`run_screener` ~300 行、`build_report` ~315 行建议拆分。
- `outcomes.backfill_outcomes` 循环内每条 run 重复拉全量指数 + 逐行删插（`outcomes.py:193,210-234`）；缺测试。

### 前端
- `StockChart.vue:38-40,68` 倒序数据后用正序下标判红绿 → 成交量柱颜色与 K 线相反。
- `FinancialBars.vue`：`fiscal_period` 仅 Q1/Q4/Annual 导致 label 重复无年份；`metric_value` 可能 null；负值宽度为负；A 股「元」显示 `$B`（`Market.vue:43,119-122` 的 `operating_margin` 后端不存在，为死卡片）。
- `Market.vue:23-29` 自动拉取失败静默且本次会话不再重试；`api.ts:112` ticker 未 `encodeURIComponent`。
- `System.vue:5-8` 同一接口重复请求、加载失败误显「已停止」；`System.vue:25` 单卡 `:span=6` 留白。
- `api.ts` 类型与后端偏差：`useRunScreenerSchedule` 仍声明 `task_id/task_key`；`ScreenerJudgement` 缺 `recommend`；多处 `any`；`headers` 合并被 `...options` 覆盖；不支持 `signal`/超时。
- 打包：`echarts` 全量引入、Element Plus 全量引入；`vue-echarts`、`pinia` 装了未用。
- 轮询终态判断不完整（`Screener.vue:28-30,54-61`）；路由无 404 兜底/标题；`CommandPalette` 缺 dialog 语义/焦点陷阱；`StockSearch` 卸载未清防抖定时器；`index.html` 主题值未校验。
- `frontend/README.md` 仍写 `src/types/`、`npm run gen`、`vue-echarts`，漏 `FinancialBars.vue`。

### 运维 / 配置 / 文档
- ✅ **`.pre-commit-config.yaml:20` mypy 仍检查已删除的 `research/schemas.py`**，pre-commit 必失败；`.venv` 里也没装 mypy（dev extra 里有声明）。
- ✅ **`pyproject.toml` 依赖与现实不符**：仍声明 `openai`、`langgraph`、`opentelemetry-*`（全仓无引用；`openai`/`langgraph` 是上次明确保留项，可一并决策）；`uv.lock` 仍锁着 ollama/qdrant-client/pgvector/pdfplumber/pymupdf/rank-bm25/jieba/passlib/python-jose/sentence-transformers 等已删包；`pymysql` 被代码 import 但未声明；`psycopg2-binary` 只在 dev extra 而运行期脚本/测试用。
- ✅ **`.env.example` 与 `config.py` 严重漂移**：仍含已无字段的 `AKSHARE_MYSQL_*`（含 `root` 明文示例），缺全部调度/回测/门槛变量；本机 `.env` 仍留 `LLM_PROVIDER/OPENAI_*/SECRET_KEY`（未入库，被忽略）。
- ✅ **备份恢复文档不可执行**：`USAGE.md` 恢复步骤把解压结果写容器 `/tmp/restore.sql`，下一步却在宿主机重定向 `backups\restore.sql`；`backup_db.ps1` 注释指向 `.sql` 实为 `.sql.gz`；`backup_pg.ps1:28` 硬编码 `E:\Project\ai_research_OS\backups`；`backup_db.ps1:23-24` 未判断容器是否在运行。
- ✅ **`Makefile` 残留失效目标**：`ingest-sample` 调已删的 `scripts/seed_data.py`；`dev-backend`/`test`/`clean` 为 Unix 写法且不用 `.venv`；`README.md:82` 仍推 `make dev-db`，`USAGE.md:151` 却说 Makefile 已清理。
- `start-dev.cmd` 不等 PG 健康检查、不跑/提示迁移；绑定 `127.0.0.1` 与文档 `0.0.0.0` 不一致；文档主推 Windows 一键启动但命令多为 Bash 写法；Python 版本文档 3.13/3.14 不一致（实际 `.venv` 3.14，pyproject `>=3.12`，mypy 配 3.13）。
- ✅ **文档写支持美股 yfinance / `?provider=yfinance`，代码无 yfinance 导入、路由无 `provider` 参数，字母代码会走 A 股路径返回空**；`YFINANCE_ENABLED` 死配置。
- `docker/Dockerfile.backend` 无人引用且安装顺序坏（先 `pip install -e ".[dev]"` 时 README/包目录不存在）、注释仍提 PyMuPDF/sentence-transformers；`docker/init.sql:6` 注释与现状相反；postgres 镜像仍是 `pgvector/pgvector:pg16`（已无 vector 用法）。
- 文档小漂移：指标数 48/42/49 三处不一致（实际 49）；USAGE 调度表 `market_data_update` 写 2:00 实为 18:00、漏 `pledge_snapshot`；`backend/README.md` 多处 `tools/...` 实际在 `scripts/`、遗留表删除时间写错；多处仍写「表保留/表已删」自相矛盾；残留 `company/document/knowledge` 注释（`core/background.py:5`、`exceptions.py:62`、`core/market_sync.py:4`、`market/routes/__init__.py`、`freshness_service.py` 等）。
- `.gitignore` 与跟踪文件：5 个孤儿 PDF `backend/tests/test_data/*.pdf`、`backend/data/presets_qualitative_backup.json` 无引用仍跟踪；`main_board_stocks.csv` 被忽略但仍跟踪；缺 `.pytest_cache/`、`.ruff_cache/`；`uploads/processed` 规则已无意义。
- `run_market_sync.py` 未做 `sys.path` 处理；`show_run.py` 硬编码 run_id 并打印已退役 `confidence`；脚本用法示例多为 Bash 前缀混 Windows 路径。

---

## P2 — 维护性 / 测试缺口 / lint 债

- 全仓 ruff：**155 errors**（E501 61、I001 38、F401 25、E402 24 等，68 个可自动修），**78 files would be reformatted**；mypy 未安装且检查范围不含 `api/app.py`。
- 后端测试缺口（按价值排序）：`_latest_financials` 多期混合、`ttm_value` 上年 Q4=0、`_percentile` 并列、pledge=20.0 边界；`outcomes.backfill_outcomes`；intersection/flatten 报告端到端；非法 pool / 并发触发 409；`float_market_cap` 规则；`PriceService._background_refill` 真实 session 生命周期；`FinancialService` 解析与失败路径；`market_sync._fetch_snapshot` 字符串/失败/少行；`RedisCache` 坏 JSON/ttl=0；`get_container` 异常回滚路径。
- `get_container` 用 `async for session in get_db()` 包装，路由异常不 `athrow` 进 `get_db`，`except` 回滚分支难触发（`core/database.py:60-68`）；conftest 又 override 掉 `get_container`，问题长期不可见。建议直接 `Depends(get_db)`。
- 手动触发 `/scheduler/run/{job}` 同步阻塞请求且绕过 `max_instances=1`（`scheduler_routes.py:18-22`、`scheduler.py:86-88`）；AP scheduler 未设 `misfire_grace_time`，休眠/阻塞错过触发点会静默跳过。
- `/health` 恒返回 ok（`api/app.py:202-209`），DB 启动失败只 warning 仍启动；无通用结构化 500 handler（文档宣称有）；请求日志无状态码/耗时。
- 关闭流程：`shutdown(wait=False)` 不等任务、`RedisCache.close()` 从未调用。
- 死配置：`DEBUG`、`AKSHARE_ENABLED`、`YFINANCE_ENABLED`、`EVENT_LOG_RETENTION_DAYS` 无引用；`ConfigurationError`/`DocumentParsingError`/`AuthenticationError`/`AuthorizationError` 生产零引用；`RedisCache` 大部分方法无调用方。
- `logging.py:46` 把 `sqlalchemy.engine` 降到 WARNING，令 `DATABASE_ECHO=true` 失效；未显式配置 root logger。
- `backend/main.py:11` 默认 `0.0.0.0` + reload；开发口令/端口在 `docker-compose.yml` 发布到 `0.0.0.0`、多处脚本硬编码 `airesearch_dev`；本地工具可接受，建议 compose 端口绑 `127.0.0.1` 并在 README 注明边界。
- `alembic/env.py:25` 用 `set_main_option` 传 URL，密码含 `%` 会触发 ConfigParser 插值错误；`config.py:40` 默认 `/home/wsm/...` Linux 路径；`env_file=".env"` 相对 CWD。
- `conftest.py:96` 仍创建无用的 `akshare` schema；`tests/test_screener_api.py:191` `"knowledge" not in data` 历史守卫可删。

---

## 已核实无问题 / 可保持

- Alembic 44 个迁移单链线性、单 head `e6d2a8b4c1f3`；schema/表清单与文档基本一致；`company/document/knowledge` schema 已彻底消失。
- 无 `.env`、密钥文件被提交；`backups/`、`frontend/dist`、`screener/reports`、日志、`ingest_progress*.csv` 均被忽略。
- 后台任务强引用集合 `core/background.py` 实现规范；`event_log`、UTC 时间口径统一。
- 行情复权回填（market_sync）与价表 staging 重建/回滚设计严谨且有测试覆盖；`akshare_executor` 白名单 + 环境变量传参防注入。
- 项目预设 8 套（5 启用 / 3 停用），事实检查五项，`finance/value` 默认调度，与 2026-12-22 下线后的文档一致。
- 调度基础防护（`max_instances=1`、`coalesce=True`、`Asia/Shanghai`）与 CORS 收敛、生产关 `/docs` 均正确。
- 前端 Markdown 经 `DOMPurify` 清洗、3 个视图懒加载、ECharts `ResizeObserver`/`dispose` 清理正确；`.npmrc` 保留正确；`tsconfig.strict` 开启。

---

## 建议推进顺序

1. **安全与正确性批（小改动）**：轮换明文密码并去明文；修 #2~#6；修前端 #7~#9。
2. **数据层加固批**：加 `stock_prices(date)`、财务/新鲜度唯一约束迁移；统一价格采集口径；统一 akshare 执行器；日更写 freshness / 调整调度顺序。
3. **性能批**：批量 upsert、回测财务加载改一次查、数据质量结果缓存、筛选指标预算缓存、outcomes 指数共享。
4. **工程卫生批**：清依赖并重锁 `uv.lock`、修 pre-commit/`Makefile`/`.env.example`/备份文档、修文档漂移、删孤儿跟踪文件、开 mypy 与修 ruff 债。
5. **测试补齐**：按 P2 清单优先补 correctness 回归测试（第 2~6 项各一条）。
