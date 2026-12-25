"""原始数据落盘（raw landing）— 采集原文归档与保留清理。

文件布局：``<root>/<source>/<dataset>/<trade_date>/<fetched_at>.json.gz``，
``<root>`` 默认 ``backend/data/raw``（``settings.RAW_LANDING_DIR``，已 gitignore）。
元数据（路径/大小/内容哈希）由调用方写入 ``market.ingest_runs``。
历史日线批量采集（每批响应可达数十 MB）不写原始文件，只写 ingest_runs。
"""

from __future__ import annotations

import gzip
import hashlib
import json
import shutil
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from core.config import settings

_BACKEND_DIR = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class RawArtifact:
    """一次原始落盘的结果；``file_path`` 为相对 backend/ 的 POSIX 路径。"""

    file_path: str
    content_hash: str
    size: int


def raw_root() -> Path:
    """raw landing 根目录：相对路径按 ``backend/`` 解析。"""
    root = Path(settings.RAW_LANDING_DIR)
    if not root.is_absolute():
        root = _BACKEND_DIR / root
    return root


def _safe_segment(value: str, name: str) -> str:
    text = str(value).strip()
    if not text or "/" in text or "\\" in text or text in {".", ".."} or ".." in text:
        raise ValueError(f"非法 {name}: {value!r}")
    return text


def _norm_trade_date(trade_date: str | date) -> str:
    if isinstance(trade_date, datetime):
        return trade_date.date().isoformat()
    if isinstance(trade_date, date):
        return trade_date.isoformat()
    text = str(trade_date).strip()
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    return date.fromisoformat(text[:10]).isoformat()


def write_raw_payload(
    source: str,
    dataset: str,
    trade_date: str | date,
    payload: object,
    *,
    fetched_at: datetime | None = None,
    root: Path | None = None,
) -> RawArtifact:
    """把采集原始 payload 序列化后 gzip 落盘，返回路径/哈希/大小。

    序列化使用 ``sort_keys=True`` 保证同 payload 的 ``content_hash`` 稳定；
    gzip 的 mtime 固定为 0，避免同一内容因落盘时刻不同改变压缩字节。
    """
    source_seg = _safe_segment(source, "source")
    dataset_seg = _safe_segment(dataset, "dataset")
    date_seg = _norm_trade_date(trade_date)

    ts = fetched_at or datetime.now(UTC)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    stamp = ts.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")

    data = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    compressed = gzip.compress(data, mtime=0)
    content_hash = hashlib.sha256(data).hexdigest()

    base = root if root is not None else raw_root()
    path = base / source_seg / dataset_seg / date_seg / f"{stamp}.json.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(compressed)

    try:
        file_path = path.resolve().relative_to(_BACKEND_DIR.resolve()).as_posix()
    except ValueError:
        file_path = path.resolve().as_posix()
    return RawArtifact(file_path=file_path, content_hash=content_hash, size=len(compressed))


def prune_raw_landing(
    retention_days: int | None = None,
    *,
    now: date | None = None,
    root: Path | None = None,
) -> int:
    """删除早于 ``today - retention_days`` 的日期目录，返回删除的日期目录数。

    只扫描 ``<root>/<source>/<dataset>/<YYYY-MM-DD>`` 三层结构；非日期命名的
    目录原样跳过。默认根目录 ``raw_root()``、默认保留天数 ``RAW_RETENTION_DAYS``。
    """
    days = settings.RAW_RETENTION_DAYS if retention_days is None else int(retention_days)
    today = now or date.today()
    if isinstance(today, datetime):
        today = today.date()
    cutoff = today - timedelta(days=days)
    base = root if root is not None else raw_root()
    if not base.exists():
        return 0

    removed = 0
    for source_dir in base.iterdir():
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
                    shutil.rmtree(date_dir)
                    removed += 1
    return removed
