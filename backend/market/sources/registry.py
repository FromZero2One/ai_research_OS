"""数据源优先级登记与降级取数（主源失败 → 按优先级尝试次源）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence

from market.sources.base import SourcePayload

# 新增数据源：实现适配器模块 + 在此登记数据集优先级（或调用时显式传 priority）。
SOURCE_PRIORITY: dict[str, tuple[str, ...]] = {
    "market_snapshot": ("sina",),
}


async def fetch_with_fallback(
    dataset: str,
    adapters: Mapping[str, Callable[[], Awaitable[SourcePayload]]],
    *,
    priority: Sequence[str] | None = None,
) -> tuple[SourcePayload | None, list[str]]:
    """按优先级依次调用适配器：成功返回 ``(payload, errors)``，全失败返回 ``(None, errors)``。

    ``errors`` 保留前面失败源的描述，供 ``ingest_runs`` 审计记录。
    未登记/未配置任何数据源时返回 ``(None, ["未配置数据源: <dataset>"])``。
    """
    order = tuple(priority) if priority is not None else SOURCE_PRIORITY.get(dataset, ())
    if not order:
        return None, [f"未配置数据源: {dataset}"]

    errors: list[str] = []
    attempted = 0
    for source in order:
        fetcher = adapters.get(source)
        if fetcher is None:
            errors.append(f"{source}: 未注册适配器")
            continue
        attempted += 1
        try:
            payload = await fetcher()
        except Exception as e:  # noqa: BLE001 — 单源失败继续尝试次源
            errors.append(f"{source}: {str(e)[:200]}")
            continue
        if payload is None:
            errors.append(f"{source}: 返回空载荷")
            continue
        return payload, errors

    if attempted == 0:
        return None, [f"未配置数据源: {dataset}"]
    return None, errors or [f"未配置数据源: {dataset}"]
