"""清理过期 raw landing 目录（保留最近 N 天，默认 settings.RAW_RETENTION_DAYS）。

用法（backend 目录）：
    .venv\\Scripts\\python -X utf8 tools\\prune_raw_landing.py --dry-run
    .venv\\Scripts\\python -X utf8 tools\\prune_raw_landing.py --days 30
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.config import settings  # noqa: E402
from market.raw_landing import prune_raw_landing, raw_root  # noqa: E402


def _count_expired(root: Path, cutoff: date) -> int:
    n = 0
    if not root.exists():
        return 0
    for source_dir in root.iterdir():
        if not source_dir.is_dir():
            continue
        for dataset_dir in source_dir.iterdir():
            if not dataset_dir.is_dir():
                continue
            for date_dir in dataset_dir.iterdir():
                if not date_dir.is_dir():
                    continue
                try:
                    dir_date = date.fromisoformat(date_dir.name)
                except ValueError:
                    continue
                if dir_date < cutoff:
                    n += 1
    return n


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="清理过期 raw landing 原始数据目录")
    parser.add_argument(
        "--days",
        type=int,
        default=settings.RAW_RETENTION_DAYS,
        help=f"保留天数（默认 {settings.RAW_RETENTION_DAYS}）",
    )
    parser.add_argument("--dry-run", action="store_true", help="只统计不删除")
    args = parser.parse_args(argv)

    root = raw_root()
    cutoff = date.today() - timedelta(days=args.days)
    if args.dry_run:
        n = _count_expired(root, cutoff)
        print(f"[dry-run] root={root} 将删除 {n} 个日期目录（早于 {cutoff.isoformat()}）")
        return 0

    removed = prune_raw_landing(args.days)
    print(f"已删除 {removed} 个过期日期目录（root={root}，截止早于 {cutoff.isoformat()}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
