"""价格溯源列 source / adj_type — 领域对象、ORM 与 staging COPY 一致性回归。"""

from __future__ import annotations

import datetime as dt

import pytest

from market.domain import PriceEntry
from market.models import StockPrice
from screener import price_staging as ps

pytestmark = pytest.mark.fast


def test_price_entry_defaults_provenance():
    entry = PriceEntry(date=dt.date(2026, 12, 25), close=10.0)
    assert entry.source == "sina"
    assert entry.adj_type == "raw+hfq"
    d = entry.as_dict()
    assert d["source"] == "sina"
    assert d["adj_type"] == "raw+hfq"


def test_price_entry_from_row_defaults_and_overrides():
    base = PriceEntry.from_row({"date": "2026-12-25", "close": 10.0})
    assert base.source == "sina"
    assert base.adj_type == "raw+hfq"
    custom = PriceEntry.from_row(
        {"date": "2026-12-25", "close": 10.0, "source": "eastmoney", "adj_type": "raw"}
    )
    assert custom.source == "eastmoney"
    assert custom.adj_type == "raw"


def test_price_entry_model_roundtrip_provenance():
    entry = PriceEntry(
        date=dt.date(2026, 12, 25),
        close=10.0,
        source="eastmoney",
        adj_type="raw",
    )
    built = entry.to_model(lambda **kw: type("M", (), kw)(), "600519")
    assert built.source == "eastmoney"
    assert built.adj_type == "raw"

    roundtrip = PriceEntry.from_model(built)
    assert roundtrip.source == "eastmoney"
    assert roundtrip.adj_type == "raw"

    # 旧对象（模型无 source/adj_type 属性）回落默认值
    legacy = type(
        "Legacy",
        (),
        {
            "date": dt.date(2026, 12, 25),
            "open": None,
            "high": None,
            "low": None,
            "close": 10.0,
            "volume": None,
            "adjusted_close": None,
            "outstanding_share": None,
        },
    )()
    assert PriceEntry.from_model(legacy).source == "sina"
    assert PriceEntry.from_model(legacy).adj_type == "raw+hfq"


def test_stock_price_orm_has_provenance_columns():
    cols = StockPrice.__table__.columns
    assert cols["source"].nullable is False
    assert cols["source"].server_default.arg == "sina"
    assert cols["adj_type"].nullable is False
    assert cols["adj_type"].server_default.arg == "raw+hfq"


def test_to_records_matches_copy_columns_with_provenance():
    bar = {
        "date": dt.date(2024, 1, 2),
        "open": 9.0,
        "high": 11.0,
        "low": 8.0,
        "close": 10.0,
        "volume": 100.0,
        "adjusted_close": 20.0,
        "outstanding_share": 1.5e9,
    }
    rec = ps.to_records("600519", [bar])[0]
    assert len(rec) == len(ps.COPY_COLUMNS)
    by_name = dict(zip(ps.COPY_COLUMNS, rec))
    assert by_name["source"] == "sina"
    assert by_name["adj_type"] == "raw+hfq"

    rec_custom = ps.to_records("600519", [{**bar, "source": "eastmoney", "adj_type": "raw"}])[0]
    by_name_custom = dict(zip(ps.COPY_COLUMNS, rec_custom))
    assert by_name_custom["source"] == "eastmoney"
    assert by_name_custom["adj_type"] == "raw"
    assert "source" in ps.COPY_COLUMNS
    assert "adj_type" in ps.COPY_COLUMNS
