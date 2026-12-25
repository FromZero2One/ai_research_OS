"""raw landing 原始落盘单测（fast）：布局 / gzip 往返 / 哈希稳定 / 过期清理。"""

from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
from pathlib import Path

import pytest

from core.config import settings
from market import raw_landing

pytestmark = pytest.mark.fast


def _sample_payload() -> list[dict]:
    return [
        {"ticker": "600519", "name": "贵州茅台", "close": 1500.0},
        {"ticker": "000001", "name": "平安银行", "close": 10.5},
    ]


def test_write_raw_payload_layout_and_gzip_roundtrip(tmp_path: Path):
    fetched_at = dt.datetime(2026, 12, 25, 10, 0, 0, tzinfo=dt.UTC)
    payload = _sample_payload()

    artifact = raw_landing.write_raw_payload(
        "sina",
        "market_snapshot",
        "20261215",
        payload,
        fetched_at=fetched_at,
        root=tmp_path,
    )

    assert artifact.file_path.endswith("sina/market_snapshot/2026-12-15/20261225T100000Z.json.gz")
    path = tmp_path / "sina" / "market_snapshot" / "2026-12-15" / "20261225T100000Z.json.gz"
    assert path.is_file()
    compressed = path.read_bytes()
    assert artifact.size == len(compressed)

    raw_bytes = gzip.decompress(compressed)
    assert json.loads(raw_bytes) == payload
    assert artifact.content_hash == hashlib.sha256(raw_bytes).hexdigest()


def test_write_raw_payload_content_hash_stable(tmp_path: Path):
    payload = _sample_payload()
    a = raw_landing.write_raw_payload(
        "eastmoney",
        "yjbb",
        dt.date(2026, 9, 30),
        payload,
        fetched_at=dt.datetime(2026, 12, 25, 10, 0, 0, tzinfo=dt.UTC),
        root=tmp_path,
    )
    b = raw_landing.write_raw_payload(
        "eastmoney",
        "yjbb",
        dt.date(2026, 9, 30),
        payload,
        fetched_at=dt.datetime(2026, 12, 25, 11, 30, 0, tzinfo=dt.UTC),
        root=tmp_path,
    )

    assert a.content_hash == b.content_hash
    assert a.file_path != b.file_path
    assert (tmp_path / "eastmoney" / "yjbb" / "2026-09-30" / "20261225T100000Z.json.gz").is_file()
    assert (tmp_path / "eastmoney" / "yjbb" / "2026-09-30" / "20261225T113000Z.json.gz").is_file()


def test_raw_root_resolves_relative_to_backend(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(settings, "RAW_LANDING_DIR", "data/raw")
    assert raw_landing.raw_root() == raw_landing._BACKEND_DIR / "data" / "raw"

    monkeypatch.setattr(settings, "RAW_LANDING_DIR", str(tmp_path))
    assert raw_landing.raw_root() == tmp_path


def test_prune_raw_landing_only_removes_expired_date_dirs(tmp_path: Path):
    keep_recent = tmp_path / "sina" / "market_snapshot" / "2026-03-25"
    keep_old = tmp_path / "sina" / "market_snapshot" / "2026-01-01"
    drop = tmp_path / "eastmoney" / "yjbb" / "2026-03-01"
    not_a_date = tmp_path / "sina" / "market_snapshot" / "misc"
    for d in (keep_recent, keep_old, drop, not_a_date):
        d.mkdir(parents=True)
        (d / "dummy.txt").write_text("x", encoding="utf-8")

    removed = raw_landing.prune_raw_landing(30, now=dt.date(2026, 4, 1), root=tmp_path)

    # cutoff = 2026-03-02：3-01 与 1-01 超期，3-25 与 misc 保留
    assert removed == 2
    assert not keep_old.exists()
    assert not drop.exists()
    assert keep_recent.is_dir()
    assert not_a_date.is_dir()


def test_prune_raw_landing_missing_root_returns_zero(tmp_path: Path):
    assert raw_landing.prune_raw_landing(30, root=tmp_path / "missing") == 0
