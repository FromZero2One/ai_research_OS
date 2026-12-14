"""价表整表重建装载层（screener/price_staging.py）测试。

纯函数部分盯 COPY 的记录拼装：列顺序错位、NULL 被写成字符串、float 精度丢失这类错误
一旦发生就是整表数据串列，事后极难发现。集成部分在 airesearch_test 上真建 staging 表、
真走 COPY、真建索引，验证「装载 → 日志 → 验收 → 建索引」整条链在 PG 上成立。
换名（swap）会把测试库里其它用例依赖的 market.stock_prices 改名，故不在 pytest 里跑，
由重建现场按 verify → swap 的顺序实机验证。
"""

from __future__ import annotations

import datetime as dt
import os
import uuid

import psycopg2
import pytest

from screener import price_staging as ps

TEST_DB_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://airesearch:airesearch_dev@localhost:5432/airesearch_test",
).replace("postgresql+asyncpg://", "postgresql://")


def _bar(day: str, close: float, factor: float = 2.0) -> dict:
    """造一条 build_price_rows 输出形态的待灌行。"""
    return {
        "date": dt.date.fromisoformat(day),
        "open": close - 0.1,
        "high": close + 0.2,
        "low": close - 0.2,
        "close": close,
        "volume": 12345.0,
        "adjusted_close": round(close * factor, 6),
        "outstanding_share": 1.5e9,
    }


# ── 纯函数：COPY 记录拼装 ─────────────────────────────────────────────────────


def test_to_records_matches_copy_columns():
    """待灌行的字段顺序必须与 COPY 列清单严格对齐。"""
    recs = ps.to_records("600519", [_bar("2024-01-02", 100.0), _bar("2024-01-03", 101.0)])
    assert len(recs) == 2
    by_name = dict(zip(ps.COPY_COLUMNS, recs[0]))
    assert by_name["ticker"] == "600519"
    assert by_name["date"] == dt.date(2024, 1, 2)
    assert by_name["close"] == 100.0
    assert by_name["adjusted_close"] == 200.0
    assert by_name["outstanding_share"] == 1.5e9


def test_to_records_generates_unique_uuid_ids():
    """id 由本机生成且互不相同（装载期表上没有主键索引兜底，重复只能靠这里防）。"""
    recs = ps.to_records("600519", [_bar("2024-01-02", 100.0), _bar("2024-01-03", 101.0)])
    ids = [r[ps.COPY_COLUMNS.index("id")] for r in recs]
    assert len(set(ids)) == 2
    for i in ids:
        assert isinstance(i, str)
        uuid.UUID(i)


def test_to_records_keeps_missing_fields_as_none():
    """缺列落成 None，不能变成 0（0 价在下游会被当成真实成交价）。"""
    bar = {"date": dt.date(2024, 1, 2), "close": 9.9}  # 只有必填两列
    by_name = dict(zip(ps.COPY_COLUMNS, ps.to_records("000001", [bar])[0]))
    assert by_name["open"] is None
    assert by_name["volume"] is None
    assert by_name["adjusted_close"] is None
    assert by_name["close"] == 9.9


def test_csv_line_null_and_float_format():
    """None 写成空串（CSV 格式下即 NULL），float 用 repr 保证能原样读回。"""
    line = ps._csv_line(["abc123", "600519", dt.date(2024, 1, 2), None, 1e-05, 1700.123, None, 3.0])
    assert line == "abc123,600519,2024-01-02,,1e-05,1700.123,,3.0"
    assert float(line.split(",")[5]) == 1700.123
    assert line.split(",")[3] == ""


def test_csv_line_rejects_ambiguous_text():
    """含分隔符/引号的文本会让 CSV 静默串列，必须报错而不是自己猜转义。"""
    with pytest.raises(ValueError):
        ps._csv_line(["600,519"])
    with pytest.raises(ValueError):
        ps._csv_line(['600"519'])


def test_index_name_maps_agree():
    """swap 改名的那批索引名，必须就是 build_indexes 建出来的那批名字。"""
    assert set(ps.INDEX_DDL) == set(ps.STAGING_TO_CANONICAL)
    assert len(set(ps.STAGING_TO_CANONICAL.values())) == len(ps.STAGING_TO_CANONICAL)


# ── 集成：真库上的装载与验收 ──────────────────────────────────────────────────


@pytest.fixture()
def stg():
    """在测试库上重建 staging 表与日志表，用例结束把两张临时表删掉。"""
    conn = psycopg2.connect(TEST_DB_URL)
    conn.autocommit = True
    with conn.cursor() as cur:
        for t in (ps.STAGING_TABLE, ps.LOG_TABLE):
            cur.execute(f"DROP TABLE IF EXISTS {ps.q_ident(t)} CASCADE")
    conn.autocommit = False
    ps.ensure_schema(conn)
    try:
        yield conn
    finally:
        conn.rollback()  # 用例里的 SELECT 会让连接停在 idle in transaction
        conn.autocommit = True
        with conn.cursor() as cur:
            for t in (ps.STAGING_TABLE, ps.LOG_TABLE, ps.OLD_TABLE):
                cur.execute(f"DROP TABLE IF EXISTS {ps.q_ident(t)} CASCADE")
        conn.close()


def _count(conn, table: str) -> int:
    return int(ps._scalar(conn, f"SELECT count(*) FROM {ps.q_ident(table)}"))


def test_ensure_schema_copies_prod_columns(stg):
    """staging 表是拿 LIKE 从生产表复制的，列定义必须逐字一致且不带索引。"""
    assert ps.column_diff(stg, ps.PROD_TABLE, ps.STAGING_TABLE) == []
    assert _count(stg, ps.STAGING_TABLE) == 0
    assert _count(stg, ps.LOG_TABLE) == 0
    assert ps._rows(stg, ps._IDX_SQL, (ps.SCHEMA, ps.STAGING_TABLE)) == []


def test_write_batch_records_log(stg):
    """COPY 与日志同事务：灌了多少行，日志就记多少行；同票重灌按票覆盖。"""
    daily = {
        "600519": [_bar("2024-01-02", 100.0), _bar("2024-01-03", 102.5)],
        "000001": [_bar("2024-01-02", 9.9, 1.5)],
    }
    assert ps.write_batch(stg, daily) == 3
    stg.commit()
    assert _count(stg, ps.STAGING_TABLE) == 3
    assert ps.loaded_counts(stg) == {"600519": 2, "000001": 1}

    assert ps.write_batch(stg, {"000001": [_bar("2024-01-02", 9.9, 1.5)]}) == 1
    stg.commit()
    assert ps.loaded_counts(stg) == {"600519": 2, "000001": 1}

    st = ps.staging_stats(stg)
    assert st["rows"] == 4 and st["tickers"] == 2
    assert st["bad_close"] == 0 and st["null_adj"] == 0 and st["log_tickers"] == 2


def test_uncommitted_batch_leaves_nothing(stg):
    """回滚后数据与日志都不留——崩在半截的批次不会变成「看起来已完成」。"""
    ps.write_batch(stg, {"600000": [_bar("2024-01-02", 7.7)]})
    stg.rollback()
    assert ps.loaded_counts(stg) == {}
    assert _count(stg, ps.STAGING_TABLE) == 0


def test_retry_thin_drops_both_data_and_log(stg):
    """短历史票重拉前要成对删除，只删数据不删日志会让它永远不再被拉。"""
    ps.write_batch(
        stg,
        {
            "600519": [_bar(f"2024-01-0{d}", 100.0) for d in (1, 2, 3)],
            "000001": [_bar("2024-01-02", 9.9)],
        },
    )
    stg.commit()
    thin, deleted = ps.retry_thin(stg, 2)
    assert thin == ["000001"] and deleted == 1
    assert ps.loaded_counts(stg) == {"600519": 3}
    assert _count(stg, ps.STAGING_TABLE) == 3


def test_verify_passes_after_build_indexes(stg):
    """建完索引后整份验收清单（含去重与因子单调）应无 FAIL。"""
    ps.write_batch(stg, {"600519": [_bar("2024-01-02", 100.0), _bar("2024-01-03", 101.0)]})
    stg.commit()
    ps.build_indexes(stg, maintenance_mb=16, parallel=0)
    checks = ps.verify(stg, deep=True, min_rows=1, min_tickers=1)
    failed = [(c[0], c[3]) for c in checks if c[1] == "FAIL" and not c[2]]
    assert failed == []


def test_verify_flags_partial_last_day(stg):
    """最后一天只有零星几只票 = 源站当天还没发全，必须 WARN 出来。

    实测踩过的坑：新浪收盘后分批发布日线，16:00 前后开拉的批次带得上当日 bar、
    早先拉到的没有，表里就留下一个只有 1268/5222 只票的"半天"，下游按价表挑交易日
    会把当天当交易日、却对绝大多数票取不到价。
    """
    full = [_bar("2024-01-02", 1.0), _bar("2024-01-03", 1.0), _bar("2024-01-04", 1.0)]
    ps.write_batch(
        stg,
        {"600519": full + [_bar("2024-01-05", 1.0)], "600000": full, "600036": full},
    )
    stg.commit()
    checks = ps.verify(stg, deep=False, min_rows=1, min_tickers=1)
    flag = next(c for c in checks if c[0] == "最后一天覆盖完整")
    assert flag[1] == "WARN" and flag[2] is False


def test_swap_then_rollback_roundtrip(stg, monkeypatch):
    """换名 → 回退 走一整圈，表名与约束/索引名必须原样回到起点。

    换名是整个方案唯一动到线上价表的一步，它声称「可回退」，就得有能跑通的反向路径；
    反向路径只在真库上跑一次才算验证过，不能只在生产库上第一次现场发挥。
    """
    # 测试库上 conftest 自己的连接一直都在，换名的「无其它连接」前置在这里没有意义
    monkeypatch.setattr(ps, "_other_backends", lambda conn: [])
    ps.write_batch(stg, {"600519": [_bar("2024-01-02", 100.0)]})
    stg.commit()
    ps.build_indexes(stg, maintenance_mb=16, parallel=0)

    def names(table: str) -> set[str]:
        cons, idx = ps._constraint_and_index_names(stg, table)
        return set(cons) | set(idx)

    prod_before = names(ps.PROD_TABLE)
    assert not ps.table_exists(stg, ps.OLD_TABLE)

    ps.swap(stg)
    assert ps.table_exists(stg, ps.OLD_TABLE)
    assert not ps.table_exists(stg, ps.STAGING_TABLE)
    assert names(ps.PROD_TABLE) == set(ps.STAGING_TO_CANONICAL.values())
    assert names(ps.OLD_TABLE) == {n + "_old" for n in prod_before}

    ps.rollback(stg)
    assert not ps.table_exists(stg, ps.OLD_TABLE)
    assert ps.table_exists(stg, ps.STAGING_TABLE)
    assert names(ps.PROD_TABLE) == prod_before
    assert names(ps.STAGING_TABLE) == set(ps.STAGING_TO_CANONICAL)


def test_rollback_refuses_when_not_just_swapped(stg, monkeypatch):
    """回退只认「刚换完名」的形状：没换过名时必须拒绝，不能拿线上表乱改。"""
    monkeypatch.setattr(ps, "_other_backends", lambda conn: [])
    with pytest.raises(RuntimeError, match="不存在，没有可回退的换名"):
        ps.rollback(stg)


def test_verify_blocks_swap_without_indexes(stg):
    """索引没建全时验收必须报 FAIL——换名后就是线上无索引价表。"""
    ps.write_batch(stg, {"600519": [_bar("2024-01-02", 100.0)]})
    stg.commit()
    checks = ps.verify(stg, deep=False, min_rows=1, min_tickers=1)
    missing = next(c for c in checks if c[0] == "索引已全部建好")
    assert missing[1] == "FAIL" and missing[2] is False
