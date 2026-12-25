# 架构优化 P1-1（2026-12-25）：数据源解耦与数据契约

> **For agentic workers:** 按任务逐项执行；每项完成即时勾选并运行对应验证。涉及新增表/迁移/行为变更的待确认项须先经用户拍板。提交按项目规范：先给用户过目提交信息，再本地 `git commit`（不推送；本轮累积提交，稍后由用户统一推送）。

**Goal:** 外部数据源失败可复盘、可降级；选股运行不再实时依赖外网；数据源可替换。具体落地：价格溯源列、原始落库（raw landing）+ `ingest_runs` 审计、纯函数数据契约、全市场快照本地表与选股读本地、`market/sources/` 适配器接缝。

**Architecture:** 不改设计信条：`market` 数字唯一事实源、`screener` 确定性规则零 LLM、依赖只向上（`core ← market ← screener`）。采集写入统一走「取数 → 契约校验 → 原始落盘 + 记 ingest_runs → 校验通过才发布到消费表」；校验失败只写 `data_freshness` error 与 `ingest_runs` rejected，不发布到消费表。`screener` 不再内嵌外部抓取脚本，只读 `market` 层已落库数据。

**Tech Stack:** FastAPI + SQLAlchemy/Alembic + APScheduler + pytest（后端）；PostgreSQL 16 + Redis :6380（Docker）；无新增第三方依赖。

**Spec:** `docs/plan/2026-12-25-p0-quality-gate-and-optimization.md` §5 P1-1（范围与验收口径）；`docs/plan/2026-12-23-s4-backtest-and-remaining.md` 待确认项 3（`source` / `adj_type` 溯源列）。

**基线状态（2026-12-25，P0 收口后核实）：**
- `main` 分支，HEAD `8acf501`，领先远端 4 个提交（未推送）；工作区干净。
- Alembic 单 head：`a9b8c7d6e5f4`（线性 49 版本）。
- 测试基线：全量 **535 passed, 2 skipped**；fast **246 passed / 2 skipped / 289 deselected**。
- 当前外部取数入口：`market/price_snapshot.py::_fetch_snapshot`（httpx，全市场 OHLCV 快照，日更管道用）、`screener/screening.py::_SPOT_CODE` + `fetch_market_spot`（rs 脚本经子进程，选股每次实时抓取 + Redis 缓存）、`screener/ingest.py::fetch_*_raw`（akshare/东财，财务 6 数据集）、`market/price_history.py`（新浪历史日线子进程）。

---

## 1. 待确认项（进入执行前请拍板）

1. **原始落库形态**：文件落盘 `backend/data/raw/<source>/<dataset>/<trade_date>/<fetched_at>.json.gz`（`.gitignore` 忽略 `backend/data/raw/`）+ 元数据落 `market.ingest_runs`（路径/大小/行数/content_hash）；保留策略 90 天（`RAW_RETENTION_DAYS`，提供 `tools/prune_raw_landing.py` 手动清理 + 日更管道成功后顺带清理）。**不采用** DB 大字段表（避免把每次全市场几 MB JSON 塞进主库备份）。是否确认？（推荐：确认）
   - 例外：历史日线批量采集（`fetch_daily_from_sina` 每批 25 票 × 全历史，单批响应可达数十 MB）**不写原始文件**，只写 `ingest_runs` 行（source/dataset/trade_date/row_count/status/error）；原因与口径写入文档。快照 + 财务 6 数据集写原始文件。
2. **新增 schema 变更（2 个线性迁移，均先经确认后执行）**：
   - 迁移 1（Task A，`down_revision = a9b8c7d6e5f4`）：`market.stock_prices` 增加 `source VARCHAR(16) NOT NULL DEFAULT 'sina'`、`adj_type VARCHAR(16) NOT NULL DEFAULT 'raw+hfq'`（存量行由默认值回填）。
   - 迁移 2（Task C+D，接迁移 1 之后）：新增 `market.ingest_runs`、`market.stock_snapshot`（唯一 `(trade_date, ticker)`，左前缀覆盖按日期查询，不另建冗余索引）。
   - 是否确认？（推荐：确认；迁移只加列/建表，不改历史数据，`downgrade` 可逆）
3. **全市场快照统一入口**：日更管道 `market_data_update` 的全市场快照抓取（`market/price_snapshot.py::_fetch_snapshot`，httpx 直连新浪 Market_Center）扩展解析 `name / turnover / market_cap / float_market_cap` 字段，同一事务里同时写 `stock_prices`（OHLCV）与 `stock_snapshot`（选股用）；**删除** `screener/screening.py` 的 `_SPOT_CODE` 内嵌脚本、`fetch_market_spot` 外网抓取与 Redis 快照缓存（`_spot_cache_key` / `_get_cache` / `_SPOT_CACHE_*`）；选股改为读 `market.stock_snapshot` 最近交易日，无快照时显式抛 `DataSourceError`（不静默回退外网）。是否确认？（推荐：确认；理由：同一接口同一数据，双抓取器只会漂移；`_SPOT_CODE` 删除即彻底消除代码内嵌 Python 字符串）
   - 升级后首次使用：`stock_snapshot` 为空，需手动触发一次行情日更（`POST /api/v1/scheduler/run/market_data_update` 或等 18:00 管道）后选股可用；写入 `USAGE.md` 故障排查与 `backend/README.md`。
4. **数据契约阈值**（`market/contracts.py` 常量，纯函数可单测；实跑首日若某一项误报，按实际数据修正阈值并在计划记录原因，**不得**为过闸门调低到掩盖残缺）：
   - 最小行数 `DATASET_MIN_ROWS`：`market_snapshot=1000`、`yjbb=1000`、`zcfz=1000`、`xjll=1000`、`main_finance=1000`、`sy=200`、`fhps=200`。
   - `market_snapshot`：ticker 匹配 `^[036]\d{5}$` 比例 ≥ 99%；重复 ticker 数 = 0；每行 `close > 0`；`name / turnover / market_cap / float_market_cap / outstanding_share` 非空覆盖率 ≥ 90%（`market_cap` 非空时须 > 0；`turnover` 非空时须 ≥ 0）。
   - 财务 6 数据集：ticker 列（`yjbb/zcfz/xjll/sy`: `股票代码`；`fhps`: `代码`；`main_finance`: `SECURITY_CODE`）非空且 6 位数字比例 ≥ 99%；重复 ticker 比例 ≤ 5%；行数 ≥ 阈值。
   - 历史日线单票 `validate_price_bars`：非空、日期严格递增无重复、`close > 0`、`adjusted_close`（非空时）> 0、`volume`（非空时）≥ 0、`high >= low`（均非空时）。
   - 是否确认？（推荐：确认）
5. **适配器接缝范围**：新增 `backend/market/sources/`（`base.py` = `SourcePayload` + `SourceAdapter` 协议；`sina.py` = 唯一真实适配器；`registry.py` = `SOURCE_PRIORITY` + `fetch_with_fallback`）。本轮只接入真实存在的 `sina`（全市场快照），**不造假 eastmoney 适配器**；`fetch_with_fallback` 用纯函数单测覆盖「主源失败 → 次源成功 / 全失败返回错误清单」，后续新增源只需加模块并登记优先级。是否确认？（推荐：确认）

---

## 2. 目标数据流与失败语义（设计固化）

```
market_data_update（日更管道）
  │  fetch_with_fallback("market_snapshot") → sina 适配器 → _fetch_snapshot(httpx)
  ▼
raw_landing.write_raw_payload(source=sina, dataset=market_snapshot, trade_date=target, rows)
  ▼
validate_market_snapshot(rows) ──失败──► ingest_runs(status=rejected, error) + freshness(error)，不发布
  │通过
  ▼
单事务发布：stock_prices upsert（source/adj_type）+ adjusted_close 回填
           + stock_snapshot upsert（同日重跑覆盖）
           + ingest_runs(status=ok, row_count, content_hash, file_path) + freshness(ok)
  ▼
选股 run_screener：读 market.stock_snapshot 最新 trade_date（SQL 一次查询）→ 报告标注“快照交易日”

financial_data_update（财务 3 族）
  │  fetch_*_raw（akshare/东财）
  ▼
raw_landing.write_raw_payload(source=eastmoney, dataset=yjbb|zcfz|xjll|sy|fhps|main_finance, trade_date=report_date, raw)
  ▼
validate_financial_rows(dataset, raw) ──失败──► raise ValueError → financial_sync 记该族 failed + freshness error；ingest_runs=rejected；不发布
  │通过
  ▼
解析 → upsert_metrics_batch（原逻辑不变）→ ingest_runs=ok
```

- `raw_landing` / `ingest_runs` 写入均为「尽力而为」：落盘或审计写失败只 `logger.warning`，不掩盖主流程（但契约校验失败必须阻断发布）。
- `ingest_runs` 用独立短事务（`managed_session`）写入已完成行（含 started_at / finished_at），避免与数据事务/SAVEPOINT 耦合。
- 选股运行中的按需财务补采（`screener/service.py::_ensure_market_data`）**本轮保留原语义**（缺指标时才调 `ingest_marketwide_*`，失败降级为缺数据）；断网验收用已入库完整财务 + 快照证明全链路零外网调用，不改变实时补采行为。

---

## 3. 任务分解

> 并行策略：**Task A 与 Task B 无共享文件，可并行**（各在一个子代理/独立会话中执行；禁止并发 pytest）；C → D → E 串行（均涉及 `market/models.py` / `pipeline/market_sync.py` / 迁移链，不并行）；F 收口串行。

### Task P1-1-A：价格溯源列 `source` / `adj_type`

**Files:**
- Modify: `backend/market/models.py`（`StockPrice` 加两列）
- Create: `backend/alembic/versions/<rev1>_stock_price_source_adj_type.py`（`down_revision = "a9b8c7d6e5f4"`）
- Modify: `backend/market/domain.py`（`PriceEntry` 加 `source` / `adj_type`，补 `from_model` / `from_row` / `to_model` / `as_dict`）
- Modify: `backend/market/repositories.py`（`PriceRepository.upsert` payload 带两列）
- Modify: `backend/market/price_history.py`（`sync_daily_to_pg` payload 带两列，默认 `sina` / `raw+hfq`）
- Modify: `backend/market/price_snapshot.py`（`_fetch_snapshot` 行带 `source`/`adj_type` 或在 `market_sync` 组装 payload 时补；**约定**：模型列有 ORM default，`price_snapshot` 抓取行不加源列，统一由落库层填）
- Modify: `backend/pipeline/market_sync.py`（`_upsert_price_batches` payload/set_ 带两列）
- Modify: `backend/screener/price_staging.py`（`COPY_COLUMNS` 加 `source` / `adj_type`；`to_records` 追加 `b.get("source", "sina")` / `b.get("adj_type", "raw+hfq")`）
- Test: `backend/tests/test_price_provenance.py`（新建，fast 纯函数用例：`PriceEntry` 默认值与映射、`price_staging.to_records` 与 `COPY_COLUMNS` 顺序/长度一致）；`backend/tests/test_market_repositories.py`（DB 用例：upsert 后行内 `source='sina'`、`adj_type='raw+hfq'`）；`backend/tests/test_market_sync.py`（既有 upsert 测试断言两列默认值；注意 `test_bulk_upsert_chunks_large_snapshot` 的参数计数注释更新：12 列/行 → 每批 1000 行 12,000 参数仍 < 32767）

**Interfaces:**
- `StockPrice.source: Mapped[str]`（`String(16)`，`nullable=False`，`default="sina"`，`server_default="sina"`）
- `StockPrice.adj_type: Mapped[str]`（`String(16)`，`nullable=False`，`default="raw+hfq"`，`server_default="raw+hfq"`）
- `PriceEntry.source: str = "sina"`、`PriceEntry.adj_type: str = "raw+hfq"`

- [x] **Step 1（TDD RED）** 新建 `tests/test_price_provenance.py`：断言 `PriceEntry(date=d).source == "sina"`、`adj_type == "raw+hfq"`、`as_dict()` 含两键、`PriceEntry.from_row({"date": "2026-12-25", "close": 10.0})` 默认值正确、`to_records` 返回元组长度 == `len(COPY_COLUMNS)` 且两列值正确。跑定向 pytest 确认 RED（`PriceEntry` 无字段 / `to_records` 长度不符）。
- [x] **Step 2** 改 `market/domain.py`、`market/models.py`、`market/repositories.py`、`market/price_history.py`、`pipeline/market_sync.py`、`screener/price_staging.py` 使 GREEN。
- [x] **Step 3** 新增迁移 `<rev1>`：`op.add_column("stock_prices", sa.Column("source", sa.String(16), nullable=False, server_default="sina"), schema="market")` 与 `adj_type` 同理；`downgrade` 删除两列。
- [x] **Step 4** `cd backend && PYTHONPATH=. alembic upgrade head` → `alembic heads` 单 head `<rev1>`；dev 库抽查 `SELECT source, adj_type, count(*) FROM market.stock_prices GROUP BY 1,2`（预期全部为 `sina / raw+hfq`，不要求全表 count，可 `LIMIT` 或按 `date = max(date)` 抽查）。
- [x] **Step 5** 定向 pytest：`tests/test_price_provenance.py tests/test_market_repositories.py tests/test_market_sync.py tests/test_screener_price_staging.py`；改动文件 ruff check + format。
- [x] **Step 6** 更新 `docs/ARCHITECTURE.md` 数据表说明（`stock_prices` 列清单）；在计划记录结果。

**估计：** 0.5 天。**风险：** `price_staging` 的 `column_diff` 要求 staging 表与生产表列逐字一致——迁移后再跑整表重建会自动 `LIKE` 生产表（含两列）无问题；若本机残留旧 `stock_prices_new`（非本任务范围），需按脚本自身提示处理，不自动删表。

---

### Task P1-1-B：数据契约纯函数 `market/contracts.py`（可与 Task A 并行）

**Files:**
- Create: `backend/market/contracts.py`
- Test: `backend/tests/test_market_contracts.py`（新建，全部 `pytest.mark.fast`）

**Interfaces:**
- `@dataclass(frozen=True) class ContractResult: ok: bool; errors: list[str]; stats: dict[str, float]`（`errors` 为空 ⇔ `ok=True`）
- `DATASET_MIN_ROWS: dict[str, int]`（见待确认项 4）
- `DATASET_TICKER_FIELD: dict[str, str] = {"yjbb": "股票代码", "zcfz": "股票代码", "xjll": "股票代码", "sy": "股票代码", "fhps": "代码", "main_finance": "SECURITY_CODE"}`
- `_A_SHARE_TICKER = re.compile(r"^[036]\d{5}$")`；`_ANY_A_TICKER = re.compile(r"^\d{6}$")`（财务原始行含北交所 8/9 开头，ticker 合法性只要求 6 位数字）
- `def validate_market_snapshot(rows: list[dict] | None, *, min_rows: int | None = None) -> ContractResult`
- `def validate_financial_rows(dataset: str, rows: list[dict] | None, *, min_rows: int | None = None) -> ContractResult`
- `def validate_price_bars(bars: list[dict] | None, *, min_rows: int = 1) -> ContractResult`
- 辅助：`def _ratio(numerator: int, denominator: int) -> float`（分母 0 返回 0.0）

**Step 1（TDD RED）** [x] 写测试覆盖每条失败路径（先 RED，因模块不存在）：
  - `validate_market_snapshot`：空列表 / None → `ok=False`；行数 < min_rows → `ok=False`（`min_rows=2` 传 1 行）；非法 ticker 比例 >1% → `ok=False`；重复 ticker → `ok=False`；`close <= 0` → `ok=False`；`name` 覆盖率 < 90% → `ok=False`；`market_cap <= 0` → `ok=False`；合法样本（3 行覆盖全部字段）→ `ok=True`。
  - `validate_financial_rows`：未知 dataset → `ok=False`；空/行数不足；ticker 列缺失（如 `yjbb` 样本用 `代码` 列应判 `ok=False`）；ticker 非法比例；重复 ticker 比例 > 5%；合法样本 6 数据集各一条 → `ok=True`。
  - `validate_price_bars`：空；日期非递增/重复；`close <= 0`；`adjusted_close <= 0`；负 volume；`high < low`；合法样本 → `ok=True`。
**Step 2** [x] 实现 `market/contracts.py` 至 GREEN。
**Step 3** [x] 定向 pytest `tests/test_market_contracts.py` + 改动文件 ruff。

**估计：** 0.5 天。**风险：** 阈值过严误拒真实数据 → 首日实跑观察；测试显式传 `min_rows`，不依赖生产阈值避免测试脆弱。

---

### Task P1-1-C：原始落库 + `market.ingest_runs` + 财务契约接线

**Files:**
- Create: `backend/market/raw_landing.py`
- Create: `backend/market/ingest_log.py`
- Create: `backend/alembic/versions/<rev2>_stock_snapshot_and_ingest_runs.py`（`down_revision = "<rev1>"`；与 Task D 共用本迁移，**C 先建 migration 加两张表**）
- Modify: `backend/market/models.py`（新增 `IngestRun`；与 Task D 同文件，串行）
- Modify: `backend/core/config.py`（`RAW_LANDING_DIR: str = "data/raw"`、`RAW_RETENTION_DAYS: int = 90`；相对路径按 `backend/` 目录解析）
- Modify: `.gitignore`（追加 `backend/data/raw/`）
- Create: `backend/tools/prune_raw_landing.py`（CLI：`--days 90 --dry-run`，调用 `prune_raw_landing`；UTF-8 输出）
- Modify: `backend/screener/ingest.py`（6 个 `ingest_marketwide_*` 统一接入：raw 落盘 + 契约校验 + `ingest_runs`；`fetch_daily_from_sina` 仅记 `ingest_runs` 行）
- Modify: `backend/market/price_history.py`（`fetch_daily_from_sina` 每批记录 `ingest_runs`：dataset=`price_history`，不写 raw 文件）
- Test: `backend/tests/test_raw_landing.py`（fast：`tmp_path` 覆盖 `raw_root`；路径布局 `<source>/<dataset>/<trade_date>/<ts>.json.gz`；gzip 解压回原 JSON；同 payload 两次 `content_hash` 一致；`prune_raw_landing` 只删超期日期目录、保留近期）；`backend/tests/test_ingest_runs.py`（DB：`record_ingest_run` 写入成功且失败不抛；字段齐全）；`backend/tests/test_screener_ingest_contracts.py`（DB：monkeypatch `fetch_yjbb_raw` 返回空/非法 → `ingest_marketwide_yjbb` 抛 `ValueError`、`financial_metrics` 无新增、`ingest_runs` 有 rejected 行、raw 文件已落盘；合法小样本（monkeypatch `market.contracts.DATASET_MIN_ROWS["yjbb"]=1`）→ ok 行 + metrics 入库）
- Modify tests（契约阈值适配）：`backend/tests/test_screener_ingest_service.py`、`backend/tests/test_screener_ingest.py` 中直接 mock `fetch_*_raw` 返回 1–3 行的小样本，加 fixture monkeypatch `market.contracts.DATASET_MIN_ROWS` 对应数据集为 1（文档化该 fixture 仅用于单测小样本）

**Interfaces:**
- `raw_landing`:
  - `def raw_root() -> Path`（`settings.RAW_LANDING_DIR` 为相对路径时相对 `backend/`；`Path(__file__).resolve().parents[1]`）
  - `@dataclass(frozen=True) class RawArtifact: file_path: str; content_hash: str; size: int`（`file_path` 为相对 `backend/` 的 POSIX 路径，如 `data/raw/sina/market_snapshot/2026-12-15/20261215T100000Z.json.gz`）
  - `def write_raw_payload(source: str, dataset: str, trade_date: str | date, payload: object, *, fetched_at: datetime | None = None, root: Path | None = None) -> RawArtifact`（`json.dumps(ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")` → `gzip.compress(data, mtime=0)`；`content_hash = sha256(data).hexdigest()`）
  - `def prune_raw_landing(retention_days: int | None = None, *, now: date | None = None, root: Path | None = None) -> int`（删除 `<root>/<source>/<dataset>/<YYYY-MM-DD>` 中日期早于 `today - retention_days` 的目录；返回删除的日期目录数）
- `ingest_log`:
  - `async def record_ingest_run(*, source: str, dataset: str, trade_date: date | None, started_at: datetime, finished_at: datetime | None = None, status: str, row_count: int | None = None, content_hash: str | None = None, file_path: str | None = None, error_message: str | None = None) -> None`（独立 `managed_session`；异常仅 warning）
  - `INGEST_STATUS = frozenset({"running", "ok", "failed", "rejected"})`（DB 层用 String(16) 不加 CHECK，纯函数常量）
- `IngestRun` ORM（schema `market`，表 `ingest_runs`，列见 §1 待确认项 2 / 下方模型清单）：
  - `source String(16) NOT NULL`, `dataset String(32) NOT NULL`, `trade_date Date NULL`, `started_at DateTime(timezone=True) NOT NULL`, `finished_at DateTime(timezone=True) NULL`, `status String(16) NOT NULL`, `row_count Integer NULL`, `content_hash String(64) NULL`, `file_path String(512) NULL`, `error_message Text NULL` + `UUIDMixin`/`TimestampMixin`
  - `Index("ix_market_ingest_runs_dataset_trade_date", "dataset", "trade_date")`, `Index("ix_market_ingest_runs_started_at", "started_at")`
- 财务接入模式（每个 `ingest_marketwide_*` 相同）：
  ```python
  started_at = datetime.now(UTC)
  raw = await fetch_xxx_raw(date)
  try:
      artifact = write_raw_payload("eastmoney", "xxx", date, raw)
  except Exception as e:
      logger.warning(...); artifact = None
  result = validate_financial_rows("xxx", raw)
  if not result.ok:
      msg = "数据契约校验失败: " + "; ".join(result.errors)[:300]
      await record_ingest_run(..., status="rejected", row_count=len(raw or []), error_message=msg,
                              content_hash=..., file_path=..., started_at=started_at, finished_at=datetime.now(UTC))
      raise ValueError(msg)  # financial_sync 捕获 → freshness error，不发布
  ... 解析 + upsert_metrics_batch ...
  await record_ingest_run(..., status="ok", row_count=len(collected), ...)
  ```
  fetch 抛异常时：`record_ingest_run(status="failed", error_message=str(e)[:300])` 后原样抛出（`financial_sync` 已隔离）。
  - `bs_cf` 复合入口 `ingest_marketwide_bs_cf` 内各子函数各自记录（`zcfz` / `xjll` 独立 dataset）。
  - `sy` 的 `universe` 差集逻辑不变。
- `fetch_daily_from_sina`：每批在 `/ `后记录 `record_ingest_run(source="sina", dataset="price_history", trade_date=end, status="ok", row_count=n_rows, started_at=batch_started, finished_at=now)`；整批重试失败放弃时记 `status="failed"` + error；不写 raw 文件。

- [x] **Step 1（TDD RED）** 写 `tests/test_raw_landing.py`、`tests/test_ingest_runs.py`、`tests/test_screener_ingest_contracts.py`（先 RED：模块/模型不存在）。
- [x] **Step 2** 实现 `market/raw_landing.py`、`market/ingest_log.py`、`IngestRun` 模型、config 两字段、`tools/prune_raw_landing.py`、`.gitignore`。
- [x] **Step 3** 新增迁移 `<rev2>`：`op.create_table("ingest_runs", ...)` + `op.create_table("stock_snapshot", ...)`（Task D 用表一并建好，避免两次迁移；列定义见 Task D），`downgrade` 反向 drop；`alembic upgrade head` → 单 head `<rev2>`。
- [x] **Step 4** 改 `screener/ingest.py` 6 个 `ingest_marketwide_*` 统一接入（可按辅助函数 `_prepare_financial_raw(dataset, date, fetch_coro)` 抽公共段，保持各函数日志/返回语义），改 `market/price_history.py` 批级 `ingest_runs`。
- [x] **Step 5** 适配既有小样本测试（monkeypatch `DATASET_MIN_ROWS`），跑定向 pytest：`tests/test_raw_landing.py tests/test_ingest_runs.py tests/test_screener_ingest_contracts.py tests/test_screener_ingest_service.py tests/test_screener_ingest.py tests/test_financial_sync.py tests/test_screener_market_data.py tests/test_market_sync.py`；改动文件 ruff。
- [x] **Step 6** 更新 `backend/README.md`（config 新变量、raw 目录与保留策略、故障排查）与 `backend/tools/README.md`（`prune_raw_landing.py`）；计划记录结果。

**估计：** 1–1.5 天。**风险：** `fetch_daily_from_sina` 加独立 session 写入可能受测试库连接池/TRUNCATE 影响 → 必须用 `managed_session` 并在 DB 测试里覆盖；raw 落盘在 production 路径失败只告警。`test_screener_ingest_service.py` 的小样本 fixture 须逐个核对，避免超过 3 个文件的大范围改动（若需改 >5 文件，按计划边界停下汇报）。

---

### Task P1-1-D：本地快照表 + 选股读本地

**Files:**
- Modify: `backend/market/models.py`（新增 `StockSnapshot`）
- Create: `backend/market/snapshot.py`（upsert + 读取 + 转换纯函数）
- Modify: `backend/market/price_snapshot.py`（`_fetch_snapshot` 行增加 `name`、`turnover`、`market_cap`、`float_market_cap`；单位换算：`mktcap`/`nmc` 万元 × 1e4 → 元；`turnover = turnoverratio`）
- Modify: `backend/pipeline/market_sync.py`（成功事务内同步写 `stock_snapshot`；`_upsert_price_batches` 仅取 OHLCV+outstanding_share+source/adj_type 列，按新列清单显式挑选，不把快照字段带进 `stock_prices`）
- Modify: `backend/screener/screening.py`（删除 `_SPOT_CODE`、`fetch_market_spot` 外网实现/缓存；新增 `async def load_market_snapshot(db) -> tuple[list[dict], date]` 或薄委托 `market.snapshot.load_latest_snapshot`；无快照抛 `DataSourceError`）
- Modify: `backend/screener/service.py`（`spot, spot_asof = await screening.fetch_market_spot(db)`；`spot_taken_at` 改为快照交易日口径）
- Modify: `backend/screener/report.py`（快照时间文案去掉“缓存命中时为缓存采集时间”，改为本地快照交易日说明）
- Test: `backend/tests/test_market_snapshot.py`（DB：upsert 幂等/同日覆盖、`load_latest_snapshot` 只取最大交易日并按 ticker 排序、空表返回 None/抛约定异常、字段映射）；`backend/tests/test_screener_spot_cache.py`（改写为本地快照读取用例：空表报错含“行情日更”提示、有数据返回正确字段与 asof；删除外部缓存行为测试）；`backend/tests/test_screener_screening.py`（移除/迁移 `TestFetchMarketSpot` 外部抓取测试，解析/非法数值用例由 `test_market_sync.py` 覆盖）；`backend/tests/test_screener_api.py`、`backend/tests/test_screener_presets_run.py`（monkeypatch 改为 `async def _spot(db): return (SPOT, date(2026,12,15))`）；`backend/tests/test_screener_offline.py`（**验收 ①**：seed `stock_snapshot` + 财务指标；monkeypatch `market.akshare_executor._run_subprocess` 与 `httpx.AsyncClient` 抛 `AssertionError`；运行一个内置预设 run 完成且结果集与同数据基线等价）；`backend/tests/test_screener_report_spot_time.py`（文案断言随 report.py 更新）
- Modify: `backend/tests/test_market_sync.py`（`_fetch_snapshot` 断言新增字段：`name`/`turnover`/`market_cap`/`float_market_cap` 单位换算；成功日更后 `stock_snapshot` 有对应行；契约拒绝路径不写 `stock_snapshot`）

**Interfaces:**
- `StockSnapshot`（schema `market`，表 `stock_snapshot`）：
  - `ticker String(16) NOT NULL`, `trade_date Date NOT NULL`, `name String(64) NULL`, `price Float NULL`, `turnover Float NULL`, `market_cap Float NULL`, `float_market_cap Float NULL`, `source String(16) NOT NULL default "sina"`, `fetched_at DateTime(timezone=True) NOT NULL`, `id` + `created_at/updated_at`（`UUIDMixin`/`TimestampMixin`）
  - `UniqueConstraint("trade_date", "ticker", name="uq_market_stock_snapshot_date_ticker")`；schema `market`
- `market/snapshot.py`:
  - `async def upsert_stock_snapshot(session, trade_date: date, rows: list[dict], *, source: str = "sina", fetched_at: datetime | None = None) -> int`（`pg_insert(StockSnapshot).on_conflict_do_update(index_elements=["trade_date","ticker"], set_=...)`；按 1000 行分批；`rows` 键：`ticker, name, price, turnover, market_cap, float_market_cap`；`price` 取快照行 `close`）
  - `async def load_latest_snapshot(session) -> tuple[date, list[dict]] | None`（`SELECT max(trade_date) FROM market.stock_snapshot`；空返回 None；再按该日期取行映射为 `{ticker, name, price, turnover, market_cap, float_market_cap, data_asof}`，按 ticker 升序）
  - `def snapshot_rows_from_fetch(rows: list[dict], trade_date: date) -> list[dict]`（纯函数：OHLCV 抓取行 → `stock_snapshot` 行；`price = close`）
- `screener/screening.py`:
  - `async def fetch_market_spot(db: AsyncSession) -> tuple[list[dict], date]`（保留旧函数名减少调用面；内部 `load_latest_snapshot(db)`；`None` 时 `raise DataSourceError("snapshot", "本地无全市场快照（market.stock_snapshot 为空），请先运行行情日更（POST /api/v1/scheduler/run/market_data_update）")`）
  - 删除：`_SPOT_CODE`、`_SPOT_CACHE_TTL`、`_SPOT_CACHE_PREFIX`、`_spot_cache_key`、`_get_cache`、`_fetch_market_spot_raw`；`screening.py` 不再 import `run_akshare`/`json`/`asyncio`（清理未用导入）
- `service.py`：`spot, spot_asof = await screening.fetch_market_spot(db)`；`spot_taken_at = f"本地快照（交易日 {spot_asof.isoformat()}）"`；报告行改为 `- 快照时间：本地快照（交易日 YYYY-MM-DD）`（`report.py` 仅改静态后缀文案）。

- [x] **Step 1（TDD RED）** 写/改上述测试（先 RED：`load_latest_snapshot` 不存在、旧 monkeypatch 签名不匹配）。
- [x] **Step 2** 实现 `StockSnapshot` + `market/snapshot.py`；改 `price_snapshot._fetch_snapshot` 增字段；改 `market_sync` 同事务写两张表（payload 显式挑选列）并接入 `validate_market_snapshot`（`min_rows=_MIN_SNAPSHOT_ROWS` 传入，保持既有 `monkeypatch ms._MIN_SNAPSHOT_ROWS` 测试有效）+ raw 落盘（Task C 已建 `raw_landing`/`ingest_log`，此处接入：先写 raw → 校验 → 失败记录 rejected + freshness error 不发布 → 通过后发布）。
- [x] **Step 3** 改 `screening.py`、`service.py`、`report.py`，删除内嵌脚本与缓存代码；更新所有受影响测试。
- [x] **Step 4** 写并跑离线等价测试 `tests/test_screener_offline.py`（验收 ①）。
- [x] **Step 5** 跑定向 pytest：`tests/test_market_snapshot.py tests/test_screener_spot_cache.py tests/test_screener_screening.py tests/test_screener_api.py tests/test_screener_presets_run.py tests/test_screener_offline.py tests/test_screener_report_spot_time.py tests/test_market_sync.py tests/test_screener_presets_run.py`；改动文件 ruff。
- [x] **Step 6** 记录结果；更新 `docs/ARCHITECTURE.md`（选股数据流改为读本地快照，失败显式报错）。

**估计：** 1.5 天。**风险：** `market_data_update` 已有测试大量 monkeypatch `_fetch_snapshot` 返回仅含 OHLCV 字段的 `_bar()` 行——扩展字段须对缺失键容错（`row.get("name")` 等，缺失写 NULL 但契约会因覆盖率拒绝；既有成功路径测试的 mock 行需补快照字段或 `monkeypatch DATASET_MIN_ROWS`/契约通过最小字段）。逐条适配 `test_market_sync.py` 的 mock 行，**不改生产契约为 mock 让路**。

---

### Task P1-1-E：适配器接缝 `market/sources/`

**Files:**
- Create: `backend/market/sources/__init__.py`
- Create: `backend/market/sources/base.py`
- Create: `backend/market/sources/sina.py`
- Create: `backend/market/sources/registry.py`
- Modify: `backend/pipeline/market_sync.py`（快照取数改走 `fetch_with_fallback("market_snapshot", ...)`，`sina` 适配器调用 `price_snapshot._fetch_snapshot`；仍可 monkeypatch `ms._fetch_snapshot` 保持既有测试兼容）
- Test: `backend/tests/test_market_sources.py`（fast：`SourcePayload` 字段；`fetch_with_fallback` 优先首源成功；首源抛异常 → 自动尝试次源并带回错误清单；全失败返回 `(None, errors)`；`sina` 适配器构造 `SourcePayload(source="sina", dataset="market_snapshot", trade_date=..., rows=..., meta={"pages": ...})` 纯函数可测）

**Interfaces:**
- `base.py`:
  ```python
  @dataclass(frozen=True)
  class SourcePayload:
      source: str
      dataset: str
      trade_date: date | None
      rows: list[dict]
      fetched_at: datetime
      meta: dict = field(default_factory=dict)

  class SourceAdapter(Protocol):
      source: str
      async def fetch(self, dataset: str, **kwargs) -> SourcePayload: ...
  ```
- `sina.py`:
  - `SOURCE = "sina"`
  - `def build_snapshot_payload(rows: list[dict], *, trade_date: date, fetched_at: datetime | None = None, meta: dict | None = None) -> SourcePayload`
  - `def fetch_snapshot_payload(rows_fetcher: Callable[[], Awaitable[list[dict]]], *, trade_date: date) -> Awaitable[SourcePayload]` 或适配器类 `SinaSnapshotAdapter(fetcher)`（测试注入 fake fetcher；生产传 `_fetch_snapshot` 的闭包）
- `registry.py`:
  - `SOURCE_PRIORITY: dict[str, tuple[str, ...]] = {"market_snapshot": ("sina",)}`
  - `async def fetch_with_fallback(dataset: str, adapters: Mapping[str, Callable[[], Awaitable[SourcePayload]]], *, priority: Sequence[str] | None = None) -> tuple[SourcePayload | None, list[str]]`
    - 按优先级依次调用；成功即返回 `(payload, errors)`（`errors` 保留前面失败源描述，便于 `ingest_runs` 记录）；全失败返回 `(None, errors)`；未注册任何源时返回 `(None, ["未配置数据源: <dataset>"])`。
- `market_sync`：`payload, source_errors = await fetch_with_fallback("market_snapshot", {"sina": _sina_snapshot_closure}, priority=settings.MARKET_SNAPSHOT_SOURCES?)` —— 不新增配置先用常量 `SOURCE_PRIORITY`；失败沿用现有 error 语义（`freshness error`，若 `fetch_with_fallback` 吞掉异常则返回 skipped 而非 raise；**保持** 既有测试 `test_fetch_failure_records_freshness_error_and_raises` 语义：全失败时把最后一个异常 raise 出来或重抛；实现约定：`fetch_with_fallback` 返回 errors，同时 `market_sync` 在 `payload is None` 时 `raise RuntimeError("; ".join(errors))`）。

- [x] **Step 1（TDD RED）** 写 `tests/test_market_sources.py` 全失败路径/fallback 用例，确认 RED。
- [x] **Step 2** 实现 `market/sources/` 四文件并接入 `pipeline/market_sync.py`。
- [x] **Step 3** 定向 pytest：`tests/test_market_sources.py tests/test_market_sync.py`；改动 ruff。
- [x] **Step 4** 更新 `docs/ARCHITECTURE.md`（数据源接缝扩展指引：新增源 = 新模块实现适配器 + 登记 `SOURCE_PRIORITY`）与 `backend/README.md`。

**估计：** 0.5 天。**风险：** `_fetch_snapshot` 现有测试 monkeypatch 在 `ms` 模块命名空间；适配器闭包引用 `ms._fetch_snapshot`（模块全局名）即可保持 monkeypatch 生效，注意不要在模块导入时提前绑定。

---

### Task P1-1-F：文档同步与 P1-1 验收

**Files:**
- Modify: `docs/ARCHITECTURE.md`（数据流、新表、契约规则、保留策略、适配器接缝、迁移 head）
- Modify: `backend/README.md`（配置新变量、数据表、快照前提、契约失败排查、raw 目录与清理、适配器扩展）
- Modify: `USAGE.md`（选股前需先有本地快照；`/system` 或接口核对；故障排查）
- Modify: `backend/tools/README.md`（`prune_raw_landing.py`）
- Modify: `memory/ai-research-os-session.md`（现行快照：P1-1 状态、迁移 head、测试基线、下一步）
- Modify: 本计划（全部勾选 + 执行记录）

- [x] **Step 1: 验收 ①（断网等价性）** `tests/test_screener_offline.py` 通过；说明如何模拟断网（monkeypatch 执行器 + httpx）与结果等价断言。
- [x] **Step 2: 验收 ②（契约失败路径）** `tests/test_market_contracts.py` + `tests/test_screener_ingest_contracts.py` + `tests/test_market_sync.py` 契约拒绝路径覆盖（空响应、行数不足、非法价格、覆盖率低）并写 freshness error。
- [x] **Step 3: 验收 ③（质量闸门）** `powershell -NoProfile -File backend\tools\run_quality_gate.ps1 -Mode fast` 通过；最终 `-Mode full` 全量 pytest 通过（约 13–15 分钟）；改动文件 ruff check/format 通过；`alembic heads` 单 head；`git diff --check`。
- [x] **Step 4: 文档同步（验收 ④）** 保留策略与故障排查手册写入 `backend/README.md` + `USAGE.md`；`docs/ARCHITECTURE.md` / `USAGE.md` / `memory` / 本计划同步；通读 + grep 校验（无旧 `_SPOT_CODE` / `fetch_market_spot` 外网 / 旧迁移 head 残留描述）。
- [x] **Step 5: 收口** 按主题拟提交信息（迁移+溯源列 / 契约与原始落库 / 本地快照与选股解耦 / 适配器接缝 / 文档）给用户过目后本地提交，**不推送**；更新 memory 下一步 → P1-2。

**估计：** 0.5 天 + 闸门机时。

---

## 4. 执行顺序与依赖

```
Task A（溯源列） ─┐
                  ├─► Task C（raw + ingest_runs + 财务契约） ─► Task D（本地快照 + 选股读本地） ─► Task E（适配器接缝） ─► Task F（文档与验收）
Task B（契约纯函数）┘
```

- **可并行**：A 与 B（文件不相交、可各自独立验证；并发子任务最多 2 个；执行期共享 `airesearch_test` 时禁止并发跑 pytest，验证错峰或用独立库）。
- **串行**：C/D/E 共享 `market/models.py`、`pipeline/market_sync.py`、迁移链；F 依赖前序全部完成。
- 迁移链：`a9b8c7d6e5f4` → `<rev1>`（A）→ `<rev2>`（C/D），保持线性单 head。

## 5. 风险与回退

| 风险 | 影响 | 缓解 / 回退 |
|---|---|---|
| 契约阈值过严误拒真实数据（覆盖率/最小行数） | 日更/财务刷新被拒，数据不更新 | 阈值集中在 `market/contracts.py` 常量 + 实跑观察；首日若误报按实际修正并记录；失败只阻断发布并写 freshness error，不破坏旧数据 |
| `_fetch_snapshot` 扩展字段后既有 mock 行缺字段 | `test_market_sync.py` 大量用例失败 | mock 行补快照字段；契约阈值在单测 monkeypatch；不改生产契约放宽 |
| 选股改读本地快照后无快照可用 | 升级后首次选股报错 | 显式错误文案指引导入 `market_data_update`；文档/USAGE 写清前提；同日重跑 `market_data_update` 会补齐快照 |
| raw 文件写满磁盘 | 磁盘增长 | 默认保留 90 天 + `prune_raw_landing` 管道顺带清理 + 手动 CLI；历史日线不落原始文件 |
| `ingest_runs` 写失败/事务耦合 | 审计缺失或拖垮主流程 | 独立 `managed_session` 尝试写入，失败仅告警；不进入数据事务 |
| 迁移或 schema 变更影响整表重建 `price_staging` | `column_diff` 失败 | `COPY_COLUMNS`/`to_records` 同步两列；staging 表用 `LIKE` 生产表创建；不自动删旧表 |
| 删除 `fetch_market_spot` 外网路径影响外部脚本/工具 | 调用方断裂 | 先 grep 全仓调用点（已确认仅 `screener/service.py` 与测试）；`tools/archive` 不修；`market` 层仍是唯一取数入口 |

## 6. 验收标准（P1-1 出口，对应 P0 计划 §5）

- [x] ① 断网（monkeypatch 执行器返回 None/阻断请求）时，用已落库快照可完成一轮选股且结果与同交易日基线一致（`tests/test_screener_offline.py`）。
- [x] ② 契约失败路径单测覆盖（空响应、行数不足、非法价格、覆盖率低）并写 freshness error（`tests/test_market_contracts.py` / `tests/test_screener_ingest_contracts.py` / `tests/test_market_sync.py`）。
- [x] ③ 改动文件 ruff check/format、定向 pytest、`-Mode fast` 与 `-Mode full` 全量闸门通过；`alembic heads` 单 head；`git diff --check` 无空白错误。
- [x] ④ 保留策略（90 天 + `prune_raw_landing.py`）与故障排查手册写入 `backend/README.md` / `USAGE.md` / `docs/ARCHITECTURE.md`；memory 与计划同步。
- [x] ⑤ 新表与迁移均经用户确认后执行；提交按主题给用户过目后本地提交，不推送。

## 7. 执行记录

| 日期 | Task | 结果 / 证据 |
|---|---|---|
| 2026-12-25 | Task A（价格溯源列） | 迁移 `b7e4c2a9d1f6` 已升 dev 库（单 head）；定向 pytest `test_price_provenance` + `test_market_repositories` + `test_market_sync` + `test_screener_price_staging` 全绿（79 passed，含 Task B 契约测试）；改动文件 ruff check/format 通过 |
| 2026-12-25 | Task B（契约纯函数） | `market/contracts.py` + `tests/test_market_contracts.py` 已写并全绿（79 passed 含 B）；ruff 通过 |
| 2026-12-25 | Task C（raw landing + ingest_runs + 财务契约接线） | 迁移 `c4e8f2a1b9d3` 已升 dev 库（单 head，建 `market.ingest_runs` + `market.stock_snapshot`）；定向 pytest 98 passed（`test_raw_landing`/`test_ingest_runs`/`test_screener_ingest_contracts`/`test_screener_ingest_service`/`test_screener_ingest`/`test_financial_sync`/`test_screener_market_data`/`test_screener_backtest_data`），1 例既有小样本测试适配契约后重跑 12 passed；改动文件 ruff 通过；`prune_raw_landing.py --dry-run` 可运行；README/tools README 已更新 |
| 2026-12-25 | Task D（本地快照 + 选股读本地） | 定向 pytest 84 passed（`test_market_snapshot`/`test_screener_spot_cache`/`test_screener_screening`/`test_screener_offline`/`test_screener_report_spot_time`/`test_market_sync`/`test_screener_api`/`test_screener_presets_run`）；断网验收 test_screener_offline 通过（`_run_subprocess`/`httpx.AsyncClient` 调用计数 0，与基线判定结果一致）；改动文件 ruff 通过；ARCHITECTURE 已同步选股读本地快照 |
| 2026-12-25 | Task E（适配器接缝 market/sources/） | 定向 pytest 40 passed（`test_market_sources` + `test_market_sync`）；改动文件 ruff 通过；`pipeline/market_sync.py` 快照取数改走 `fetch_with_fallback("market_snapshot", ...)` → `sina.SinaSnapshotAdapter`；ARCHITECTURE/backend README 已补扩展指引 |
| 2026-12-25 | Task F（文档与 P1-1 验收） | 验收① `test_screener_offline` 通过（断网 `_run_subprocess`/`httpx.AsyncClient` 调用计数 0，结果与基线一致）；验收② `test_market_contracts` + `test_screener_ingest_contracts` + `test_market_sync` 契约失败路径（空响应/行数不足/非法价格/覆盖率低）通过；验收③ `-Mode fast -BaseRef 8acf501` EXIT=0（ruff 41 文件 PASS；pytest 280 passed, 2 skipped, 309 deselected，17.42s），`-Mode full -BaseRef 8acf501` EXIT=0（ruff PASS；pytest 589 passed, 2 skipped，953.64s / 15:53）；`alembic heads` 单 head `c4e8f2a1b9d3`；`git diff --check` 通过；验收④ USAGE/ARCHITECTURE/backend README/tools README/memory 同步（grep 确认现行文档无旧外网抓取/旧 head 残留，历史计划与历史报告除外）；最终文档提交待用户过目（不推送） |

## 8. 相关文档

- P0 总路线与 P1 范围：`docs/plan/2026-12-25-p0-quality-gate-and-optimization.md` §5
- 架构总览与已知缺口：`docs/ARCHITECTURE.md`
- 价格口径前序计划：`docs/plan/2026-12-23-s4-backtest-and-remaining.md`
- 当前进度快照：`memory/ai-research-os-session.md`
