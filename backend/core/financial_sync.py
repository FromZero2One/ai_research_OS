"""Scheduled job: refresh market-wide financial metrics for the latest report period.

三类数据源（业绩报表 / F10 主要指标 / 资产负债表+现金流）互相隔离：
单个数据源失败只记录状态，不阻断其余两类的更新。结果供调度接口查看。
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from core.database import managed_session
from core.logging import logger
from market.service.shared import MARKET_FRESHNESS_TICKER, record_freshness

_LOADERS: tuple[tuple[str, str], ...] = (
    ("yjbb", "ingest_marketwide_yjbb"),
    ("main_finance", "ingest_marketwide_main_finance"),
    ("bs_cf", "ingest_marketwide_bs_cf"),
)


def _freshness_summary(result: dict) -> tuple[str, int | None, str | None]:
    """把同步结果折算成市场级 freshness 的 (status, record_count, error_message)。"""
    if result.get("error"):
        return "error", None, str(result["error"])[:300]
    families: dict[str, dict] = result.get("families", {})
    total = sum(
        int(info.get("count") or 0) for info in families.values() if info.get("status") == "ok"
    )
    failed = [
        f"{name}: {info.get('error', 'failed')}"
        for name, info in families.items()
        if info.get("status") != "ok"
    ]
    if failed:
        return "error", total, "; ".join(failed)[:300]
    return "ok", total, None


async def _record_financial_freshness(db: AsyncSession, result: dict) -> None:
    """写市场级 freshness（ticker=__MARKET__，data_type=financials）。"""
    status, count, error_message = _freshness_summary(result)
    try:
        await record_freshness(
            db,
            MARKET_FRESHNESS_TICKER,
            "financials",
            record_count=count,
            status=status,
            error_message=error_message,
        )
    except Exception as e:  # noqa: BLE001 — freshness 写入失败不掩盖主流程
        logger.warning("财务数据更新: 写入 freshness 失败: %s", e)


async def _run(db: AsyncSession) -> dict:
    from screener import ingest

    # _latest_report_date() 依赖交易日历，可能因数据源故障抛异常——
    # 它不属于任何一类数据源，失败不应炸掉整个调度任务。
    try:
        report_date = ingest._latest_report_date()
    except Exception as e:  # noqa: BLE001 — 与数据源故障同等隔离
        logger.warning("报告期推算失败: %s", e)
        result = {"report_date": None, "families": {}, "error": f"latest_report_date: {e}"}
        await _record_financial_freshness(db, result)
        await db.commit()
        return result
    families: dict[str, dict] = {}

    for name, attr in _LOADERS:
        loader = getattr(ingest, attr)
        try:
            # SAVEPOINT 隔离：单类补采失败不污染其它数据源
            async with db.begin_nested():
                count = await loader(db, report_date)
            await db.commit()
            families[name] = {"status": "ok", "count": count}
            logger.info("财务数据更新 %s 完成：%d 条（报告期 %s）", name, count, report_date)
        except Exception as e:  # noqa: BLE001 — 数据源故障不应中断调度
            logger.warning("财务数据更新 %s 失败: %s", name, e)
            families[name] = {"status": "failed", "error": str(e)[:300]}

    result = {"report_date": report_date, "families": families}
    await _record_financial_freshness(db, result)
    await db.commit()
    return result


async def financial_data_update(db: AsyncSession | None = None) -> dict:
    """刷新最新报告期的全市场财务指标；db 为空时自管 session（调度入口）。"""
    if db is not None:
        return await _run(db)
    async with managed_session() as session:
        return await _run(session)
