"""数据采集任务注册表。

把散落在 ``pipeline/``（调度任务）与 ``tools/``、``scripts/``（命令行采集脚本）
里的数据采集入口集中登记到这里，供「数据采集」页面展示与触发。

约束：
- 只登记真正的「采集 / 入库 / 回补」任务；回测、校验、备份、选股工具不在此列。
- 任务只能通过固定白名单触发，不允许前端传入任意命令或参数。
- ``kind``:
  - ``job``     进程内调度任务（``core.scheduler`` 已注册的 job）
  - ``script``  可用默认参数后台运行的 Python 脚本（路径相对 ``backend/``）
  - ``manual``  多步骤 / 涉及换表等高风险脚本，只展示命令，须在终端手动执行
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CollectTask:
    id: str
    name: str
    category: str
    description: str
    kind: str  # job | script | manual
    target: str  # 调度 job 名（job）或脚本相对 backend/ 的路径
    args: tuple[str, ...] = ()
    table: str = ""
    long_running: bool = False
    manual_commands: tuple[str, ...] = ()


CATEGORIES: dict[str, str] = {
    "scheduler": "日更 / 调度任务",
    "listing": "证券列表",
    "industry": "行业分类",
    "financial": "财务数据",
    "price": "行情数据",
}


COLLECT_TASKS: tuple[CollectTask, ...] = (
    # ── 日更 / 调度任务（进程内 job）──────────────────────────────────
    CollectTask(
        id="daily_pipeline",
        name="统一日更管道",
        category="scheduler",
        description="行情日更 → 财务数据刷新 → 定时选股。工作日 18:00 自动执行，也可手动立即运行。",
        kind="job",
        target="daily_pipeline",
        table="market.stock_prices · market.financial_metrics",
        long_running=True,
    ),
    CollectTask(
        id="market_data_update",
        name="行情日更",
        category="scheduler",
        description="采集全市场 A 股日快照（新浪，约 5,400 只）并回填复权收盘价。",
        kind="job",
        target="market_data_update",
        table="market.stock_prices",
    ),
    CollectTask(
        id="financial_data_update",
        name="财务数据刷新",
        category="scheduler",
        description=(
            "刷新最新报告期财务：业绩报表 / F10 主要指标 / 资产负债表 + 现金流量表"
            "（三类数据源互相隔离）。"
        ),
        kind="job",
        target="financial_data_update",
        table="market.financial_metrics",
    ),
    # ── 证券列表 ────────────────────────────────────────────────────
    CollectTask(
        id="ingest_listing_dates",
        name="证券列表与上市 / 退市日期",
        category="listing",
        description=(
            "沪深交易所 A 股名录（代码、简称、上市日期、退市日期）。"
            "股票搜索、股票池与次新股/退市过滤都依赖此表。"
        ),
        kind="script",
        target="tools/ingest_listing_dates.py",
        table="market.stock_listing",
    ),
    # ── 行业分类 ────────────────────────────────────────────────────
    CollectTask(
        id="ingest_industry_sina",
        name="新浪行业分类",
        category="industry",
        description="新浪行业节点成分 → 写入全部可得股票（source=sina）。需先于申万一级行业运行。",
        kind="script",
        target="scripts/ingest_industry_sina.py",
        table="market.stock_industry",
    ),
    CollectTask(
        id="ingest_industry_sw",
        name="申万一级行业分类",
        category="industry",
        description="申万 31 个一级行业成分 → 覆盖为 source=sw（银行/非银金融等更完整）。",
        kind="script",
        target="scripts/ingest_industry_sw.py",
        table="market.stock_industry",
    ),
    CollectTask(
        id="ingest_industry_history",
        name="申万行业分类历史",
        category="industry",
        description="申万历史分类（StockClassifyUse）→ 供回测按历史时点行业过滤。",
        kind="script",
        target="tools/ingest_industry_history.py",
        table="market.stock_industry_history",
    ),
    # ── 财务数据 ────────────────────────────────────────────────────
    CollectTask(
        id="backfill_financial_history",
        name="历史财务全量回补",
        category="financial",
        description=(
            "2005 年至今逐报告期回补业绩报表 / 资产负债表 / 现金流 / F10 指标。"
            "幂等、可中断续跑，耗时较长。"
        ),
        kind="script",
        target="tools/backfill_financial_history.py",
        table="market.financial_metrics",
        long_running=True,
    ),
    CollectTask(
        id="backfill_financial_periods",
        name="TTM 报告期财务回补",
        category="financial",
        description="回补 TTM 计算所需报告期（默认 2025-06-30、2025-12-31）的全市场财务数据。",
        kind="script",
        target="scripts/backfill_financial_periods.py",
        table="market.financial_metrics",
    ),
    CollectTask(
        id="backfill_red_flag_data",
        name="红旗数据回填",
        category="financial",
        description="回填 2026Q3 / 2025Q3 资产负债表扩字段与 2026Q3 商誉（事实检查用）。",
        kind="script",
        target="tools/backfill_red_flag_data.py",
        table="market.financial_metrics",
    ),
    CollectTask(
        id="prefill_periods",
        name="回测报告期财务预补全",
        category="financial",
        description="预补全回测所需报告期（2021Q3 起共 15 期）的财务数据并校验完整性，耗时较长。",
        kind="script",
        target="tools/prefill_periods.py",
        table="market.financial_metrics",
        long_running=True,
    ),
    # ── 行情数据 ────────────────────────────────────────────────────
    CollectTask(
        id="run_market_sync",
        name="行情日更（脚本入口）",
        category="price",
        description=(
            "命令行直接调用 market_data_update 并输出原始 JSON 结果；与调度任务「行情日更」等价。"
        ),
        kind="script",
        target="tools/run_market_sync.py",
        table="market.stock_prices",
    ),
    CollectTask(
        id="rebuild_price_table",
        name="行情价表整表重建（手动）",
        category="price",
        description=(
            "整表重建 market.stock_prices：prepare → pull（可多进程分片）→ build-indexes → "
            "verify --deep → swap --yes。swap 前必须停掉后端，涉及换表与回退，"
            "请按顺序在终端手动执行。"
        ),
        kind="manual",
        target="tools/rebuild_price_table.py",
        table="market.stock_prices",
        manual_commands=(
            "cd backend",
            ".venv\\Scripts\\python.exe -X utf8 tools\\rebuild_price_table.py prepare",
            ".venv\\Scripts\\python.exe -X utf8 tools\\rebuild_price_table.py pull",
            ".venv\\Scripts\\python.exe -X utf8 tools\\rebuild_price_table.py build-indexes",
            ".venv\\Scripts\\python.exe -X utf8 tools\\rebuild_price_table.py verify --deep",
            ".venv\\Scripts\\python.exe -X utf8 tools\\rebuild_price_table.py swap --yes",
        ),
    ),
)


def get_task(task_id: str) -> CollectTask | None:
    """按 id 查任务定义（运行时读取模块全局，便于测试替换）。"""
    return next((t for t in COLLECT_TASKS if t.id == task_id), None)
