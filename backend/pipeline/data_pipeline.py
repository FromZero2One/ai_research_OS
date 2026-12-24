"""统一日更管道：行情日更 → 财务刷新 → freshness → 定时选股。

替代原先三个独立墙钟 cron（16:30 选股早于 18:00 日更的错序）。各子步骤函数
仍保留，可经手动入口单独触发：
``POST /api/v1/scheduler/run/{market_data_update|financial_data_update|screener_schedule}``。
子步骤完成后各自写市场级 data_freshness（ticker=``__MARKET__``，
data_type=``prices`` / ``financials``）：成功 ``ok`` + record_count，
失败 ``error`` + error_message。
"""

from __future__ import annotations

from pipeline.financial_sync import financial_data_update
from pipeline.market_sync import market_data_update
from pipeline.screener_schedule import scheduled_screener_update


async def run_daily_pipeline() -> dict:
    """按序执行日更管道。

    行情日更抛异常或返回 skipped（无交易日/空快照）时中止后续步骤并抛异常——
    错序/旧数据上的选股不再发生，异常交由调度审计（job_failed）记录。
    财务单族失败已在 financial_data_update 内部隔离并写 freshness error，
    不阻断后续选股。
    """
    market = await market_data_update()
    if market.get("status") == "skipped":
        reason = market.get("reason", "unknown")
        raise RuntimeError(f"行情日更跳过（{reason}），中止日更管道")
    financial = await financial_data_update()
    screener = await scheduled_screener_update()
    return {
        "status": "ok",
        "stages": {
            "market": market,
            "financial": financial,
            "screener": screener,
        },
    }
