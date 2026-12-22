---
name: ai-research-os-session
description: AI Research OS 进度快照 — 完成度、已知限制、下一步、机器环境
metadata:
  type: project
---

# AI Research OS — 进度快照

## 位置
`E:\Project\ai_research_OS\`（Windows；旧机器路径 /home/wsm/codes/... 已废弃）

## 变更日志
- **2026-12-22（company / document / knowledge 三模块下线，八次简化）**:
  - 删除 `backend/company/`、`backend/document/`、`backend/knowledge/`；删除 `core/adapters/{embedding,pdf_parser,reranker,vector_store}.py` 与对应配置/接口/容器项/路由；`scripts/seed_data.py` 删除。
  - 删除事实检查审计意见/诉讼（`fact_checks.py` 仅剩财务五项，签名 `run_fact_checks(checks, financials, financial_type=None)`）、预设种子同步清理；删除覆盖矩阵 `get_coverage_matrix` 与 `GET /market/freshness/coverage`；市场搜索与 data-quality 改查 `market.stock_listing`；`pool.filter_pool` 去 watchlist 分支。
  - 迁移 `e6d2a8b4c1f3` 已执行：drop `company`/`document`/`knowledge` schema 与表；`criteria_presets.qualitative` 剔除 audit_opinion/litigation（深度价值 qualitative 5、金融价值 2）。head = `e6d2a8b4c1f3`。
  - 前端删 Documents 视图/路由/侧边栏/命令面板、文档与公司 hooks、Market 覆盖矩阵卡片、Screener 知识库行；`npm run build` 通过。
  - 依赖与容器：`pyproject.toml` 去 pgvector/ollama/qdrant-client/rank-bm25/pymupdf/pdfplumber/markdown/jieba/python-multipart/python-jose/passlib；`docker-compose.yml`/`init.sql` 去 qdrant 与三 schema；`airesearch-qdrant` 容器与 `docker_qdrant_data` 卷已删；`.env` 清 QDRANT/OLLAMA/UPLOAD_DIR。
  - 工具：`check_kb_hit`/`fetch_cninfo_reports`/`index_pending_parallel`/`upload_reports` 归档 `tools/archive/`；`run_backtest_queue.py` 去 Company 票池、直接用本地全市场票池；`ingest_main_board_batch.py` 改读 `market.stock_listing`。
  - 验证：变更文件 ruff check/format 通过；`pytest -q` **413 passed, 2 skipped**（约 13 分钟）；`import api.app` 通过；`alembic upgrade head` 成功；`frontend npm run build` 成功。文档（AGENTS/README/USAGE/ARCHITECTURE/backend+frontend README/tools README）同步。
  - 未提交未推送（上一提交 `8b47300` 仍在 main 领先远端 1）。`openai`/`langgraph` 依赖本次保留。

- **2026-12-14（WP-C 全量重灌 + 整表换名完成，价表已切到新口径）**:
  - 走方案 B（新建表灌完再换名）：`CREATE TABLE market.stock_prices_new (LIKE market.stock_prices INCLUDING DEFAULTS INCLUDING CONSTRAINTS)`（列逐字复制、**索引一个不带**）→ `COPY` 灌数 → `build-indexes` 用 `stg_` 前缀建回 4 个索引 → `verify` → 一个事务里只做 10 次改名。旧表留 `market.stock_prices_old`（索引改名 `*_old`），`tools/rebuild_price_table.py rollback --yes` 反向改名回退（swap↔rollback 往返已在测试库真跑过）。
  - 规模与耗时：**13,647,707 行 / 5,222 只 / 2010-01-04~2026-12-11**；取数 49 分钟（3 分片并行、约 100 只/分钟）+ 建索引 **4.7 分钟**。对照原地重灌实测 60-90 行/秒（1200 万行≈两天）——收益全部来自「装载期不建索引 + COPY 顺序追加 + `maintenance_work_mem=1GB` 免外排」。
  - `verify --deep` 全绿：`close<=0` **0 行**（换名前老表 57,566 行）、`adjusted_close`/`outstanding_share` 填充率 100%、无重复 (ticker,date)、**非 A 股代码 0 只残留**（老表 253 只脏票随重建消失）、日志与数据逐票逐行相等、ORM 元数据与实际表列/索引逐字一致、回测读路径与每日同步依赖的 `uq_stock_prices_ticker_date` 在位。
  - 新增：`screener/price_staging.py`（建表 / COPY+日志 / 验收 / 建索引 / 换名 / 回退）、`tools/rebuild_price_table.py`（prepare/status/pull/verify/build-indexes/swap/rollback）、`tests/test_screener_price_staging.py`（15 条）。改动：`fetch_daily_from_sina` 加 `sink` 契约参数（不传时行为与原来完全一致）。
  - 断点续传改读 `market.price_load_log`（与数据同事务提交，「日志有行 = 该票完整」）——装载期大表没索引，数不动。**`price_load_log` 和 `stock_prices_old` 都不在 ORM 元数据里，alembic autogenerate 会想 DROP 它们，属预期，别当成 bug**。
  - 踩过的坑（都能复现）：① psycopg2 执行过 SELECT 就停在 idle-in-transaction，此时切 `autocommit` 直接报错 → `build_indexes` 与换名前都必须先 `conn.commit()`；② 索引名在同一 schema 全局唯一，`_old` 仍占着 `stock_prices_pkey` 等原名，所以只能先建 `stg_` 前缀、在换名事务里改名（改名秒级，无索引窗口压进一个事务）；③ PK/UNIQUE 只能 `ALTER TABLE ... RENAME CONSTRAINT`，`ALTER INDEX RENAME` 会被拒；④ 新浪收盘后**分批发布**日线，16:00 后才开拉的批次带得上当日 bar、早先拉到的没有 → 表里出现过只有 1268/5222 只的「半天」，已切掉，并给 verify 加「最后一天覆盖完整」WARN；⑤ **57 只已退市票**新浪只留复权因子表、日线接口恒报 `No value to decode`（4 种日期参数全败，与区间无关）→ 新表不含这 57 只（它们在老表有 2010 起的完整历史，现整体留在 `stock_prices_old`）。
  - **两次「疑似数据缺陷」其实是我的检查写错了**：600381 停牌 14 个月做重组缩股，hfq 因子 8.19→1.02 而复权价 17.04→17.90 完全连续 → 后复权因子在缩股/重组时**本来就可以合法倒退**；8 天「单日复权涨跌幅>300%」全是 000620 斯太尔(2011)、000156(2012) 这类借壳上市复牌首日（当天无涨跌幅限制）。结论：复权侧该盯的不变量是「复权序列连续」，不是「因子单调」；因子倒退与剧烈跳变一律降级 WARN（人工抽查），FAIL 只留「不可能为真」的项。
  - ✅ **Stage 2 ① 接线完成（2026-12-15）**：`_load_day_market` 改取三列（不复权 close / adjusted_close / volume，`DayBar` NamedTuple），`SharedData.day_closes()` 语义不变继续给估值快照用，新增 `day_settle_prices()` 给买卖结算用（只取 adjusted_close，缺失不回落 close、按停牌记账）；`backtest_data.assert_adjusted_coverage()` 覆盖率闸门（<90% raise，零星缺口 WARN）。真实样本验证：603007 除权日结算 +4.95% vs 不复权口径会错成 -43.5%。
  - ✅ **D-2 同批完成（2026-12-15）**：`core/market_sync.py` 日更写完后新增 `_backfill_adjusted_close()`——按该票最近已知复权比值外推补齐当日，`_EX_EVENT_TOL=0.21`（主板涨停 ±10%、科创/创业板 ±20% 内照补，超阈值判疑似除权留 NULL）；已修掉「阈值 0.10 会把涨停日误判成疑似除权」的坑（测试用例 `test_backfill_allows_main_board_limit_up` 锁住）。已知局限：现金分红除息日跌幅小、会沿用旧因子，误差 ≈ 股息率，彻底修要接除权事件表（已写进注释）。
  - ✅ **D-3 同批完成（2026-12-15）**：`prepare_shared_data` 默认只读本地 PG 表，`--pull-daily` 显式开关才走外部 MySQL 补拉；**票池来源仍是外部库 stock_name_entity，`BACKTEST_MYSQL_URL` 没配依然会在取票池这步报错**（票池本地化是另一件事，未做）。
  - ✅ **D-1 同批完成（2026-12-15）**：`_load_day_closes` 死代码保留但 docstring 改为「不复权、已无调用方、勿照此接线回测」。
  - 新增测试：`tests/test_backtest_queue_settle_prices.py`（4 条，锁双口径分工）、`tests/test_screener_backtest_data.py` +6 条（三列映射/覆盖率闸门）、`tests/test_market_sync.py` +5 条（回填外推/涨停日边界/疑似除权留空/新票无历史/整轮日更含回填）。相关文件 ruff check + format + py_compile 全绿，真实库样本走查通过。**回测现在可以跑了**。
  - ✅ **待办④ market_cap_on 完成（2026-12-15）**：市值改 = 当日不复权 close × 当日 `outstanding_share`（流通 A 股，零前视）——`DayBar` 扩四列（尾列默认 None 兼容旧用法），`_load_day_market` 查询加列，快照行 `"market_cap": close × osh`；**`_fetch_total_shares` + `_fetch_shares_sync`（外部库总股本快照链路）整块删除**（唯一调用方就是回测市值，已被替换）。A+H 低估 10~20% 用户拍板接受（方案 A）。测试 +3 条（股本列映射/送转日市值不变/缺股本→None），回测+日更侧 6 个测试文件 87 passed。
  - ✅ **待办② 票池本地化完成（2026-12-15）**：`fetch_all_tickers` 改读本地 `market.stock_prices` 的 DISTINCT ticker（走 ticker 索引）+ `pool.board_of` 只留 A 股（主板/创业板/科创板，北交所/新三板等非 A 前缀排除），签名加可选 `db` 参数（传了用调用方 session，否则 managed_session 自开；`start/end` 仅为兼容旧调用方保留）；**外部库 `stock_name_entity` 票池链路整体退役**，`BACKTEST_MYSQL_URL` 不再是回测硬依赖（只剩 `--pull-daily` 一个可选用途）。runner 传 `db=db`。测试 +2 条（A 股过滤/进程缓存），回测+日更+票池侧 7 个测试文件 100 passed。
  - ✅ **待办③ 基准改 H00300 完成（2026-12-15）**：`fetch_index_daily` 改拉中证官方全收益指数 `H00300`（`stock_zh_index_hist_csindex`，中文列「日期/收盘」），sh000300 价格指数不含分红、16.93 年低估基准 2.20pp/年（0.717% vs 2.914%，probe 已量化），所有预设超额被同幅高估；真实验证 2024 全收益 +19.88% vs 价格指数 +14.68%（差 5.2pp = 当年成分股分红）。回测与 outcomes 前瞻跟踪共用本函数一并受益。顺带修了一个老 bug：close 为 NULL 的行会让 `fromisoformat('None')` 崩溃（老代码就有，只是从未触发）。测试 +2 条（请求 H00300/解析中文列/窗口过滤 + sh000300 回归护栏），回测+日更+票池+前瞻侧 9 个测试文件 114 passed。
  - 下一步（Stage 2，逐项给方案再开工）：~~① ~~`SharedData.day_closes` / `outcomes.py` 改读 `adjusted_close`~~ ✅ 已完成（见上）~~；② ~~`fetch_all_tickers` 接 `pool.board_of`~~ ✅ 已完成（票池本地化，外部库退役）；③ ~~`fetch_index_daily` 加 `H00300` 作基准~~ ✅ 已完成；④ ~~新增 `market_cap_on` = 不复权 close × 当日流通股本~~ ✅ 已完成（A+H 低估接受）；~~⑤ ~~`prepare_shared_data` 默认只读 PG + `--pull-daily` 显式开关~~ ✅ 已完成~~；⑥ ~~回测起始日 2010-01 → ≥2010-08~~ ✅ 已完成（2010-09-01 闸门）；⑦ ~~删冗余索引~~ ✅ 已完成（迁移 f6b2c8d1a4e7）；⑧ ~~人工 DROP 旧表~~ ✅ 已完成（备份 `backups/stock_prices_old_pre_drop.bin`）。；⑨ ~~退市票历史恢复~~ ❌ 已回滚（2026-12-16：恢复的 close 是旧 qfq 口径不是 raw，已删除 57 只 / 149,246 行，见 12-16 条目）
  - ✅ **待办⑥ 起始日闸门完成（2026-12-15）**：`prepare_shared_data` 最前加起始日闸门（DB 访问之前）——`start < 2010-09-01` 直接失败，理由是新浪源首根 bar ≤ 2010-08-31 的票仅 1718/5222 只（33%，真库查询核实），更早窗口票池大面积缺失、入选名单系统性偏差；想更早窗口必须先补 2005-2010 历史源（待办⑧）。脚本头部加最早可用起点示例。测试 +2 条（闸门先于 DB 访问/恰过闸门走到 DB 段），9 个测试文件 116 passed。
  - 回退材料：`backups/airesearch_20261214_125259.sql.gz`（779.6MB，做过真实恢复演练）+ `market.stock_prices_old`（换名前的完整原表）。过程日志：`backend/rebuild_shard{0,1,2}.out`（已 gitignore）。
  - ✅ **待办⑦ 冗余索引删除完成（2026-12-15）**：迁移 `f6b2c8d1a4e7` 幂等 DROP `ix_market_stock_prices_id`（与主键逐字重复）与 `ix_market_stock_prices_ticker`（unique(ticker,date) 左前缀），开发库已 upgrade（剩 pkey + uq 两个索引），downgrade 可回退；`StockPrice.ticker` 去掉 `index=True` 声明；`price_staging.py` 的重建字典从 4 项减到 2 项（防下次重灌把冗余引回来）、verify 文案同步；`rebuild_price_table.py` 文档同步。测试 +2 条（模型不声明 ticker 单列索引/staging 字典=生产 2 索引），9 个文件 121 passed。**发现并另案：`UUIDMixin.id` 带 `index=True`（core/base.py:40），给每张带 mixin 的表都建了一个与主键重复的索引——全表性写放大，不属⑦本表范围，待用户拍板是否全表清理。**
  - ✅ **旧表清理完成（对话序号⑨，2026-12-15，agent 执行）**：DROP 前先把 `stock_prices_old`（12,149,394 行）整表 COPY 成二进制备份 `backups/stock_prices_old_pre_drop.bin`（1.6GB，PGCOPY 格式、文件尾完整、12 列逐一验证）——**注意旧表物理列序与 ORM 不同**（ticker 在前、id 第 9 位，还原时须按 `information_schema.columns` 的 ordinal_position 建 matching 列清单）；备份抽验一致后在单事务里 DROP `price_load_log` + `stock_prices_old`，同名对象清零、新表完好（13,647,707 行 / 5222 只 / 2010-01-04~2026-12-11）。`swap`/`rollback` 命令从此因前置检查拒绝执行（安全侧失败）。还原方法：重建同列序空表后 `COPY ... FROM STDIN WITH (FORMAT binary)`。**57 只退市票的唯一现成历史已随 DROP 离开线上库，只存在于该 .bin**——补退市票历史时先看它。
  - ✅ **⑧ 退市票历史恢复完成（2026-12-15，agent 执行）**：调研推翻了「找外部源」的预设——备份 .bin 里的 310 只独有票中 237 只是新三板/北交所/老三板（`pool.board_of`=None，本就不进票池，对回测零影响），真正的 A 股退市票正好 57 只 / 149,246 行，历史就在备份里。解析 PGCOPY 二进制（列序 ticker 前置、id 第 9 位，与 ORM 不同）→ `ON CONFLICT DO NOTHING` 插入生产表 → 新表 13,796,953 行 / 5,279 只。**57 只的 adjusted_close 全为 NULL**（旧表没这列）——按用户拍板不阻塞回测：`day_settle_prices` 跳过 NULL 票、覆盖率按天统计 57/5279≈1% 不触发 90% 闸门，这 57 只不参与收益计算但占位不缺。复权回填如后续要做：新浪 hfq-factor 对退市票实测可用，但须用一次性 SQL（临时因子表 + JOIN UPDATE），逐行 Python UPDATE 在 149k 行上不可行（实测 30 分钟未完成）。**教训**：这轮跑了 3 个重统计查询（反连接无索引）把连接池堵死 20+ 分钟，`pg_terminate_backend` 清掉后恢复——13M 行表的查询必须先 EXPLAIN。非 A 股 237 只仍在备份 .bin 里（未灌，board_of 过滤本就排除）。\n- **2026-12-14（WP-C 价格数据层落地 + 20 只试点验收通过，未提交）**:
  - **提交后排查（2026-12-15）**：全量复跑 9 个相关测试文件 113 passed。发现 1 个隐雷 + 2 个边界情况，均不影响当前回测结果，记录待修：
  - **2026-12-16 修复与回滚**：
  - **2026-12-16 金融分析师视角评审（待办清单，未动代码）**：
  - ✅ **2026-12-16 评审第 2 项完成**：`screener/outcomes.py` 前瞻跟踪改用本地 `market.stock_prices.adjusted_close`（与回测同源同口径），删除腾讯 qfq 子进程（`_QFQ_DAILY_CODE` + `fetch_qfq_daily`）；新增 `fetch_adjusted_daily(db, ticker, start, end)`，NULL 行跳过不回退 close；`RunOutcome` docstring 口径同步为后复权 + H00300 全收益。测试 +2 条（本地读取过滤/空结果），outcomes 相关 28 passed；顺带修 test_outcomes.py 历史 E402。
  - ✅ **2026-12-16 评审第 5 项（清理残留）完成**：
  - ✅ **2026-12-16 评审第 1 项（市值口径拆分）完成**：
  - ✅ **2026-12-16 评审第 3 项（回测卫生过滤 + 退市票重建）完成**：
  - ⏸️ **2026-12-16 评审第 4 项（行业分类历史化）进行中（暂停点）**：
  - ✅ **2026-12-16 评审第 4 项（行业分类历史化）完成**：
    - 新增 `market.stock_industry_history`（ticker+start_date 复合主键、industry_code、industry_name）+ 迁移 `d9f1b3c5e7a2`；采集工具 `tools/ingest_industry_history.py`（申万 StockClassifyUse_stock.xls，requests verify=False；行业代码→一级行业名称用现有 stock_industry 对最新代码多数投票 + 2 位前缀兜底），已灌 12,944 条 / 5,946 只 / 11,476 条有名称（88.7%；未映射的是 2013 年前旧代码）。
    - 回测接线：`prepare_shared_data` 读历史 → `SharedData.industry_history` + `industry_on(rdate)`（取 start_date≤rdate 最近一条，无历史/无名称回退当前行业）→ `run_preset_backtest` 快照行用当时行业；免责声明同步。
    - 测试：`TestIndustryHistory` 4 条（变更生效/首次前回退/无历史回退/空名称回退），相关 7 个测试文件 138 passed。
    - 已确认数据源：申万宏源 `StockClassifyUse_stock.xls`（requests verify=False 可下载；12,944 条，1990-01-01~2026-12-11，3,914 只有行业变更；行业代码→一级行业名称用现有 stock_industry 对最新代码多数投票反推，金融代码 480x/490x 可准确映射到银行/非银金融）。
    - 已写未提交：`market/models.py` 新增 `StockIndustryHistory`（复合主键 ticker+start_date）；迁移 `d9f1b3c5e7a2_add_stock_industry_history.py`；采集工具 `tools/ingest_industry_history.py`（ruff 已过）。
    - **未完成**：① `alembic upgrade head` 尚未执行成功——Postgres 连不上（WSL 发行版 Stopped、Docker 引擎 500，需先启动 Docker Desktop / `docker compose -f docker/docker-compose.yml up -d`）；② 采集工具未运行；③ 回测接线未做（计划：`prepare_shared_data` 读 history → `SharedData.industry_history` + `industry_on(rdate)` 按调仓日取「start_date≤rdate 的最近一条，无则回退当前行业」→ `run_preset_backtest` 快照行用该结果）；④ 测试未加（industry_on 变更/回退用例）。
    - 恢复顺序：起 Docker/PG → alembic upgrade head → 跑 ingest_industry_history.py → 回测接线 → 测试 → 提交。
    - 3a 回测卫生过滤：`pool._hygiene_reason` 公开为 `hygiene_reason`；`run_backtest_queue._apply_hygiene` 在 select_portfolio 前过滤停牌/低换手(<0.05%)/小市值(<10亿)，meta 记录 `hygiene_excluded` 计数。
    - 3b 上市日期表：新增 `market.stock_listing`（ticker PK / list_date / delist_date / name）+ 迁移 `c8e0a2b4d6f1` + 采集工具 `tools/ingest_listing_dates.py`（沪深交易所名录，已灌 5,594 只全部有上市日期，371 只有退市日期）；回测 `_apply_hygiene` 排除上市不满 1 年的次新股（new_listing）与已退市股（delisted）。
    - 3c 退市票重建：东财仍不可达，改用腾讯 `stock_zh_a_hist_tx`（raw + hfq + 换手率反推流通股本），57 只全部成功、写入 169,593 行（表 13,817,300 行 / 5,279 只；close<=0=0，adjusted_close NULL=0，outstanding_share NULL=2）；腾讯 hfq 基准与新浪不同但同票内收益连续，不影响回测。
    - 3d 历史 ST 过滤暂缺：akshare 只有当前 ST 名单 + 深市变更记录（带日期），沪市无带日期曾用名，本机无 Tushare token；回测暂无法识别历史 ST（快照行 name=ticker），待数据源补齐。
    - 测试：`_apply_hygiene` 5 条（含 new_listing/delisted/未知上市日期）+ 3b 3 条；相关 7 个测试文件 134 passed。
    - 实盘 `screening.py` 快照同时取新浪 `mktcap`（总市值 → `market_cap`）与 `nmc`（流通市值 → 新增 `float_market_cap`）；`_SNAPSHOT_FIELDS` 加 `float_market_cap`。
    - 回测 `run_backtest_queue._snapshot_market_fields(bar, fin_entries)` 返回 (总市值, 流通市值, 换手率)：总市值 = close × 总股本，总股本由当期已披露财务 `net_income / eps` 反推（PIT 无前视；实测茅台 2024 年报 862.28 亿/68.64 = 12.56 亿股）；eps 缺失或为 0 → market_cap=None 走 missing_data_policy；流通市值 = close × outstanding_share。PE/PB/PS/FCF yield、市值门槛、排名、池卫生统一用总市值，与实盘一致。
    - 日更 `market_sync._fetch_snapshot` 从快照 `nmc×1e4/trade` 反推 `outstanding_share` 写入当日行（此前日更行该列为 NULL）。
    - 测试：`TestSnapshotMarketFields` 重写 5 条（总市值/流通市值/缺 eps/eps=0/换手率）+ market_sync nmc 用例 + screening 解析用例；相关 80 passed + 回测/预设/报告 105 passed；顺带修 test_screener_screening.py 历史 E402。
    - LLM 残留：`screener/rules_schema.py` 精简为只剩 `hash_criteria`（freeform 翻译契约/validate_rules/RULES_JSON_SCHEMA 已随 LLM 退役删除）；`models.py`/`screening.py`/`report.py`/`seeds.py`/`core/interfaces.py`/`core/exceptions.py` 的 LLM 时代注释同步为确定性口径；`screening.py` 两处历史超长行顺手拆行。
    - UUIDMixin 冗余索引：`core/base.py` 去掉 `index=True`；迁移 `b7d9f1a3c5e8` 删除 7 个活跃表冗余 id 索引（company×2、core.event_log、document×2、market×2）+ 8 张遗留表（ai.prompt_templates、portfolio×2、research×3、core.task_records/observations）；开发库已 upgrade、验证冗余索引 0 / 遗留表 0 / 价表完好；遗留表非空数据（research_sessions 1 行、task_records 16 行）已备份到 `backups/legacy_tables_20261216.json`；downgrade 只重建活跃表 id 索引（遗留表不重建）。
    - 测试：`test_stock_price_index_cleanup.py` 增 UUIDMixin 无 id 索引断言；screener/core 相关 8 个测试文件 82 passed。
    - P0 市值口径分裂：实盘用新浪 mktcap（总市值），回测用 close×outstanding_share（流通市值），而 valuation.derive_valuation 的 PE/PB/PS/FCF yield 共用同一 market_cap → 回测 PE/PB 被系统性低估、与实盘门槛不可比。建议拆 total_market_cap / float_market_cap，PE/PB 用总市值；历史总股本可用日更快照 mktcap/price 反推。
    - P0 outcomes 仍用腾讯 qfq（stock_zh_a_hist_tx，已知 601288 负价），未用本地 adjusted_close → 改读本地表。
    - P1 回测缺实盘 pool.filter_pool 卫生过滤（ST/停牌/低换手/小市值；name 填 ticker 导致 ST 失效），退市票缺失（幸存者偏差）；需回测快照补 ST 状态/换手率，复用卫生规则，退市票用东财重做。
    - P1 行业分类当前快照用于历史回测（stock_industry 无日期）→ 前视；需历史行业或弱化行业约束。
    - P2 回测统计：49 期样本小、8 预设多重比较、无 walk-forward/成本敏感性/因子归因/行业中性超额。
    - P2 估值只有比率筛选，缺 EV/EBIT、ROIC-WACC、净现金、分红可持续性（dividend_yield/payout_ratio 已入库未入规则）。
    - P2 财务 PIT 未处理重述；TTM 缺期回退单期年化需标 estimated。
    - 简化：LLM 残留注释/逻辑（models.py/rules_schema.py/report.py）、遗留表（ai/portfolio/research/core.task_records/observations）、UUIDMixin.id 全表冗余索引、freshness 6 端点合并、tools 探针归档、大文件拆分、docs/ARCHITECTURE.md 过期、后台任务重启卡 screening。
    - 替代：akshare 子进程→httpx 直连（今天两次挂死根因）、outcomes→本地表、回测分析→DuckDB/Parquet、行业→申万历史、总股本→快照反推或 Tushare、财务→Tushare Pro。
    - 建议顺序：①市值口径 ②outcomes 本地化 ③回测卫生过滤+退市票 ④行业历史化 ⑤清理残留。
    - ✅ 修复 1（turnover）：`run_backtest_queue._snapshot_market_fields()` 抽成纯函数，换手率 = volume / outstanding_share × 100（新浪两列同为「股」）；快照行不再恒为 None。
    - ✅ 修复 3（除息日复权）：`core/market_sync._fetch_snapshot` 抓 `settlement`（昨收/除权参考价），`_backfill_adjusted_close` 新增精确路径：settlement 与昨收差异 >0.5% 时按 `adjusted = close × prev_adj / settlement` 计算（含现金分红精确解），否则回退比值外推；舍入噪声阈值 `_SETTLEMENT_EPS=0.005`。测试 +6 条（除息日精确/舍入噪声/缺失回退/换手率三态），market_sync + settle_prices 23 passed。
    - ⚠️ **⑧ 退市票恢复已回滚（重要发现）**：昨天从备份恢复的 57 只退市票 `close` 是旧表 **qfq 前复权**口径（用非试点票 600000 对比确认：旧表 3.53 vs 新表 raw 21.19），不是 raw——今天上午用 hfq 因子回填等于「复权两次」，数据错误。用户拍板回滚：`DELETE WHERE outstanding_share IS NULL` 删掉 57 只 / 149,246 行，表回到 **13,647,707 行 / 5,222 只 / adjusted_close NULL=0** 的干净口径。退市票继续缺席（幸存者偏差回原状）。
    - 后续重做退市票的正确路径（已探明）：东财 `stock_zh_a_hist` 有 raw + hfq + 换手率（换手率反推流通股本），但今天接口不稳定（请求挂住/断连），需分批硬超时 + 增量落盘；57 只清单见 memory 2026-12-15 ⑧ 条目。
    - 剩余待办（来自 12-15 排查）：57 只退市票重做（东财）、UUIDMixin.id 全表冗余索引清理。
    1. **快照行 turnover 恒为 None**（run_backtest_queue.py:359）——市值改用逐日流通股本后，原从外部快照带的 turnover 丢了；当前 8 套预设都没用 turnover 指标所以实际影响零，但将来加「换手率」规则的预设会静默失效。修法：从 _load_day_market 的 volume 算换手率（缺昨日股本基准，近似）或另接快照表。
    2. **57 只退市票在回测中「隐性缺位」**：复权列 NULL → 结算价取不到 → 入选后按停牌收益 0。估值口径正常（市值算得出）。2021 年后退市的票变成「永远不可买」，第 11~20 名候补顶上，长期回测影响很小（小票/退市票），但结果会轻微偏向幸存者。补齐须用一次性 SQL 接 hfq 因子。
    3. **现金分红除息日复权有 ≈股息率的系统误差**（_EX_EVENT_TOL=0.21 判不出 1~5% 的除息跌幅），复权收益被小幅高估（单日 1~5%，全年 ≈ 2~3%）。彻底修要接除权事件表（akshare stock_yjfp_em，工作量 1~2 天），注释已写明。
  - 迁移 `d7f1a3c5e9b2` 给 `market.stock_prices` 加 `outstanding_share`（开发库已 upgrade，head 从 `c5e7a9b1d3f5` 前进）。新口径三列语义定死：`close`=不复权真实成交价（估值/市值）、`adjusted_close`=close×当日生效 hfq 因子（收益）、`outstanding_share`=流通股本。
  - **复权口径实测（不是猜的）**：`ak.stock_zh_a_daily(adjust='hfq-factor')` 返回 `['date','hfq_factor']`、**日期降序、值是字符串、首行 `1900-01-01→1.0` 是上市基准哨兵**；因子在**除权日当天生效**（与 akshare 自带 hfq 序列比对：当日生效误差 9.9e-4＝两位小数舍入，次日生效差 7%）。`build_price_rows()` 按「因子日≤当日的最后一条」前向填充，早于首个因子日一律 1.0。
  - 新增：`screener/backtest_data.py` 的 `sina_symbol/_as_date/_as_float/build_price_rows/_sina_child_code/_fetch_sina_batch_sync/fetch_daily_from_sina`（批内串行、单票失败不毁批、按 `adjusted_close IS NOT NULL` 断点续传）；灌库工具 `tools/pull_daily_sina.py`（`--tickers/--file/--source pg|akshare`、板块过滤、`--shard/--total`、`--purge-history`、`--dry-run`）。
  - **`sync_daily_to_pg` 改为 Core 批量 INSERT（顺带改的，性能必需）**：原先 ORM `add_all+flush` 退化成「一行一条 INSERT…RETURNING」，28k 行要 12 分钟；改批量后 9.5 秒（约 90 倍），旧外部 MySQL 路径同步受益。分块 1500 行是撞过 `asyncpg 32767 绑定参数上限` 后定的。
  - **20 只试点验收（70,781 行）**：`close<=0` 从 8,600+ 行（茅台 1517 / 招行 1175 / 五粮液 970 / 神华 788 / 海康 660 / 兴业 650 / 工行 568 / 平安 496 …）**降到 0**；`adjusted_close`、`outstanding_share` 填充率 100%；**复权后单日最大涨跌幅 20.004%**（正好科创/创业板涨跌停），不复权 close 仍保留 66.9% 的除权跳水（口径分工正确）；因子单调性 1e-6 阈值下 0 违反。**逐日比对库里 adjusted_close vs akshare 自带 hfq：70,781 天仅 3 天偏差且都正好 0.0050（akshare 两位小数舍入边界）**。工行 2023-07-17→2024-06-06 单除息区间：旧口径 +22.38% vs 新口径 +30.38%（分红 8pp 以前是凭空丢的）。
  - 测试：`tests/test_screener_backtest_data.py` 增至 21 条全绿（外部真值夹具 24 天、除息日生效、降序因子输入、脏行丢弃、分红回补、purge 语义、断点续传认 adjusted_close）；另 4 个回测测试文件 44 条绿。**坑：测试库用 `Base.metadata.create_all` 建表、不会给已存在的表加列 → 加列后必须先 DROP `airesearch_test` 再跑 pytest**（本次已删并由 conftest 重建）。
  - **全量重灌的瓶颈是写不是取**：取数稳定态 ~3.6s/只（5000 只串行 ≈5h，可分片）；但试点边删边插只有 60-90 行/秒（首批冷启动 7 只花 12.9 分钟）。空表基准（30k 行）：现状 4 索引 insert 8,179 行/秒、去 2 个冗余索引 15,152、COPY 32,679、仅 unique(ticker,date)+COPY 59,215。慢的根因 = 往 1200 万行老表边删边插 + 随机 UUID 主键索引冷缓存（`pg_stat_activity` 全是 `IO DataFileRead`）。
  - **`ix_market_stock_prices_id` 与主键索引完全重复**（`UUIDMixin` 上 `index=True` 给每张表都建了个多余的 id 索引；`ix_*_ticker` 也是 unique(ticker,date) 的左前缀）→ 4 个索引里 2 个是纯写放大，待用户拍板是否出迁移删掉。
  - 遗留与提醒：① 新浪日线只给**近 16 年**（601288 从 2010-07-15 起）→ 回测起始日需从 2010-01 挪到 ≥2010-08；② 北交所/新三板代码新浪直接报错（`430139` 实测 `'date'` / `No value to decode`），表内既有的 253 只非 A 股脏行要趁重灌一并清掉；③ A+H 股的 `outstanding_share` 偏大（工行 3192 亿股 vs A 股 2696 亿股，+18%），中行/石油/石化/平安都对得上 → Stage 2 的 `market_cap_on` 要不要强约束 A 股口径待定；④ **试点 20 只是新口径、其余 5178 只仍是旧 qfq 口径 → 全量重灌前不要跑回测**。
  - 未提交改动：`market/models.py`（加列，注意该文件带 BOM）、`screener/backtest_data.py`、`tests/test_screener_backtest_data.py`、新增 `alembic/versions/d7f1a3c5e9b2_add_outstanding_share.py`、`tools/pull_daily_sina.py`。提交需先过目。备份 `backups/airesearch_20261214_125259.sql.gz`（779.6MB，已做过真实恢复演练）仍是最新的可用备份。
- **2026-12-14（回测可信度修复：WP-A 探测 + WP-B 统计口径完成）**:
  - 立项文档 `docs/archive/superpowers/specs/2026-12-14-backtest-validity-fix-design.md`（Q1-Q16 问题清单 + WP-A~F 工作包 + 决策落定），探测记录 `docs/plan/2026-12-14-backtest-validity-probe.md`。触发点是「基于价值投资视角的项目评审」，核心结论：**v6 生死表的超额数字不可信**。
  - 决策（用户拍板）：D1′ 复权改新浪不复权价 + `hfq-factor` 乘法因子（原路线 A 被探测否掉：外部库只有减法 qfq）；D2 先试点再全量；D3 接受 pb 归母口径断点（`yjbb` 自带每股净资产，股本可约掉）；D4 定性条款标注「未评估」；D6 `outcomes.py` 并入；D7 市值改新浪按日流通股本、门槛数值不动；D8 扣非只对初筛候选逐票拉。
  - 探测硬事实：外部库日线只有 qfq（601288 raw 2.92 vs qfq -0.12）；本地 `market.stock_prices` 1213 万行中 `close<=0` **64,526 行**、|相邻日收益|>60% 11,432 行；票池混入**非 A 股 253 只**（新三板 221 + 北交所 32），2020-04-30 快照里 87 只非 A 股全部可选；`stock_value_entity` 只有 2025-09-25 一个交易日 → 历史市值是用今天的股本算的；基准分红缺口实测 **2.20pp/年**（`sh000300` 0.717% vs `H00300` 2.914%）。
  - **WP-B 已改完（未提交）**：`backtest.py` 新增 `annualize()` 按实际天数年化（旧的 `nav**(4/n)` 假设一年 4 期，实际一年 3 期）、`build_period_result()` 成为期收益唯一出口且 `bench_return` 必填（空仓期不再把基准写成 0）、`pick_financial_period` 平票显式选年报不再赌 dict 顺序；`compute_nav_and_stats` 新增 `total_days/years/avg_period_days/rebalance_per_year/empty_periods`；runner 的 `meta` 改由实跑结果生成（旧版 16 年窗口的报告自称「约 3 年」）、往返成本从 -0.0502% 修正为 **-0.3096%**、基准指数区间覆盖不足改为**报错**而非静默 0；`summarize_backtest.py` 加「期/年」列、Sharpe 统一 2 位、胜率去加号、标题不再写死 v6。
  - 离线重算工具 `tools/recompute_v6_annualized.py`（只读 JSON）量化了「只修年化」的影响：v6main 深度价值 CAGR **+25.20% → +18.03%**、超额 **+20.94% → +14.91%**；冻结期数（保险 17/49、银行 13/49）正好解释了八套预设「基准 CAGR」互不相同的现象。叠加基准分红修正后金融/保险两套预计转平或转负。
  - 验证：新增 17 条单测（含同窗口跨预设基准不变量、成本公式、平票顺序无关），全量 pytest **387 passed / 2 skipped**；改动文件 ruff check/format 绿；runner 新函数做了导入级冒烟。pre-commit 未装（`.git/hooks/pre-commit` 不存在），其 mypy 钩子里 `research/schemas.py` 是模块退役后的死路径，本次未动。
  - **下一步 = WP-C 数据重灌（不可逆）**：先 `backend/tools/backup_pg.ps1` 备份且用户在场；重灌后 `probe_local_price_quality.py` / `probe_pool_contamination.py` 作验收自查（`close<=0` 应为 0 行）。pytest 严禁与重灌并发。
  - 未提交改动：`screener/backtest.py`、`tools/run_backtest_queue.py`、`tools/summarize_backtest.py`、`tests/test_screener_backtest_core.py` + 新增 `tools/recompute_v6_annualized.py`、`tools/probe_*.py`×4、两份文档。提交需先过目。
- **2026-12-11（v6 回测全链路验证 + 生死表完成）**:
  - 短窗口/16 年主窗口/2015 子窗口/2018 子窗口均 8/8 跑通；汇总 `backend/screener/reports/summary-v6main-v6w2015-v6w2018.md`。
  - 修复 4 个 0 结果根因：2023/2024/2025 Q4 年报核心指标缺失（独立回补成功）；行业表为空（申万 31 行业 / 5223 股入库）；回测缺历史国债收益率（point-in-time 注入）；保险公司按 F10 指标标注。
  - `backfill_financial_history.py` 改为核心指标/F10 marker 判断是否跳过；`--only` 会覆盖覆盖率报告。
  - 跨窗口结论：深度价值/金融/银行/保险/高成长一致正超额；核心资产/GARP/周期反转翻转。金融价值 16 年最大回撤 -89.96% 需专项复核。
  - 待用户裁决后再进 P2；未提交改动：`tools/backfill_financial_history.py`、`screener/ingest.py`、`screener/backtest_data.py`、`tools/run_backtest_queue.py`、roadmap；memory 本机不提交。回测相关 35 tests 绿。
﻿- **2026-12-10 下午（回测改造 + 短窗口验证 4/8）**:
  - 16 年回测首跑实测过慢（串行 8 套预估 4h+），根因 = 8 预设重复查询相同数据。PyTorch 矩阵化评估后否决（瓶颈 90% 在查库 IO）。
  - **方案 A 落地**（run_backtest_queue.py 大改）：SharedData 预取（查询 2100+→~80）、行情双列合并（_load_day_market）、末期卖出日修正（恢复真实最后交易日）、--skip-financial 开关（F10 某期补拉卡磁盘 IO 30min+，实测放弃改用已有 80 期数据）、cost 常量提升（修 UnboundLocalError：空持仓期 continue 跳过定义 → meta 崩溃，深度价值/金融/银行/保险 4 套触发）。
  - **外部 MySQL 大 IN 查询死区确认**（100+ 参数 IN × 长区间无限挂起，单票 0.3s 稳定）→ read_timeout=120 兜底 + 逐票拉取脚本 pull_daily_verbose.py（10 只/批实测 ~20s/只）；本地日线已集齐（5371/5386，99.7%），**回测脱离远端 MySQL**。
  - 短窗口（2024 起）验证：高成长/周期反转/GARP/核心资产 4 套出结果（高成长 +3.5% 超额 / 核心资产 -14.3%，方向符合证伪记录）；4 套 cost bug 已修复待重跑。
  - **明日**：①重跑短窗口补 4 套 ②16 年主窗口 --tag v6main --skip-financial ③子窗口 v6w2015/v6w2018 ④summarize_backtest.py 出生死表 ⑤用户裁决 → P2。详见 roadmap §八之一「12-10 回测改造记录」。
  - 未提交改动：backtest_data.py、run_backtest_queue.py、parallel_daily_pull.py、pull_daily_verbose.py、summarize_backtest.py + roadmap/memory（明天回测出结果后一并提交过目）。
- **2026-12-09（v6 批次：二轮评审 + C1-C4 + P1 数据回补完成）**:
  - 第二轮金融分析师评审落档 roadmap §六（4 纰漏 → C1-C4），C1 数字检查缺数据豁免（37758c0）、C2 TTM 历史期补拉（dcfaca0）、C4 死代码（042cd7a）、C3 结构化源三路探测不可用挂观察。
  - v6 批次立项（§七）：8 预设三分判定；P1 窗口定稿 = 数据 2005-2026 全量回补 + 回测 2010-2026 主窗口 + 2015/2018 子窗口对照；P3 六套预设处置方案定稿（GARP v2 质量趋势硬门槛 / 周期反转 v2 PPI 开关 / 深度价值只加标注 / 核心资产降格预警清单 / 高成长等重测 / 金融价值跟随）。
  - **P1 数据回补完成**（0dc9e0c 工具 + 7ee787f 前置验证记录）：80 期零失败 246 分钟，本地 2005-2026 全量库（2092→11645 家）；F10 深度因子「无历史」判断被回补反转——2005-2011 覆盖 80-85%，16 年窗口全程可用。
  - **明日续接**：回测重跑（run_backtest_queue.py 先加起止年份参数，8 预设 × 3 窗口挂机数小时）→ 生死表用户裁决停顿点 → P2 三维度基建。详见 roadmap §八快照。
  - main 领先远端 6 提交未推送。
- **2026-12-04（v4 收尾 + v5 首项 + 真实 run 验证）**:
  - 提交链（全部已推送）：e93aec0 T8 质押快照刷新（scheduler 8:30 job）、5843fd5 v5 绝对估值锚（earnings_yield_spread=1/PE−国债10年 ≥2.0 挂入深度价值/金融价值，迁移 c5e7a9b1d3f5）、4859e27 计划文档、5235fab 筛选触发修复。
  - 真实 run 揪出 2 个单测盲区并修复：① spawn_bg 在 commit 前启动→后台查不到 run 永远 pending（改 commit 后 spawn）；② fetch_bond_rate 把 _run_child 的 dict 返回值当字符串解析→run failed（改按 dict 处理+失败降级 None）；③ _VALUATION_INPUT_MAP 漏 earnings_yield_spread 输入映射（required_data_metrics KeyError）。
  - 两轮真实 run（67f00254 双预设 / e1fe8835 五预设）：量化规则含新估值锚全链路跑通；卡点=知识库数据不足（审计意见/诉讼/现金覆盖检索不到），印证「知识库缺口清单」观察项。run_outcomes 已攒 2 轮。
  - **运维教训（再次实测）**：uvicorn --reload 下改任何 backend/ 文件会杀掉运行中的 run——跑批期间严禁改文件，改完必须等 reload 完成再触发。
  - 后端 uvicorn（session 41661）仍在本机 8000 端口运行，docker 依赖栈在跑；明日继续可复用或重启。

- **2026-12-03（v4 批次收尾，T5/T6a/T7 全部完成）**:
  - 今日提交链（main 领先远端 4 个，均未推送）：237d387 禁用已证伪预设、1a7e9cb 测试提速（fast 层 3.9s / 全量 6m24s）、9a64963 质押排雷（stock_pledge 表 + ingest_marketwide_pledge + fact_checks.pledge_ratio，>30% fail / 20~30% insufficient / 不在名单 pass / 券商不豁免）、faaa01c 计划文档复查更新。
  - 全量 366 用例绿（7m24s）。
  - **T8 已立项未做（明日首选）**：ingest_marketwide_pledge 无生产触发路径（scheduler/_ensure/tools 均未调用），stock_pledge 空表时质押检查静默 pass——需接线（run 链路刷新 vs scheduler job 二选一，约 0.5 天）。
  - 之后：v5 绝对估值锚（1/PE vs 十年期国债，可提前）；run_outcomes 攒 2~3 轮数据后再做估值分位/质量趋势。
- **2026-11-27（实用性评估记录）**:
  - 新增 `docs/archive/superpowers/specs/2026-11-27-usability-assessment-next-steps.md`：实用性评分（工具 7/10 / 选股系统 4/10）、策略数量裁定（质量优先于数量）、下次优化三项候选（推荐跟踪→排雷扩容→预设自演化）；ARCHITECTURE.md §9 挂链。均为加法，下次独立立项。
- **2026-11-27（九次简化：死代码清理）**:
  - fb25e04 后端：删 ingest_single_company 单只补采链（连锁 fetch/parse_balance_sheet_row、fetch/parse_cash_flow_row，-73 行）、knowledge 只读 search 路由 + test_knowledge.py（前端零调用，service 保留供 screener 证据检索）、零引用脚本 cleanup_vectors / reseed_builtin_presets / backfill_announcement_dates。
  - eeb155c 前端：删 api.ts 的 useDelete / useIngestFinancials 死钩子。
  - 验证：全量 pytest 295 passed（3 失败均为既定豁免清单）、npm build 过、ruff 绿。
  - main 领先远端 3 个提交，待用户说推再推。
- **2026-11-27（八次简化：评审漏网残留清理）**:
  - c2db045 核心死代码：删 core/event_routes.py（S1.2 漏网复活的 4 个只读事件端点）、core/shared_queries.py（零调用方）、ValuationRepository 孤儿类（ValuationHistory ORM/表保留）、config SECRET_KEY/ACCESS_TOKEN_EXPIRE_MINUTES（security 早已删，字段零消费）。
  - b31de0a 运维工具适配队列退役：reset_stuck_runs/index_pending_parallel 去掉 task_records 操作段；tools/README 去 reindex_pending_docs 条目。
  - d578555 事件服务收缩为只写：删 EventLogger 4 个只读查询方法 + to_dict（评审 Minor 顺手清）。
  - 整分支评审：**Ready，0 Critical / 0 Major**；3 Minor 全部处理或核实排除（docstring 无矛盾、README task_records 表述正确）。
  - 验证：pytest core/market/screener_api 32+27 passed；app import OK；ruff 绿。
  - **裁定留档**：`/scheduler/run/{job_name}` 保留（运维手动触发唯一入口）；valuation_history/task_records/prompt_templates 表按删类留表约定不动。
  - main 领先远端 4 个提交，待用户说推再推。
- **2026-11-27（七次简化全部收尾）**:
  - S4 提交（5812914 测试与本地环境解耦）：conftest 新增 `_fake_embedding` autouse fixture（确定性 8 维假向量），**4 个 Ollama 环境豁免转绿**，豁免清单收窄至 4 个日期依赖/历史遗留；删 run_dev.sh；.env.example AKSHARE_MCP_DIR 改 Windows 示例。
  - Task F 提交（a37a94e 文档同步）：README/USAGE/backend+frontend README/ARCHITECTURE/AGENTS 全面更新七次简化口径（后台直跑、已删端点清单、豁免清单、瘦身记录补行）。
  - 整分支评审（a6ae52f..a37a94e）：**Ready，0 Critical**；2 Major（M1 event_cleanup.py 孤儿模块、M2 seed_data 幂等回归）+ 4 Minor + nits 全部修复（2c6cb65 评审修复）。m2（/schedule/run TOCTOU）裁定可接受不修。
  - 验证：pytest 五关键文件 53 passed / 0 failed；core+market 18 passed；npm build 绿。
  - **main 领先远端 2 个提交（5812914 + a37a94e + 2c6cb65 = 3 个），待用户说推再推。**
- **2026-11-26（七次简化 S1~S3 完成，S4 待收尾）**:
  - 六个提交已落地（main 领先远端 8 个，未推送）：a6ae52f 任务队列退役（后台改直跑协程，删 task_manager/document.tasks/reindex_pending_docs，`core.task_records` 删类留表；幂等靠 screener_runs 唯一索引）、d2c0ba4 事件查询/清理接口退役（event_log 写审计保留）、60f840c 估值分位与比率层死链清理（ratio_service 整模块+路由+前端 hook，`valuation_history` 表保留）、57e5223 公司概况摄取链退役（profile_routes/profile_service/协议/getter；Company 写入仅剩 seed_data）、407dd22 company_tags 空壳+openapi.json+generate_openapi.py 删除（顺手修复 seed_data 坏的 svc.create 调用）、012ff8b Makefile 5 个坏目标清理。
  - S1.3 Ruling：DI 10 个 getter 全有消费方，无可删。
  - **S4 代码已改未提交**（工作区 4 文件）：tests/conftest.py 新增 `_fake_embedding` autouse fixture（确定性 8 维假向量，monkeypatch create_embedding 三处导入点）——document+knowledge 21 用例全绿，**4 个 Ollama 环境豁免转绿**；删 backend/run_dev.sh（硬编码旧机器路径）；.env.example AKSHARE_MCP_DIR 改 Windows 示例；backend/README 启动章节同步。
  - **明天继续（见 SDD 台账 `​.superpowers/sdd/2026-11-26-infra-deadlink-cleanup/progress.md`）**：①启动 Docker Desktop + compose up（收工时 Docker 已关）②无并发跑关键五文件回归（core/screener_api/document/knowledge/freshness_coverage）③过目提交信息提交 S4 ④Task F：文档同步（README×3/USAGE/ARCHITECTURE/memory）+ 整分支评审 + 推送（用户说推才推）。
  - **运维教训**：全量 pytest 后台运行期间又起本地 pytest 会互踩 DB 锁（LockNotAvailable 错误潮）；S4 验证必须无并发。
- **2026-11-26（六次简化完成）**:
  - ①知识库问答退役：删 `POST /knowledge/ask`、`GET /knowledge/llm/models`；删 `core/adapters/llm.py`、`core/llm_usage.py`；删配置 `LLM_PROVIDER`/`OPENAI_API_KEY`/`OPENAI_MODEL`/`OPENAI_BASE_URL`/`OLLAMA_MODEL`/`OLLAMA_NUM_CTX`/`EVIDENCE_CLASSIFIER`。全系统零 LLM（仅 Ollama embedding 保留）。
  - ②公司中心退役：删公司 CRUD/thesis/watch API 与前端 Companies.vue、CompanyDetail.vue、Sidebar/路由/命令面板入口；仅保留 `GET /companies`（文档中心「关联公司」下拉用）。Company 表与 ORM 模型保留（screener 数据质量统计、market search/profile/freshness、document.company_id 外键仍读）。
  - ③删 `market/service/news_service.py`（无消费方）；删 `ScreenerBacktestRun` ORM 类（screener.backtest_runs 表保留，删类留表模式）。
  - ④券商口径修复：cash_coverage 事实检查支持 `exempt_financial_type` 豁免（券商不适用一级资本充足率等口径，返回 exempt 而非 not_found；判定合成时 exempt 视同通过）。
  - ⑤报告尾部新增「较上一轮」轮次对比（新增/移出/连续推荐）。
  - ⑥confidence 字段退役：判定不再写 confidence，报告与前端删「置信度」列，ORM 列保留恒空（无迁移）。
  - ⑦预设证据分层：8 个内置预设各带 evidence {grade: verified/neutral/failed, note}（静态元数据在 `screener/seeds.py` 的 PRESET_EVIDENCE，不入库）；报告预设标注 grade 徽标与回测证据行；`SCREENER_SCHEDULE_PRESETS` 默认从 `core` 改为 `financial,value`。
  - **测试状态**：fact_checks 18/18、report/api/presets 全绿；既有失败豁免清单不变。
  - 分支 main，未推送；文档（README/USAGE/backend+frontend README/本文件）已同步。
- **2026-11-25（三次简化完成 + 四次简化立项）**:
  - 三次简化 5 提交全部完成并评审通过（1100d32..d10d2f5，已推送）：深判退役 5fc43f3 / 删日报Webhook 0b57335 / 回测去框架化 6c008f3 / 死端点清理+归档+文档 7f6494d / 终审修复 d10d2f5。全量 pytest 325 passed / 7 failed 全豁免（总数 392→334）；冒烟实测 88 秒/轮（目标 ≤2 分钟）；judgements=8 confidence=1.0 确定性生成；9 条 deferred minors 终审裁定全部可留。
  - **运维教训（重要）**：①全量 pytest 与实盘/冒烟严禁并发——pytest conftest 会清 dev 库 screener 表，互踩；②冒烟前先核对 dev 库 alembic 是否在 head（曾落后 5 个迁移致 GET /runs 500）；③npm build（vue-tsc）只验类型不验运行时——后端删响应字段必须同步 grep 前端消费点（webhook 字段运行时 TypeError 漏网教训）。
  - **四次简化已立项（2026-11-26 执行）**：设计文档 docs/archive/superpowers/specs/2026-11-26-infra-retire-simplify-design.md。Task A task_manager 退役（定时选股直跑协程，删 reset_stuck_runs）；Task B 事件查询/清理 API 删除（event_log 只写审计保留）。**开工前待用户拍板 3 项**：①DI 容器闲置 getter（勘察后自决）②ScreenerBacktestRun 历史回测数据是否还留 API 读取③CommandPalette 是否收缩。
  - 架构文档 docs/ARCHITECTURE.md 已全面重写（11-25 口径：零 LLM 链路、三段报告、三轮瘦身全记录、§9 缺口清单含回测分层标注/分位数估值/券商口径 bug 候选）。
- **2026-11-25（三次简化完成 — 深判退役）**:
  - **删除**: LLM 深判整体退役（`screener/judge.py`、`judge_eval.py`、`eval/`、`scripts/eval_judge.py`、`core/system_routes.py` 的 `/ai/usage` 端点；叙事标准不再进入执行路径）；变化日报 + 失败告警 Webhook（`screener/diff.py`/`diff_service.py`/`notify.py`、`GET /runs/{id}/diff`、调度 diff/Webhook 钩子、`SCREENER_WEBHOOK_*` 配置）；回测去框架化（`backtest_service.py`/`backtest_report.py` + `screener_backtest` 任务 handler，脚本直调纯函数）；死端点（`GET /runs/{id}/export` CSV 导出、`POST /runs/{id}/watchlist` 自选推送 + `screener/actions.py`——前端「自选」按钮一并移除）；历史排查脚本 15 个归档 `backend/tools/archive/`（`_db.py` 留原地，archive 内复制一份）。**更正**：本条原记「删 `core/llm_usage.py`」——实际当时保留（知识库问答共用），2026-11-26 六次简化 E1（知识库问答退役）才真正删除。
  - **运行链路现状**: compose → 确定性初筛 + fact_checks 三检查器 → 确定性判定落 `ScreenerJudgement`（`_auto_pass_judgement` 改造为确定性生成器，历史明细不空）→ 三段报告（量化筛选/事实检查/不推荐与存疑原因）→ `latest-report`。**零 LLM**（知识库问答除外），单轮目标 ≤2 分钟。`ScreenerJudgement` 表与 ORM 保留（历史运行明细仍可查）。
  - **测试规模**: 由二次瘦身后的 ~390 用例降至 ~330 用例（judge/diff/notify/backtest service/actions 用例随代码删除）。既有失败豁免：`test_announcement_date_filters_future_data`、`test_presets_union_with_financials`、`test_snippet_hit_with_citation_kept`、`test_skips_when_metric_present`、document/knowledge 4 个 Ollama 环境失败。
  - **文档**: README/USAGE/backend+frontend README/tools README 已按「三段报告、零 LLM、直调纯函数落 JSON、无 CSV/Webhook」口径同步。
- **2026-11-25（二次瘦身完成 — 价值推荐聚焦）**:
  - **删除**: 组合构建/保存/再平衡（`screener/portfolio.py`/`rebalance.py` + `/portfolios` 端点，表保留）；推荐后表现跟踪与表现快照（`screener/performance.py`、`performance_snapshots`、`performance_snapshot` 定时任务）；回测交互路由（`/backtests*` API + 前端回测卡片——引擎 `backtest*.py` 保留，运行入口改脚本 `tools/run_backtest_queue.py`）；freeform 自由文本模式（预设为唯一运行入口，`mode` 固定 `presets`）；运行取消（`POST /runs/{id}/cancel` + `cancel.py` + `cancelling/cancelled` 状态）；近似命中（`evaluate_near_misses`）；预设只读化（含自建，规则改动走种子脚本）。前端收缩为价值推荐清单视图：Knowledge 页、PresetManager、ReportCharts 已删。
  - **新增**: ①事实检查确定性化 `screener/fact_checks.py`——审计意见（KB 检索+关键词）、诉讼/处罚（KB 检索命中即 fail）、现金覆盖（财务指标计算）三检查器，judge 调 LLM 前执行，任一 fail→reject、not_found→insufficient（优先级 reject > insufficient > LLM），LLM 只收叙事类标准；seeds.py 深度价值/金融价值 qualitative 改为结构化 fact_check 条目；新增 `test_fact_checks.py`。②报告改四段投资理由结构（量化筛选数值+行业分位 → 事实检查 → 年报证据 → 不推荐/存疑原因）。③`GET /api/v1/screener/latest-report` 最近报告指针（404 优雅降级）。
  - **测试状态**: 全量 pytest 除 3 个既有失败（`test_announcement_date_filters_future_data`、`test_presets_union_with_financials`、`test_snippet_hit_with_citation_kept`）外全绿；前端 `npm run build`（vue-tsc 闸）绿；改动文件 ruff 通过。文档（README×4 + USAGE + tools/README + 本文件）已同步。
  - **后续立项候选**: LLM 调用优化（结果缓存 + top N 截断）；测试提速（service 级测试 + TRUNCATE）。
- **2026-10-25（行情收官 + 回测链路打通 + 首份成绩单）**:
  - **行情**: 主板 2,111/2,111 全覆盖（≥200 根 2,099，其余 12 只为 2025-26 新股），全库 5,156 只 ≥200 根、1,137 万行。采集支持 `--shard i/n` 分片并行（6 进程），`fail` 记录不再永久跳过（可重试）。12 只新股永远 <200 根，重跑会空转，无需再采集。
  - **历史推荐票补采**: `tools/ingest_recommended.py`，覆盖 183 只历史推荐票中 48 只主板清单外的票（002/300/301/688/001）。
  - **回测修复 9 个 bug**（此前每次都被“BACKTEST_MYSQL_URL 未配置”提前挡下）: ①handler 启动注册 ②`uuid` 未导入 ③`select` 未导入 ④`_AKSHARE_PROLOGUE` 从 `market.akshare_executor` 误导入（应在 `screener.ingest`）⑤总股本走风控中的东财接口 → 改外部库 `stock_value_entity` 快照优先 ⑥票池误用本地活跃公司（种子数据是 8 只美股）→ 活跃票池 <100 只时改用外部库全市场 symbol ⑦历史财务补拉漏资产负债表/现金流 → 补 `ingest_marketwide_zcfz/xjll`，完整性判定要求 eps+total_assets+operating_cash_flow+F10 标记 ⑧PIT 公告日口径错误：东财 yjbb「最新公告日期」是滚动最新值，历史期会被后续期公告日污染 → 改为**法定披露截止日口径**（公告日钳制到截止日）⑨回测缺行业隔离：直接调 `evaluate_quant_rules` 绕过实盘 `compose` 的 scope 过滤 → `select_portfolio` 增加 `scope`（style_tag 为 financial/bank/insurance 则只选对应金融子行业，其余按 industrial 排除金融股），快照行补 `industry`（`market.stock_industry`）。
  - **性能**: `fetch_all_tickers` 原在 1,600 万行表做 DISTINCT（公共库上数分钟）→ 改用 `stock_name_entity`（5,386 只，毫秒级）+ 进程内缓存。
  - **财务数据**: 2023Q3–2026Q2 共 9 个报告期 × 32 指标齐全（yjbb+资产负债表+现金流+F10 四类 loader）。
  - **首份有效回测成绩**（3 年 / 9 个季度调仓期 / 全市场 / 含成本 / 基准 CSI300 +6.39% CAGR）: 高成长 CAGR +23.84%（超额 +17.45%，Sharpe 0.59，两段一致跑赢）；金融价值 +16.01%（超额 +9.61%，Sharpe 0.90，Sortino 1.71，回撤 -11.88%，两段一致跑赢）；周期反转 +2.65%（超额 -3.74%）；深度价值 -1.31%（-7.70%）；核心资产 -8.37%（-14.77%）；GARP -16.37%（-22.76%，胜率 0%，回撤 -33%）。全部 6 套 × 9 期无空仓。
  - **工具**: `tools/run_backtest_queue.py`（6 套预设排队）、`prefill_periods.py`（按期补财务并验证）、`final_report.py`（成绩+持仓+分段）、`check_coverage.py`/`check_tasks.py`/`check_pg_activity.py`/`check_universe.py`。
  - **环境**: `backend/.env` 增加 `BACKTEST_MYSQL_URL=mysql://root:***@8.137.104.120:3306/akshare`（外部库 8.0.43，前复权日线 5,371 只，无财务三表）。注意 `.env` 必须保持 UTF-8（PowerShell `Add-Content` 默认 ANSI 会写坏）。
  - **5 年窗口复核（2021-10~2026-10，15 个调仓期，基准 CAGR −4.56%）**: 金融价值 +6.89%（超额 +11.45%，两段一致跑赢，**最稳健**）；深度价值 +5.60%（+10.16%，前半驱动）；周期反转 −0.87%（+3.69%）；高成长 −6.90%（−2.34%，回撤 **−59.94%**；3 年 +17.2% 超额在长窗口翻负）；核心资产 −14.92%（−10.36%，回撤 −45%）；GARP −23.61%（−19.05%，回撤 −64%，胜率 7%）。**结论：3 年排名不可靠，预设评估统一用 5 年。**
  - **阈值敏感性扫描（5 年）**: GARP `roic×0.7` / 核心资产 `roic×0.7` 结果与基准**完全一致** → roic 规则非瓶颈；GARP `roe×0.8` 超额 −19.1%→−15.2%、`pe×1.5`→−15.5%，`net_margin` 放宽反而更差（−19.25%）；核心资产 `roe×0.8`→−7.9%、`market_cap×0.33`→−8.7%。**结论：调阈值救不活质量因子，GARP/核心资产应降级或重构**。扫描后原规则已自动恢复。
  - **Ollama 恢复（2026-10-25）**: 本机已安装 Ollama（`%LOCALAPPDATA%\Programs\Ollama\ollama.exe`）并运行，模型 `bge-m3:latest`（embedding，实测 1024 维）+ `qwen3.5-q4:latest`（LLM）。**不需要 API Key**（此前 memory 里“本机无 ollama”已过时）。注意：qwen3.5-q4 是思考型模型，`num_predict` 太小会被 thinking 吃光导致空响应（应用内深判 max_tokens 3584，无此问题）。
  - **每日行情刷新修复 + 去除美股（2026-10-25）**: `core/market_sync.market_data_update` 原先只刷新 `is_active=true` 的公司（= 8 只种子美股，且 `isdigit()` 过滤后 A 股一只不剩 → A 股行情永不更新）。重写为**全市场 A 股快照日更**：新浪指数行情取最近交易日 + 新浪 Market_Center 全市场快照（~5,300 只 OHLCV）一次批量 upsert（`(ticker,date)` 唯一约束幂等），非交易日/已最新自动跳过。8 只美股已**从 `company.companies` 删除**（tags 级联、研究会话 SET NULL 保留）；调度改为 `MARKET_DATA_SCHEDULE="0 18 * * 1-5"`（收盘后写入当日 bar）。
- **2026-10-24（行情采集暂停）**: 第 71 批完成（9 成功 + 1 跳过），`ingest_progress.csv` 共 747 条记录；主板覆盖 790/2111（≥200 根日线），行情 5,122,204 行；剩余 1,321 只 ≈ 133 批。按用户要求**暂停**，明天继续。恢复命令（在 `backend/` 下）：
  `PYTHONUNBUFFERED=1 INGEST_PROGRESS_FILE=E:/ai_research_OS/ingest_progress.csv ALL_PROXY= all_proxy= PYTHONPATH=. ./.venv/Scripts/python.exe -X utf8 tools/ingest_main_board_batch.py --limit 10`
- **2026-10-24（组合再平衡）**: 新增 `screener/rebalance.py` 纯函数 + `POST /screener/portfolios/{pid}/rebalance`：按最新收盘价估算市值，与保存时的目标权重比较，输出漂移/买卖动作/股数/金额；漂移 ≤tolerance 持有，买入按整手向下取整（不足一手 `lot_blocked`），缺价回退保存价并标记 `stale_price` 且不交易。前端载入已保存组合后可「计算再平衡」。screener + financial_sync 324 passed。
- **2026-10-24（表现快照）**: 新表 `screener.performance_snapshots`（run_id/as_of 唯一，迁移 `e9f0a1b2c3d4`）：`POST /runs/{id}/performance/snapshot` 计算并保存当日快照（幂等覆盖），`GET /runs/{id}/performance/history` 查历史；`core/performance_schedule.py` 按 `PERFORMANCE_SNAPSHOT_SCHEDULE`（工作日 17:10）自动为最近 30 天运行记录，注册任务 `screener_performance_snapshot`。前端表现面板新增「记录快照」与历史快照表。screener + financial_sync 319 passed。
- **2026-10-24（数据质量面板 + 运行筛选）**: 新增 `GET /screener/data-quality`：最新财务期、7 个关键指标覆盖、A 股公司行情覆盖（≥200 根日线）、最新行情日期、知识库文档/切片数，以及知识库空/行情覆盖 <50%/财务库空告警。前端选股页新增「数据质量」卡片；历史运行增加 全部/进行中/已完成/失败/已取消 筛选。screener + financial_sync 318 passed。
- **2026-10-24（运行明细 + 逐只操作）**: 新增 `screener/actions.py` `add_to_watchlist`（推荐股/指定 ticker → `Company.is_active=True`，幂等，返回 added/already/missing，写 `screener.watchlist_added` 事件）与 `POST /screener/runs/{id}/watchlist`；前端历史表新增「明细」入口，明细面板展示逐只结论/置信度/行业/价格/理由，并对推荐股提供「送入研究」「自选」。screener + financial_sync 317 passed。
- **2026-10-24（任意两轮对比）**: `build_run_diff_data`/`build_run_diff` 新增可选 `base_run_id`，日报可对比任意已完成的运行；默认仍自动找同口径上一轮。基线不存在 404、基线=当前 422（`ScreenerDiffError`）、基线未完成返回说明。前端日报面板新增基线下拉（排除当前轮）。screener + financial_sync 313 passed。
- **2026-10-24（变化日报口径审计）**: `diff_service.rules_signature` 对 `run.rules` 做稳定哈希（忽略 `preset_names`），`_previous_run` 只匹配规则指纹一致的最近运行；同一 preset_ids 但规则被编辑时不再误用旧基线，日报标注「规则已变更，历史运行不可比」。screener + financial_sync 310 passed。
- **2026-10-24（回测分段稳健性 + 回测 UI）**: `backtest.split_sample_stats` 把调仓期对半切分输出前半/后半年化、基准、超额、回撤、胜率与 `consistent_excess`（<4 期不输出）；`compute_nav_and_stats` 汇总新增 `split_sample`，Markdown 报告新增分段表与说明。新增 `GET /screener/backtests`（最近 50 次）与 `GET /screener/backtests/{id}/report`；前端选股页新增「预设回测」卡片（选预设/年数、后台启动、汇总指标、分段表、逐年明细）。**修复两个既有后台回测 bug**：①`screener_backtest` handler 只在 `backtest_service` 被导入时注册，worker 启动前未导入 → `No handler registered`；现在 app lifespan 启动前显式导入 `screener.service`/`screener.backtest_service`。②`backtest_service.run_backtest_by_id` 使用 `uuid.UUID` 但未导入 `uuid` → 任务重试 3 次后失败。另加陈旧 pending run 收尾：对应任务已结束/不存在时标记 failed，不再永久阻塞新回测。screener + financial_sync 308 passed。**本机 live 回测仍被环境阻塞**：`backend/.env` 当前没有 `BACKTEST_MYSQL_URL`，任务以“未配置，无法拉取历史日线”失败（代码路径已由单测覆盖）。
- **2026-10-24（组合持久化）**: 新表 `screener.portfolios`（run_id/name/params/result JSONB，迁移 `d8e9f0a1b2c3`，同时把 `cancelling` 纳入活跃 run 唯一索引）；`POST /screener/runs/{id}/portfolio` 支持 `save`/`name`，新增 `GET /screener/runs/{id}/portfolios`、`GET/DELETE /screener/portfolios/{pid}`、`GET /screener/portfolios`；前端组合面板「保存」+ 已保存标签（载入/删除）。screener + financial_sync 300 passed。
- **2026-10-24（失败告警 + 调度状态/立即运行 + CSV 导出）**: run 失败（手动/定时）与定时任务自身异常经同一 Webhook 推送失败摘要；新增 `GET /screener/schedule`（cron/预设/下次运行/Webhook 只读状态）、`POST /screener/schedule/run`（持久任务 `screener_schedule`，202/409，不阻塞 HTTP）、`GET /screener/runs/{id}/export`（UTF-8 BOM CSV）。前端选股页新增「定时任务」卡片（状态/下次运行/立即运行）与历史运行「CSV」按钮。screener + financial_sync 298 passed。
- **2026-10-24（近似命中）**: 报告新增「附：近似命中（仅差 1 条规则）」：`screening.evaluate_near_misses` 找出恰好失败 1 条规则且无缺失数据的票（按市值降序前 10），union 模式经 `compose.evaluate_near_misses_by_preset` 逐预设判断去重并标注预设；不影响候选池/推荐。`_rule_hit` 重构出 `_rule_value` 复用指标取值。测试补近似命中与报告分区。
- **2026-10-24（运行取消）**: 新增 `POST /screener/runs/{id}/cancel` + `screener/cancel.py` 进程内取消事件；状态机新增 `cancelling`/`cancelled`。worker 在行情拉取后、财务补采后、进入深判前、每只深判开始前、报告生成前检查取消；`judge_candidates(should_stop=...)` 取消剩余 asyncio 任务。排队中的 run 启动时直接收尾；已结束 run 取消返回 409、重复取消幂等。前端历史运行表新增「取消」按钮，状态映射补 cancelling/cancelled。screener + financial_sync 292 passed。
- **2026-10-24（变化日报 Webhook）**: 新增 `screener/notify.py`：定时选股变化日报生成后推送群机器人摘要（企微/飞书/钉钉/通用 JSON），配置 `SCREENER_WEBHOOK_URL`/`SCREENER_WEBHOOK_FORMAT`/`SCREENER_WEBHOOK_NOTIFY_ON`（changes|always）；业务错误码与网络异常只记日志、不阻断调度。`build_run_diff_data` 额外返回变化详情供通知使用，原 `build_run_diff` 签名不变。screener + financial_sync 287 passed。
- **2026-10-24（选股 → 研究中心交接）**: 新增 `screener/handoff.py`：`POST /screener/runs/{run_id}/to-research` 把该轮推荐股（按置信度排序，默认 5 只，可传 `tickers`/`limit`）创建为研究中心会话（`auto_plan=False`，tag `["screener", run_id]`，metadata 记录 `screener_run_id`/`screener_ticker`，已创建过则跳过）；前端历史运行表新增「送入」按钮。顺带修复 `ResearchSession.tags` 类型不一致（模型注解/响应 schema 原为 dict，实际 service 存 list[str]，导致有 tags 的会话详情 500），统一为 `list[str]`（JSONB 列不变，无需迁移）。screener + financial_sync 281 passed；research 22 passed / 2 既有失败（证据继承依赖本地 LLM）。
- **2026-10-24（知识库空提示）**: 含定性标准的 run 会检查已索引文档数；为 0 时日志告警并在报告概览写明“知识库为空，定性标准会判数据不足”，并指向文档中心上传/索引流程。纯量化预设不受影响。screener + financial_sync 279 passed。
- **2026-10-24（表现基准）**: 推荐后表现接口新增沪深300 T+1 同期限收益、基准与超额列；修复 `backtest_data.fetch_index_daily` 的既有 import/解析错误（`_AKSHARE_PROLOGUE`/`_run_child` 来源错误、返回 list 被当字符串）；基准不可用时自动省略。screener + financial_sync 278 passed。实跑基准入口 2026-10-23 收盘 4105.329。
- **2026-10-24（回测风险指标）**: `compute_nav_and_stats` 新增基准 CAGR、年化超额、年化波动、Sharpe、Sortino、Calmar（季度收益年化 ×√4，无风险利率 `BACKTEST_RISK_FREE_RATE` 默认 2%）；回测报告展示全部指标；screener + financial_sync 277 passed。样例报告：CAGR 25.78%、基准年化 1.74%、超额 +24.03%、Sharpe 1.08、Sortino 2.29、Calmar 2.58。
- **2026-10-24（组合构建）**: 新增 `screener/portfolio.py` 纯函数（equal/score/confidence 加权，单票/行业上限，冲突时保留现金，不做杠杆）；API `POST /screener/runs/{id}/portfolio`；前端历史运行表新增「组合」按钮与参数面板、持仓表。screener + financial_sync 275 passed。实跑核心资产 13 推荐：等权 7.69%/只，电子行业触及 35% 上限，保留 3.5% 现金。
- **2026-10-24（行业专属指标）**: 指标库 33→42；银行侧净息差、不良贷款、贷款总额、不良率、拨备率、一级资本充足率；保险侧净投资收益率、已赚保费、偿付能力充足率；新增「银行价值」「保险价值」预设（共 8 套）；SW 一级行业把保险与券商同归“非银金融”，服务层用 F10 贷款/保费字段区分 `financial_type`，银行/保险预设只筛对应子行业；迁移 `c7d8e9f0a1b2`；screener + financial_sync 268 passed。实跑：银行预设 8 家全部银行；保险预设 5 家全部险企。
- **2026-10-24（因子深度）**: 指标库 24→33；新增 F10 直接指标 ROIC、利息保障倍数、现金比率、FCFF、现金流/营业利润、实际税率、有息负债率，以及派生 PEG、FCF 收益率；核心资产/GARP 加 `roic>10`，深度价值加 `fcf_yield>0`，高成长加 `peg<2`；F10 2026Q2 重灌 5,739 家（ROIC 5,635、FCFF 5,635、利息保障 5,367）；回测历史财务补拉加入 F10 主要指标；迁移 `b6c7d8e9f0a1`；screener + financial_sync 261 passed。实跑：核心资产 13 候选；临时 `fcf_yield>3 & peg<1.5` 预设选出 50 只。
- **2026-10-24（三态结论 + 置信度）**: `ScreenerJudgement.verdict` 新增 recommend/reject/insufficient/failed（迁移 `a5b6c7d8e9f0`）；证据守卫/资料不足/低置信度 → insufficient，显式不满足 → reject；报告拆分「未通过标准」与「数据不足」，API 透出 verdict；新增 `SCREENER_MIN_CONFIDENCE`（默认 0）。screener + financial_sync 258 passed。实跑临时护城河预设：7 候选全部 insufficient、0 推荐，报告两个分区正常。
- **2026-10-24（LLM 深判评测）**: 新增 `screener/eval/judge_cases.jsonl`（10 用例：无资料文档类、财务可验证、带资料引用、混合标准）+ `screener/judge_eval.py` + `scripts/eval_judge.py`；指标 JSON 合法率/推荐匹配/证据违规/自动降级/平均耗时，报告落 `screener/reports/eval-judge-*.md`。本地 qwen3.5-q4 实跑：10/10 JSON 合法、7/7 推荐匹配、0 证据违规、平均 9.1s。screener + financial_sync 257 passed。知识库仍为 0 文档，评测使用受控片段，不依赖生产知识库。
- **2026-10-24（行业相对排名）**: 新增 `screener/industry_ranking.py`：候选在行业内计算 ROE/营收增长/净利增长/现金流质量/PE/PB 分位（金融行业用 PE/PB/ROE），综合 `industry_score`；排序改为 得分 → 行业分位 → 市值；新增 `cap_by_industry` 单行业上限（`SCREENER_MAX_PER_INDUSTRY`，默认 8）；报告/深判上下文展示行业分位。screener + financial_sync 251 passed。实跑核心资产 13 候选，电子 5/医药 3/有色 2/其他 3，行业分位正常写入报告。
- **2026-10-24（推荐后表现跟踪）**: 新增 `screener/performance.py` 纯函数（1/3/6/12 月 + 当前收益）与 `performance_service.py`（T+1 收盘买入、等权汇总平均收益/胜率/样本数）；API `GET /screener/runs/{id}/performance`；前端历史运行表新增「表现」按钮与汇总/个股表；日线覆盖不足标记 `no_entry_price`。screener + financial_sync 245 passed。实跑 2026-10-22 运行：21 推荐，当前仅 4 只有本地日线（采集进行中），收益 0（10/23 为最新交易日）。
- **2026-10-24（回测 PIT + 交易费用）**: `market.financial_metrics` 新增 `announcement_date`（迁移 `f4a5b6c7d8e9`），yjbb 解析“最新公告日期”；历史 2025Q1–2026Q2 公告日覆盖 46,443/46,448（99.99%，回补脚本 `scripts/backfill_announcement_dates.py`）；回测 `_load_financials_by_period` 按公告日 ≤ 调仓日过滤（缺失公告日回退旧口径）；`compute_holding_returns` 支持 `cost_buy/cost_sell`，服务层计佣金万三 + 卖出印花税 0.05% + 单边滑点 0.1%；成交量为 0 视为停牌不可交易；回测免责声明更新；screener + financial_sync 241 passed。
- **2026-10-24（选股 P2：定时筛选 + 变化日报）**: 新增 `core/screener_schedule.py`，`SCREENER_SCHEDULE`（工作日 16:30）按 `SCREENER_SCHEDULE_PRESETS`（默认 core）运行预设，已有进行中 run 时跳过；每轮与同口径上一轮 completed run 对比（presets 用 mode/combine/preset_ids，freeform 用 criteria_hash），只输出新推荐/掉出推荐/新进候选/移出候选，Markdown 落 `screener/reports/*-diff-*.md` 并写 `screener.diff` 事件；API `GET /screener/runs/{id}/diff`；前端历史表新增「日报」按钮；手动触发 `POST /scheduler/run/screener_schedule`。screener + financial_sync 237 passed。实跑：core 13 候选，对比 17:52 基线无变化。
- **2026-10-24（选股 P1：TTM + 盈利质量）**: `valuation.py` 新增 `ttm_value`（上年年报 + 本期累计 − 上年同期；历史期缺失回退单期年化），PE/PS 改用 TTM；新增 `cfo_to_ni`（TTM 现金流/净利润）、`cfo_to_revenue`、`accrual_ratio`（应计比率）三个质量指标；指标库 21→24；核心资产/GARP 加 `cfo_to_ni>0.8`、深度价值 `>0.7`、高成长 `>0.5`；回补 2025Q1–Q4 财务（`scripts/backfill_financial_periods.py`）；迁移 `e3f4a5b6c7d8`；screener 232 passed。实跑：核心资产候选 18→13；临时质量预设 `cfo_to_ni>1.2 & pe<20` 选出 50 只；茅台 cfo_to_ni 1.46、应计 -12.2%。
- **2026-10-24（选股 P0：股票池卫生 + 行业隔离）**: ①`pool.py` 入口统一过滤 ST/*ST/退市、停牌/无行情、换手率<0.05%、市值<10亿，报告新增「股票池卫生过滤」统计（实跑排除 ST 196 只、停牌 3 只）；②新增 `market.stock_industry` 表（迁移 `c1d2e3f4a5b6`），申万一级 31 行业为主 + 新浪补缺，共 5,663 只（主板 2111/2111），候选携带 industry/sector，报告/深判上下文展示行业；③行业隔离：工业预设自动排除金融股，新增内置「金融价值」预设（pb<1.5、pe<10、roe>8、市值>100亿，迁移 `d2e3f4a5b6c7`），金融预设只选银行/非银金融；④screener 测试 226 passed。实跑：核心资产 18 候选全部 industrial；金融临时预设 50 候选全部银行/非银金融。
- **2026-10-24（Screener 优化 5 阶段）**: ①深判 `max_tokens` 1024→2560（截断重试 3584+压缩提示），上下文金额统一亿/万、比率带单位，净利润/ROE/毛利率越界加异常提示，报告市值/价格格式化；②freeform 指标白名单对齐真实入库指标（移除 gross_profit/operating_profit/rd_expense/total_equity），无数据指标自动降级为定性条目，所需指标全市场零覆盖时 run 显式失败；新增 `value_unit`（元/万/亿/%/倍）服务端换算，修掉“100亿→100”单位错误；③深判接入 KnowledgeService 检索（hybrid、无 reranker），新增确定性证据守卫：无资料时文档类命中降级、财务类要求 evidence 含数字、有资料必须引用 `[n]`，任一条降级即 recommend=False 且置信度≤0.4；无定性标准时跳过 LLM（auto-pass）；④状态分阶段提交（screening/judging/completed 可见）、前端自动接管进行中 run、union 收集缺失数据名单、预设报告补个股理由、标准条目前缀归一化去重；触发后立即提交 run 行（修 POST→GET 404 竞态）；⑤新增 PE/PB/PS 派生估值（市值/年化净利、市值/净资产、市值/年化营收）与内置预设估值条件（深度价值 pe<25/pb<3，GARP pe<40，周期反转 pb<2.5）；`core/financial_sync.py` 挂工作日 3:15 财务数据刷新。迁移 head `b7c8d9e0f1a2`；全量 391 passed / 2 failed / 2 skipped（失败为既有 research 证据继承依赖本地 LLM 结构化输出问题），screener + financial_sync 专项 214 passed，前端 build 绿。A股主板行情采集累计 259/2111 只（1,822,820 行），按 10 只/批后台续采。**注意**：知识库当前 0 文档，含定性标准的四套预设会稳定 0 推荐（数据不足），核心资产/纯量化预设正常。
- **2026-10-23（Screener 预设回测 MVP + A股主板数据采集）**: `POST /screener/backtests`（preset_id + years 1-10，409 防并发）+ `GET /screener/backtests/{id}`。数据层 `backtest_data.py`：外部 MySQL 前复权日线（`BACKTEST_MYSQL_URL` 仅存 .env；同票同日重复行去重；本地 `market.stock_prices` 加 (ticker,date) 唯一约束、幂等灌库）+ 历史财务缺失期按需补拉（SAVEPOINT 隔离）+ 沪深300 基准。核心 `backtest.py` 纯函数：调仓日 = 披露截止日后首个交易日、**4 月调仓统一用上一年年报**（无未来函数）、停牌收益 0 标注、净值/CAGR/最大回撤/年度胜率。编排 `backtest_service.py`（状态机 pending→running→completed/failed，持久任务 `screener_backtest`）+ `backtest_report.py`（Markdown 报告含免责声明：未计费用、近似市值、幸存者偏差）。result 形状 `{summary, yearly}`。迁移 `f7a9c3e1b5d2` + `a1b2c3d4e5f6`。票池本地空时取外部库 distinct symbol（含退市票）。**日线拉取为逐只「边拉边灌」模式**（单票一次查询 ~1200 行、立即落库 commit，本地表行数即真实进度；≥200 根视为完整可断点续传；单票瞬时网络错误重试 3 次退避；全市场 ~18 分钟）。测试：models 2/2 + data 7/7 + core 12/12 通过，api 2/3（1 个待查）、回归 screener_api 5/5；端到端真实冒烟完成度 ~4%（5273 只拉取正常，整体验证待后续重跑）。
- **2026-10-23（A股主板数据采集）**: 通过 akshare 新浪源获取全市场 A 股 5,576 只（sz:2,906 / sh:2,317 / bj:353），其中主板 2,111 只（沪市主板 1,700 + 深市主板 411）。股票代码已批量落库 `company.companies`（is_active=false, priority=999，2,111 条）。行情采集脚本 `ingest_main_board_batch.py` 支持分批（--limit N）、中断恢复（自动跳过已有 >=200 行的股票），每只约 40–60 秒。当前已采集 **94 只**（约 653,003 行，1991–2026-10-23），覆盖 000001–000166 及 600036/600276/600519 等。美股（yfinance）需代理，本地无法直连。
- **2026-10-22（Screener 数据补全）**: F10 主要指标全市场采集（`RPT_F10_FINANCE_MAINFINADATA`：`LD`/`SD`/`TOAZZL`/`CHZZL`/`YSZKZZL`/`EPSJB` + 营收/净利同比，A 股前缀过滤）；yjbb 补 eps/营收同比/净利同比映射；新增 revenue_growth / net_income_growth 指标与迁移 `e2b6f4a8c9d1`；高成长预设改用营收/净利同比（>20%）；报告概览标注财务数据截至。实跑：深度价值 50 候选/21 推荐，高成长 106 候选；current_ratio/quick_ratio 覆盖 98.2%。全套 305 passed / 2 failed（research 证据继承依赖真实 light-tier LLM 的预存环境问题，非本次改动）。
- **2026-10-21**: LLM 智能选股器（Screener）。新模块 `backend/screener/`：用户维护 `screener/criteria.md` 自然语言标准，`POST /screener/runs` 手动触发 → LLM 翻译标准（`ScreenerRule` doc_hash 缓存）→ 确定性初筛（akshare 全市场快照 `stock_zh_a_spot_em` + 股票池过滤 + 量化规则）→ LLM 逐只深判（单只失败隔离，落 `ScreenerJudgement` 备将来回测）→ Markdown 报告（`screener/reports/`，含标准吻合度逐条说明）。新表 screener.screener_runs/judgements/rules（迁移 `b5d2f8a3c6e1`，head）。前端 `/screener` 页（标准编辑 + 触发 + 报告渲染）。v1 不接知识库检索与定时触发；模拟盘明确排除（用户手动）。
- **2026-10-16**: 跨会话证据继承。auto-gather 第 6 步带入同公司已完成会话证据（`_select_and_inherit`，上限 10 条 + 去重 + 幂等，不走 LLM 二次分类）；Evidence 新列 `inherited_from_session_id`（迁移 `a9c4d7e2f1b8`）；前端「📥 历史已核实」徽标跳原会话。auto_gather 响应新增 inherited_added。
- **2026-10-15**: 比率层 + PE/PB 历史分位 + 覆盖矩阵定性维度。新增 `market/ratio_service.py`（compute_ratios/percentile_rank 纯函数 + RatioService + build_ratio_block 报告区块）、新表 `market.valuation_history`（估值历史，PE/PB 分位源，akshare `stock_a_indicator_lg` 兜底采集）、`GET /market/ratios/{ticker}[/valuation-percentile]` 端点、公司详情页比率卡片、覆盖矩阵定性覆盖维度（row.qualitative，年报正文 mda/risk 切片）+ Market.vue 定性列。迁移 head `f3a8c2e1b7d9`。回归 168 passed / 4 failed（均预存 Ollama embeddings 环境依赖）。
- **2026-10-14（瘦身）**: 分析师评价驱动的功能瘦身。**删**: 旧晨报全链路（core/brief_generator.py + core/morning_brief.py + scheduler 任务 + dashboard /brief /generate-brief 路由 + Dashboard/System 前端卡，给"差异日报"让路）；macro_indicators 表（有表无链路死数据，模型+domain entry+迁移 drop）；RAG 评估脚本（scripts/eval_retrieval.py + eval_classifier.py）；AI 中心摘要/提取（/ai/summarize /extract + service 方法 + 前端演示卡；保留 prompt_templates 表 + /ai/generate 模板执行 + /ai/usage——knowledge_ask 覆盖机制依赖模板表）。迁移 e8a2c4f6b9d1。公司中心/观察引擎/Portfolio 后端经依赖分析保留（承重墙）。
- **2026-10-14**: 数据分工原则落地（接口管"数"，PDF 管"事"）。**完成**: ② 文档 chunk content_type 打标（document/content_classifier.py 纯函数 + chunk 列 + Qdrant payload + /knowledge/search?content_type= 过滤，BM25 sparse 过滤顺带修复了原 doc_type 参数未生效的缺口）；③ 报告双轨（Evidence 加 content_nature 列，LLM 批量分类带 nature，report prompt 双轨规则，证据条目带 [ev:id]，ResearchDetail.vue 报告内联引用可点击回跳证据卡+高亮）；④ structured_facts 交叉验证（research/fact_validator.py 纯函数，偏差≥10% → Observation(attention) 口径差异事件）；① 报告 prompt 规则"数字只准用已核实事实/Market 区块"。迁移 d5e7a9c1b3f4（chunk content_type + evidence content_nature）。新增单测 test_content_classifier(7) + test_fact_validator(9)。测试 150 passed / 5 failed（既有环境：无 Ollama embeddings；本机 jieba 装的是残缺 0.34 版无 lcut，BM25 不可用，待修环境）。前端 build+vue-tsc 绿。
- **2026-10-13**: 分析师优化方案（先砍后补）。**砍**: AI 工作流（drop ai_workflows 表，0d04258）、akshare MySQL 镜像层（A股改 akshare 子进程直连，bac6cf3）、合成数据种子脚本（10e324b）。**补**: 数据覆盖矩阵（ae90779 + 单测 c3ef444）。另: 迁移补齐 morning_briefs/observations（8208cea）、LLM 切 DeepSeek 云端并完成分类评测（deepseek-chat 15/15=100% vs 关键词基线 26.7%）、plan_type 贯通快速研究（67a138f）、token 用量统计、period_compare（YoY/QoQ/同业中位）、ReportCharts 可视化、start-dev.cmd 一键启动、三份文档架构同步（5894dda）。全套测试 132 passed / 5 failed（失败均为无 Ollama embeddings 的环境依赖）。
- **2026-08-05**: 修 K 线刷新不更新（PRICE_STALE_DAYS 陈旧镜像问题，该问题已随 MySQL 层移除而消失）。
- **2026-08-04**: 目录与模块清理，测试 125 passed。

## 现行快照（2026-12-22 更新）

> 2026-10-25 及更早的完成度/下一步/复盘/环境快照已移入 `memory/archive/ai-research-os-session-2026-10-snapshot.md`（已过时，仅供回溯）。

### 定位与架构
- 个人价值投资清单生成器（单用户本地、无认证）；FastAPI `:8000` + Vue 3/Vite `:5173`；PostgreSQL 多 schema（`market`/`core`/`screener`）+ Redis `:6380`；**全系统零 LLM、零 embedding、零向量库**（2026-12-22 起）。
- 核心链路：presets 触发 → `pool` 卫生过滤 → 确定性初筛（49 指标，行业隔离 + 行业相对排名）→ `fact_checks`（财务五项：cash_coverage/pledge_ratio/receivable_divergence/inventory_divergence/goodwill_ratio，三态 verdict）→ 三段 Markdown 报告。
- 调度 5 个 job：`market_data_update` / `financial_data_update` / `screener_schedule`（默认 `financial,value`）/ `outcomes_backfill` / `pledge_snapshot`。

### 数据与迁移现状（2026-12-16 完成）
- `market.stock_prices`：13,817,300 行 / 5,279 只（含 57 只退市票），2010-01-04 ~ 2026-12-11；`close` 不复权 / `adjusted_close` 后复权 / `outstanding_share` 流通股本。
- 回测口径：双口径结算、覆盖率闸门 90%、起始日闸门 2010-09-01、基准 H00300 全收益、逐日流通股本市值、总市值 = close × PIT 总股本（`net_income/eps` 反推）、卫生过滤（停牌/低换手/小市值/次新/退市）、行业历史 `stock_industry_history`（12,944 条，`industry_on(rdate)`）。
- 迁移 head：`e6d2a8b4c1f3`（44 版本线性链；2026-12-22 删 company/document/knowledge schema 与预设清理）；4 张 screener 遗留表 2026-12-22 以迁移删除，删前备份 `backups/legacy_screener_tables_*.json`；历史遗留表备份 `backups/legacy_tables_20261216.json`。
- 年报知识库：已随 2026-12-22 下线删除（原 103 份 / 55,135 切片）。

### 环境要点（本机 Windows）
- 启动：`start-dev.cmd`（docker + 后端 + 前端）；后端必须带 `--reload`（Windows Proactor 事件循环 WinError 64）。
- 测试：`cd backend && .venv\Scripts\python -m pytest -q`；conftest 自动建 `airesearch_test` 库并拒绝开发库，无 Qdrant/embedding 依赖；**测试与实盘运行不要并发**（2026-12-22：413 passed, 2 skipped）。
- 前端类型检查闸门：`cd frontend && npm run build`（vue-tsc -b）。
- ruff 只对改动文件跑（全仓历史债勿动）。

### 已知缺口（ARCHITECTURE §9）
1. 历史 ST 过滤缺失（akshare 无带日期沪市曾用名）
2. 2013 年前旧行业代码未映射（88.7% 有行业名，回退当前行业轻微前视）
3. A+H 流通市值低估 10~20%（已拍板接受）
4. 估值规则分位数化（硬编码绝对阈值，`industry_ranking` 数据已有）
5. akshare 子进程无超时控制（建议改 httpx 直连）

### 下一步候选
- **WP-F**：用修复后的可信口径重跑 8 套预设回测，重裁 `PRESET_EVIDENCE` 与定时默认预设。
- 历史 ST 过滤 + 退市票覆盖核对；akshare 子进程超时控制（详见 ARCHITECTURE §9）。

## 相关文档
- **启动命令** → [`USAGE.md`](../USAGE.md)「服务启动与停止」
- **架构与配置** → [`docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md)、[`backend/README.md`](../backend/README.md)
