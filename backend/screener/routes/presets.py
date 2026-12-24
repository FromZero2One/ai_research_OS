"""Screener 预设 API — 只读查询（预设列表与指标定义库）。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from core.container import Container
from core.database import get_container
from screener.models import CriteriaPreset
from screener.presets import list_metrics, list_presets

router = APIRouter(tags=["Screener"])


def _preset_json(p: CriteriaPreset) -> dict:
    return {
        "id": str(p.id),
        "name": p.name,
        "description": p.description,
        "style_tag": p.style_tag,
        "quant_rules": p.quant_rules,
        "qualitative": p.qualitative,
        "suggested_pool": p.suggested_pool,
        "is_builtin": p.is_builtin,
        "is_active": p.is_active,
    }


@router.get("/metrics")
async def get_metrics(container: Container = Depends(get_container)):
    """指标定义库（按 category, key 排序，前端按分类分组）。"""
    metrics = await list_metrics(container.session)
    return {
        "metrics": [
            {
                "key": m.key,
                "name_cn": m.name_cn,
                "category": m.category,
                "data_source": m.data_source,
                "description": m.description,
            }
            for m in metrics
        ]
    }


@router.get("/presets")
async def get_presets(include_inactive: bool = True, container: Container = Depends(get_container)):
    """预设列表（内置 + 自建）。

    v4-T5：默认返回全量（含已证伪预设），前端按 is_active 灰态渲染——
    「已证伪」本身是需要可见的信息，隐藏会丢失系统做过否决的证据。
    include_inactive=True 与默认行为一致（兼容旧调用方参数）。
    """
    presets = await list_presets(container.session, include_inactive=include_inactive)
    return {"presets": [_preset_json(p) for p in presets]}
