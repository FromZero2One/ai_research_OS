"""market.sources — 数据源适配器接缝。"""

from __future__ import annotations

from market.sources.base import SourceAdapter, SourcePayload
from market.sources.registry import SOURCE_PRIORITY, fetch_with_fallback

__all__ = ["SOURCE_PRIORITY", "SourceAdapter", "SourcePayload", "fetch_with_fallback"]
