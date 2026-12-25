"""预设只读服务单测 — 列表查询与指标库排序。"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from screener import presets as preset_service
from screener.models import CriteriaPreset


async def test_list_presets_includes_builtins(test_session: AsyncSession):
    """默认（路由层 include_inactive=True）全量含已证伪/中性预设。

    v9 证据重裁：核心资产/高成长恢复启用，质量价值 GARP 仍禁用；服务层
    include_inactive=True 语义不变——路由层默认全量返回（灰态渲染用）。
    """
    all_names = {
        p.name for p in await preset_service.list_presets(test_session, include_inactive=True)
    }
    assert {"核心资产", "高成长"} <= all_names


async def test_list_presets_excludes_inactive(test_session: AsyncSession):
    p2 = CriteriaPreset(
        name="隐藏预设",
        quant_rules=[{"metric": "roe", "op": ">", "value": 10}],
        qualitative=[],
        is_builtin=False,
        is_active=False,
    )
    test_session.add(p2)
    await test_session.flush()

    names = {p.name for p in await preset_service.list_presets(test_session)}
    assert "隐藏预设" not in names
    all_names = {
        p.name for p in await preset_service.list_presets(test_session, include_inactive=True)
    }
    assert "隐藏预设" in all_names


async def test_list_metrics_sorted(test_session: AsyncSession):
    metrics = await preset_service.list_metrics(test_session)
    pairs = [(m.category, m.key) for m in metrics]
    assert pairs == sorted(pairs)
    assert len(metrics) >= 12


async def test_metric_defs_match_registry(test_session: AsyncSession):
    """DB 指标种子必须与注册表逐条一致（单一事实源），字段与排序均不漂移。"""
    from screener import registry

    metrics = await preset_service.list_metrics(test_session)
    actual = [
        {
            "key": m.key,
            "name_cn": m.name_cn,
            "category": m.category,
            "data_source": m.data_source,
            "description": m.description,
        }
        for m in metrics
    ]
    expected = sorted(registry.metric_definitions(), key=lambda m: (m["category"], m["key"]))
    assert actual == expected
