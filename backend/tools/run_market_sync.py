"""手动触发每日行情刷新（验证用）。"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.market_sync import market_data_update  # noqa: E402

print(json.dumps(asyncio.run(market_data_update()), ensure_ascii=False))
