"""价表整表重建（回测可信度修复 · 方案 B）：空表灌数 → 建索引 → 验收 → 换名。

为什么整表重建而不是原地重灌：1200 万行的 market.stock_prices 上边删边插实测只有
60~90 行/秒（4 个索引随机写 + 冷缓存，pg_stat_activity 全是 IO DataFileRead），
全量重灌按这个速度不可用。改成灌进独立的空表 stock_prices_new，**装载期间一个索引都不建**
（COPY 顺序追加），灌完验收后再一次性建索引，最后整表改名——原表在改名前完整存活，
可以先验收再切、随时回退。

三列口径与 fetch_daily_from_sina 完全一致：close 不复权 / adjusted_close 后复权 /
outstanding_share 流通股本。

断点续传不查大表（装载期大表没有索引，数不动），改由 market.price_load_log 记录
「哪个票在哪次事务里灌了多少行」——日志行与数据在同一事务提交，因此「日志有行」
等价于「该票数据完整」。注意 price_load_log 是重建期的临时表，不在 ORM 元数据里，
alembic autogenerate 会想把它 DROP 掉，属预期，清理阶段随它一起删。
"""

from __future__ import annotations

import asyncio
import io
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any
from uuid import uuid4

from psycopg2.extras import execute_values

from market.models import StockPrice

SCHEMA = "market"
PROD_TABLE = StockPrice.__tablename__  # stock_prices
STAGING_TABLE = "stock_prices_new"
OLD_TABLE = "stock_prices_old"
LOG_TABLE = "price_load_log"

# COPY 显式列清单：created_at / updated_at 留给表默认值，id 由本机生成 uuid4
# （装载期无索引，id 顺序无所谓；换成随机 uuid 也不会造成索引写放大）。
COPY_COLUMNS = (
    "id",
    "ticker",
    "date",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "adjusted_close",
    "outstanding_share",
)

# 装载期用 stg_ 前缀建索引，换名后再改回与生产表逐字相同的名字。
# 必须先建带前缀的名字：索引名在同一 schema 内全局唯一，_old 还占着 stock_prices_pkey
# 等原名，换名前直接建原名会撞名；改名是秒级操作，能把「无索引窗口」压到一次事务里。
STAGING_TO_CANONICAL: dict[str, str] = {
    "stg_uq_stock_prices_ticker_date": "uq_stock_prices_ticker_date",
    "stg_pkey_stock_prices": "stock_prices_pkey",
    "stg_ix_market_stock_prices_id": "ix_market_stock_prices_id",
    "stg_ix_market_stock_prices_ticker": "ix_market_stock_prices_ticker",
}

_OLD_SUFFIX = "_old"
CANONICAL_TO_STAGING = {v: k for k, v in STAGING_TO_CANONICAL.items()}

# 与生产表逐字一致（含 ix_*_id 与主键索引重复、ix_*_ticker 是 unique 左前缀这两处历史冗余
# ——冗余索引要不要删是另一件事，本模块的职责是「原样建回」，不擅自改口径）。
INDEX_DDL: dict[str, str] = {
    "stg_uq_stock_prices_ticker_date": (
        "ALTER TABLE {stg} ADD CONSTRAINT stg_uq_stock_prices_ticker_date UNIQUE (ticker, date)"
    ),
    "stg_pkey_stock_prices": (
        "ALTER TABLE {stg} ADD CONSTRAINT stg_pkey_stock_prices PRIMARY KEY (id)"
    ),
    "stg_ix_market_stock_prices_id": "CREATE INDEX stg_ix_market_stock_prices_id ON {stg} (id)",
    "stg_ix_market_stock_prices_ticker": (
        "CREATE INDEX stg_ix_market_stock_prices_ticker ON {stg} (ticker)"
    ),
}


_IDX_SQL = "SELECT indexname FROM pg_indexes WHERE schemaname=%s AND tablename=%s"


def q_ident(name: str) -> str:
    return f'"{SCHEMA}"."{name}"'


# ── 建表 ──────────────────────────────────────────────────────────────────────


def table_exists(conn, name: str) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM information_schema.tables WHERE table_schema=%s AND table_name=%s",
            (SCHEMA, name),
        )
        return cur.fetchone() is not None


def column_diff(conn, a: str, b: str) -> list[str]:
    """两张表的列定义差异（名字/类型/可空/默认值），空列表表示逐字一致。

    装载前拿它证明 staging 表的列与生产表完全相同，换名前再拿它复核一次——换名之后
    生产代码直接读写这张表，列定义差一个 not null 都会在线上炸。
    """

    def cols(t: str) -> dict[str, tuple]:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT column_name, data_type, character_maximum_length,
                       numeric_precision, numeric_scale, is_nullable, coalesce(column_default, '')
                FROM information_schema.columns
                WHERE table_schema = %s AND table_name = %s
                """,
                (SCHEMA, t),
            )
            return {r[0]: tuple(r[1:]) for r in cur.fetchall()}

    ca, cb = cols(a), cols(b)
    out: list[str] = []
    for name in sorted(set(ca) | set(cb)):
        if name not in ca:
            out.append(f"{name} 只在 {b} 有")
        elif name not in cb:
            out.append(f"{name} 只在 {a} 有")
        elif ca[name] != cb[name]:
            out.append(f"{name}：{a}={ca[name]} {b}={cb[name]}")
    return out


def ensure_schema(conn) -> list[str]:
    """建空 staging 表 + 装载日志表，返回本次新建的对象名。

    staging 表用 LIKE ... INCLUDING DEFAULTS INCLUDING CONSTRAINTS 从生产表复制列定义：
    类型/可空/默认值与线上逐字一致且不随代码漂移，但**不复制索引与约束**（LIKE 只带
    CHECK/NOT NULL，PK/UNIQUE 属表约束不会被复制）——装载期零索引写放大正是本方案的收益来源。
    """
    made: list[str] = []
    with conn.cursor() as cur:
        if not table_exists(conn, STAGING_TABLE):
            cur.execute(
                f"CREATE TABLE {q_ident(STAGING_TABLE)} "
                f"(LIKE {q_ident(PROD_TABLE)} INCLUDING DEFAULTS INCLUDING CONSTRAINTS)"
            )
            made.append(STAGING_TABLE)
        if not table_exists(conn, LOG_TABLE):
            cur.execute(
                f"""
                CREATE TABLE {q_ident(LOG_TABLE)} (
                    ticker      varchar(16) PRIMARY KEY,
                    rows_loaded integer NOT NULL,
                    first_date  date,
                    last_date   date,
                    loaded_at   timestamptz NOT NULL DEFAULT now()
                )
                """
            )
            made.append(LOG_TABLE)
        conn.commit()
    diffs = column_diff(conn, PROD_TABLE, STAGING_TABLE)
    if diffs:
        raise RuntimeError("staging 列定义与生产表不一致：" + "；".join(diffs))
    return made


# ── 装载 ──────────────────────────────────────────────────────────────────────


def to_records(ticker: str, bars: Sequence[Mapping[str, Any]]) -> list[tuple]:
    """待灌行 → COPY 记录，字段顺序与 COPY_COLUMNS 严格对齐。"""
    return [
        (
            str(uuid4()),
            ticker,
            b["date"],
            b.get("open"),
            b.get("high"),
            b.get("low"),
            b["close"],
            b.get("volume"),
            b.get("adjusted_close"),
            b.get("outstanding_share"),
        )
        for b in bars
    ]


def _csv_line(rec: Sequence[Any]) -> str:
    """记录 → COPY CSV 行。None 写成空串（CSV 格式下即 NULL），float 用 repr 保精度。"""
    fields: list[str] = []
    for v in rec:
        if v is None:
            fields.append("")
        elif isinstance(v, float):
            fields.append(repr(v))
        elif isinstance(v, (date, datetime)):
            fields.append(v.isoformat())
        else:
            s = str(v)
            if any(ch in s for ch in (",", '"', "\n", "\\")):
                raise ValueError(f"COPY CSV 字段需要转义，超出装载层假设：{s!r}")
            fields.append(s)
    line = ",".join(fields)
    return line


def write_batch(conn, daily: Mapping[str, Sequence[Mapping[str, Any]]]) -> int:
    """一批票 COPY 进 staging 并登记日志；**不提交**，提交时机由调用方掌握。

    每批一个事务 = 崩溃最多丢掉在灌的那一批，已提交的票不会重复也不会半截。
    """
    total = 0
    log_rows: list[tuple] = []
    copy_sql = (
        f"COPY {q_ident(STAGING_TABLE)} ({', '.join(COPY_COLUMNS)}) FROM STDIN WITH (FORMAT csv)"
    )
    with conn.cursor() as cur:
        for ticker, bars in daily.items():
            if not bars:
                continue
            buf = io.StringIO()
            buf.writelines(_csv_line(r) + "\n" for r in to_records(ticker, bars))
            buf.seek(0)
            cur.copy_expert(copy_sql, buf)
            days = [b["date"] for b in bars]
            log_rows.append((ticker, len(bars), min(days), max(days)))
            total += len(bars)
        if log_rows:
            execute_values(
                cur,
                f"""
                INSERT INTO {q_ident(LOG_TABLE)}
                    (ticker, rows_loaded, first_date, last_date)
                VALUES %s
                ON CONFLICT (ticker) DO UPDATE SET
                    rows_loaded = EXCLUDED.rows_loaded,
                    first_date  = EXCLUDED.first_date,
                    last_date   = EXCLUDED.last_date,
                    loaded_at   = now()
                """,
                log_rows,
            )
    return total


def loaded_counts(conn) -> dict[str, int]:
    with conn.cursor() as cur:
        cur.execute(f"SELECT ticker, rows_loaded FROM {q_ident(LOG_TABLE)}")
        return {t: int(n) for t, n in cur.fetchall()}


def retry_thin(conn, min_rows: int) -> tuple[list[str], int]:
    """把「日志行数 < min_rows」的票从 staging 和日志里一起删掉，返回这些票。

    用于重拉历史特别短的票（新股/长期停牌）。删票要在全表扫（staging 没有 ticker 索引），
    所以只在显式要求时做，一次批量删而不是每票一次。
    """
    thin = [t for t, n in loaded_counts(conn).items() if n < min_rows]
    if not thin:
        return [], 0
    with conn.cursor() as cur:
        cur.execute(f"DELETE FROM {q_ident(STAGING_TABLE)} WHERE ticker = ANY(%s)", (thin,))
        deleted = cur.rowcount
        cur.execute(f"DELETE FROM {q_ident(LOG_TABLE)} WHERE ticker = ANY(%s)", (thin,))
    conn.commit()
    return thin, deleted


class StagingSink:
    """fetch_daily_from_sina 的落库出口（staging 版）。

    生产路径用 AsyncSession + 先删后插；这里换成 psycopg2 + COPY，断点续传判据也换成读
    price_load_log。连接是同步的，全部经 asyncio.to_thread 调用；本进程里事件循环同一时刻
    只在写库或只在等取数，不会两个线程同时碰这条连接（psycopg2 连接不是线程安全的）。
    """

    def __init__(self, conn, *, min_rows: int = 200) -> None:
        self.conn = conn
        self.min_rows = min_rows

    async def already_loaded(self) -> set[str]:
        return await asyncio.to_thread(self._already_loaded)

    def _already_loaded(self) -> set[str]:
        return {t for t, n in loaded_counts(self.conn).items() if n >= self.min_rows}

    async def write_batch(self, daily: Mapping[str, Sequence[Mapping[str, Any]]]) -> int:
        return await asyncio.to_thread(write_batch, self.conn, daily)

    async def commit(self) -> None:
        await asyncio.to_thread(self.conn.commit)


# ── 状态与验收 ────────────────────────────────────────────────────────────────


def _row(conn, sql: str, args: tuple = ()) -> tuple:
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchone() or (None,)


def _scalar(conn, sql: str, args: tuple = ()) -> Any:
    return _row(conn, sql, args)[0]


def staging_stats(conn) -> dict[str, Any]:
    """staging 表与日志表的规模（status 子命令用；含一次全表扫，数十秒）。"""
    row = _row(
        conn,
        f"""
        SELECT count(*), count(DISTINCT ticker), min(date), max(date),
               count(*) FILTER (WHERE close <= 0),
               count(*) FILTER (WHERE adjusted_close IS NULL),
               count(*) FILTER (WHERE outstanding_share IS NULL)
        FROM {q_ident(STAGING_TABLE)}
        """,
    )
    log_n = _scalar(conn, f"SELECT count(*) FROM {q_ident(LOG_TABLE)}")
    log_rows = _scalar(conn, f"SELECT coalesce(sum(rows_loaded), 0) FROM {q_ident(LOG_TABLE)}")
    return {
        "rows": row[0],
        "tickers": row[1],
        "min_date": row[2],
        "max_date": row[3],
        "bad_close": row[4],
        "null_adj": row[5],
        "null_share": row[6],
        "log_tickers": log_n,
        "log_rows": log_rows,
    }


Check = tuple[str, str, bool, str]  # (检查名, 级别 FAIL/WARN, 是否通过, 说明)


def verify(
    conn, *, deep: bool = False, min_rows: int = 8_000_000, min_tickers: int = 5000
) -> list[Check]:
    """换名前的验收清单。FAIL 级不过就不许换名，WARN 级只提示不拦。

    换名会一次替换掉回测和每日同步共同依赖的价表，且换名本身秒级完成、没有中间态，
    所以「能不能换」全部押在这份检查上，宁滥勿缺。

    只在换名前有效：整份清单盯的都是 stock_prices_new，换名之后它已不存在，
    再跑会在 staging 表上直接报 UndefinedTable——那是用法错了，不是数据出问题。
    """
    out: list[Check] = []

    def chk(name: str, level: str, ok: bool, detail: str) -> None:
        out.append((name, level, ok, detail))

    for t in (PROD_TABLE, STAGING_TABLE, LOG_TABLE):
        chk(f"表存在 {t}", "FAIL", table_exists(conn, t), "")

    diffs = column_diff(conn, PROD_TABLE, STAGING_TABLE)
    chk("列定义与生产表一致", "FAIL", not diffs, "；".join(diffs))

    idx = _rows(conn, _IDX_SQL, (SCHEMA, STAGING_TABLE))
    idx = {r[0] for r in idx}
    missing = sorted(set(STAGING_TO_CANONICAL) - idx)
    chk("索引已全部建好", "FAIL", not missing, f"缺 {missing}" if missing else "4 个（stg_ 前缀）")

    st = staging_stats(conn)
    chk("行数达标", "FAIL", st["rows"] >= min_rows, f"{st['rows']} 行（下限 {min_rows}）")
    chk(
        "票数达标",
        "FAIL",
        st["tickers"] >= min_tickers,
        f"{st['tickers']} 只（下限 {min_tickers}）",
    )
    chk("无非正收盘价", "FAIL", st["bad_close"] == 0, f"close<=0 共 {st['bad_close']} 行")
    chk("后复权价无空值", "FAIL", st["null_adj"] == 0, f"adjusted_close 为空 {st['null_adj']} 行")
    chk(
        "流通股本填充率",
        "WARN",
        st["rows"] > 0 and st["null_share"] <= st["rows"] * 0.05,
        f"outstanding_share 为空 {st['null_share']} 行 / {st['rows']}",
    )
    chk(
        "日志与数据一致",
        "FAIL",
        st["tickers"] == st["log_tickers"] and st["rows"] == st["log_rows"],
        f"表内 {st['tickers']} 只/{st['rows']} 行，日志 {st['log_tickers']} 只/{st['log_rows']} 行",
    )
    fresh = _scalar(conn, f"SELECT max(date) FROM {q_ident(STAGING_TABLE)}")
    lag = (datetime.now().date() - fresh) if fresh else timedelta(days=9999)
    chk(
        "数据新鲜度", "WARN", lag <= timedelta(days=45), f"最新交易日 {fresh}（落后 {lag.days} 天）"
    )

    # 最后一个交易日只有零星几只票 = 源站当天数据还没发全（实测新浪收盘后分批发布，
    # 尾盘才开始的那批票会带上当日 bar、早先拉到的没有）。这种半天数据留在表里，
    # 下游 _price_dates_from_pg 会把当天当交易日、却对绝大多数票取不到价。
    last_n, median_n = _row(
        conn,
        f"""
        WITH per_day AS (SELECT date AS d, count(*) AS n FROM {q_ident(STAGING_TABLE)} GROUP BY 1)
        SELECT (SELECT n FROM per_day WHERE d = (SELECT max(d) FROM per_day)),
               (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY n) FROM per_day)
        """,
    )
    half_day = bool(last_n) and bool(median_n) and last_n < median_n * 0.5
    chk(
        "最后一天覆盖完整",
        "WARN",
        not half_day,
        f"最后交易日只有 {last_n} 只，全表中位数 {int(median_n or 0)} 只"
        "（源站未发全的半天数据应当切掉，否则下游会把当天当交易日却取不到价）",
    )

    orphan = _scalar(
        conn,
        f"""
        SELECT count(*) FROM (
            SELECT DISTINCT ticker FROM {q_ident(PROD_TABLE)}
        ) p WHERE p.ticker NOT IN (SELECT ticker FROM {q_ident(LOG_TABLE)})
        """,
    )
    chk(
        "生产表票是否都在新表",
        "WARN",
        orphan == 0,
        f"生产表有 {orphan} 只票不在本次装载清单内（非 A 股脏票本就应该被丢掉）",
    )

    if deep:
        dup = _scalar(
            conn,
            f"""
            SELECT count(*) FROM (
                SELECT 1 FROM {q_ident(STAGING_TABLE)}
                GROUP BY ticker, date HAVING count(*) > 1
            ) d
            """,
        )
        chk("无重复 (ticker,date)", "FAIL", dup == 0, f"重复组合 {dup} 个")

        # 一次窗口扫同时出三个数。盯的不变量是「复权序列连续」，不是「因子单调」：
        # 重大资产重组常伴随缩股，因子会成倍倒退（实测 600381 停牌 14 个月后 8.19→1.02，
        # 复权价 17.04→17.90 正好连续），把单调当硬约束会把正确数据判成缺陷。
        # 容差 1e-5 而不是 1e-6：adjusted_close 保留 6 位小数，低价股（600180 close=0.61）
        # 的 close×因子 舍入误差就有 1.4e-6。
        inv, big, huge = _row(
            conn,
            f"""
            SELECT count(*) FILTER (WHERE pf IS NOT NULL AND f < pf - 1e-5),
                   count(*) FILTER (WHERE pr IS NOT NULL AND abs(pr) > 0.25),
                   count(*) FILTER (WHERE pr IS NOT NULL AND abs(pr) > 3.0)
            FROM (
                SELECT adjusted_close / NULLIF(close, 0) AS f,
                       lag(adjusted_close / NULLIF(close, 0)) OVER w AS pf,
                       adjusted_close / NULLIF(lag(adjusted_close) OVER w, 0) - 1 AS pr
                FROM {q_ident(STAGING_TABLE)}
                WINDOW w AS (PARTITION BY ticker ORDER BY date)
            ) x
            """,
        )
        chk(
            "复权因子无异常倒退",
            "WARN",
            inv == 0,
            f"因子倒退 {inv} 天（缩股/重组会合法倒退，只作排查线索）",
        )
        # 上限也只作线索不设 FAIL：借壳上市复牌首日没有涨跌幅限制，
        # 实测 8 天里全是 000620 斯太尔(2011)、000156(2012) 这类借壳/重组复牌，
        # 5~20 倍是真实行情而不是复权错误
        chk("复权序列剧烈跳变天数", "WARN", huge == 0, f"单日复权涨跌幅超 300% 共 {huge} 天")
        chk(
            "复权涨跌幅可疑天数",
            "WARN",
            big == 0,
            f"单日超 25% 共 {big} 天（新股上市次日、重组复牌首日属正常）",
        )
    return out


def _rows(conn, sql: str, args: tuple = ()) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return list(cur.fetchall())


def print_checks(checks: Iterable[Check]) -> bool:
    """打印验收清单，返回 FAIL 级是否全部通过。"""
    hard_fail = False
    for name, level, ok, detail in checks:
        mark = "PASS" if ok else ("FAIL" if level == "FAIL" else "WARN")
        print(f"[{mark}] {name}{('：' + detail) if detail else ''}", flush=True)
        if not ok and level == "FAIL":
            hard_fail = True
    return hard_fail


# ── 建索引 ────────────────────────────────────────────────────────────────────


def build_indexes(conn, *, maintenance_mb: int = 768, parallel: int = 2) -> list[str]:
    """在 staging 表上按 stg_ 前缀建回生产表的 4 个索引，已有的跳过（可反复重跑）。

    装载期不建索引、灌完一次建成，是这个方案的全部时间收益来源：排序顺序建索引的成本
    与表大小可预测，而边灌边建要在 1200 万行上维持 4 个索引的随机写。
    PG 默认 maintenance_work_mem 只有 64MB，1200 万行的 unique 索引会退化成多趟外排，
    这里按会话调高并开并行 worker——只影响本次连接，不动服务端配置。
    """
    # 先收掉前面 SELECT 留下的事务：psycopg2 在事务中切换 autocommit 会直接报错
    conn.commit()
    conn.autocommit = True
    did: list[str] = []
    have = {r[0] for r in _rows(conn, _IDX_SQL, (SCHEMA, STAGING_TABLE))}
    with conn.cursor() as cur:
        cur.execute("VACUUM ANALYZE " + q_ident(STAGING_TABLE))
        cur.execute(f"SET maintenance_work_mem = '{int(maintenance_mb)}MB'")
        cur.execute(f"SET max_parallel_maintenance_workers = {int(parallel)}")
        for name, ddl in INDEX_DDL.items():
            if name in have:
                print(f"  跳过（已存在）：{name}", flush=True)
                continue
            print(f"  建索引：{name}", flush=True)
            cur.execute(ddl.format(stg=q_ident(STAGING_TABLE)))
            did.append(name)
    conn.autocommit = False
    return did


# ── 换名 ──────────────────────────────────────────────────────────────────────


def _other_backends(conn) -> list[tuple]:
    """本库上除自己以外的客户端连接（后端 uvicorn / 定时任务还活着就不能换名）。"""
    return _rows(
        conn,
        """
        SELECT pid, application_name, state, left(query, 60)
        FROM pg_stat_activity
        WHERE datname = current_database()
          AND backend_type = 'client backend'
          AND pid <> pg_backend_pid()
        """,
    )


def _constraint_and_index_names(conn, table: str) -> tuple[list[str], list[str]]:
    """一张表上的约束名与纯索引名。约束（主键/unique）只能走 ALTER TABLE RENAME CONSTRAINT，
    直接改它背后的索引名会被 PG 拒绝；纯索引走 ALTER INDEX RENAME。两类必须分开处理。"""
    cons = [
        r[0]
        for r in _rows(
            conn,
            "SELECT conname FROM pg_constraint WHERE conrelid = %s::regclass ORDER BY conname",
            (q_ident(table),),
        )
    ]
    idx = [
        r[0]
        for r in _rows(
            conn,
            "SELECT indexname FROM pg_indexes WHERE schemaname=%s AND tablename=%s "
            "AND indexname <> ALL(%s) ORDER BY indexname",
            (SCHEMA, table, cons),
        )
    ]
    return cons, idx


def _rename_all(conn, table: str, mapping: dict[str, str], done: list[str]) -> None:
    """按 mapping 改这张表上约束与索引的名字，mapping 里没有的不动。"""
    cons, idx = _constraint_and_index_names(conn, table)
    with conn.cursor() as cur:
        for name in cons:
            if name in mapping:
                cur.execute(
                    f"ALTER TABLE {q_ident(table)} RENAME CONSTRAINT {name} TO {mapping[name]}"
                )
                done.append(f"约束 {name} -> {mapping[name]}")
        for name in idx:
            if name in mapping:
                cur.execute(f"ALTER INDEX {q_ident(name)} RENAME TO {mapping[name]}")
                done.append(f"索引 {name} -> {mapping[name]}")


def _begin_rename_txn(conn) -> None:
    """换名前的一致性前置：别的连接没停干净就不动，并且一旦有人抢锁只等 5 秒。

    一次改名会牵动 8 个对象名，绝不能让我们的一次改名把线上查询堵成长等待；
    等不到就整笔事务回滚，表保持原状。
    """
    # 先收掉调用方读表攒下的事务：读锁会一直带到换名那笔事务里，
    # 会让一次本该秒级完成的改名背上长事务快照
    conn.commit()
    others = _other_backends(conn)
    if others:
        raise RuntimeError(
            "还有别的连接在用这个库，先停掉后端（含定时任务）再换名："
            + "; ".join(f"pid={r[0]} {r[1]} {r[2]}" for r in others)
        )
    cur = conn.cursor()
    cur.execute("SET LOCAL lock_timeout = '5s'")


def _staging_indexes_ready(conn) -> list[str]:
    return sorted(
        set(STAGING_TO_CANONICAL) - {r[0] for r in _rows(conn, _IDX_SQL, (SCHEMA, STAGING_TABLE))}
    )


def swap(conn) -> list[str]:
    """整表换名：stock_prices -> _old，stock_prices_new -> stock_prices，索引名归位。

    全程一个事务、只做改名，秒级完成且没有「表存在但没有索引」的中间态。索引之所以要先用
    stg_ 前缀建、到这里才改名：索引名在同一 schema 内全局唯一，_old 还占着
    stock_prices_pkey 等原名，换名前直接建原名会撞名。

    前置硬条件：除本连接外不能有别的客户端连接（每日行情同步定时任务会往价表写）、
    _old 不能已存在（避免覆盖上一次重建留下的备份表）、staging 索引必须齐。
    旧表换名后原样留在库里，回退走 rollback()。
    """
    _begin_rename_txn(conn)
    if not table_exists(conn, STAGING_TABLE) or not table_exists(conn, PROD_TABLE):
        raise RuntimeError(f"换名前 {PROD_TABLE} / {STAGING_TABLE} 必须都在")
    if table_exists(conn, OLD_TABLE):
        raise RuntimeError(f"{OLD_TABLE} 已存在，先人工确认它是不是还要留着")
    missing = _staging_indexes_ready(conn)
    if missing:
        raise RuntimeError(f"staging 索引没建全，不能换名：缺 {missing}")

    done: list[str] = []
    with conn.cursor() as cur:
        cur.execute(f"ALTER TABLE {q_ident(PROD_TABLE)} RENAME TO {OLD_TABLE}")
        done.append(f"{PROD_TABLE} -> {OLD_TABLE}")
        cons, idx = _constraint_and_index_names(conn, OLD_TABLE)
        _rename_all(conn, OLD_TABLE, {n: f"{n}{_OLD_SUFFIX}" for n in cons + idx}, done)

        cur.execute(f"ALTER TABLE {q_ident(STAGING_TABLE)} RENAME TO {PROD_TABLE}")
        done.append(f"{STAGING_TABLE} -> {PROD_TABLE}")
        _rename_all(conn, PROD_TABLE, STAGING_TO_CANONICAL, done)
    conn.commit()
    return done


def rollback(conn) -> list[str]:
    """把 swap 反向执行一次，回到换名前的状态（新表退回 stock_prices_new 带 stg_ 索引）。

    只认「刚 swap 完」那个形状：线上价表的索引名必须正好是换名后那批规范名，
    且 stock_prices_new 不存在——形状不对说明换名后又被动过，宁可停下让人看，
    也不要在猜测的状态上再做一次改名。
    """
    _begin_rename_txn(conn)
    if not table_exists(conn, OLD_TABLE):
        raise RuntimeError(f"{OLD_TABLE} 不存在，没有可回退的换名")
    if table_exists(conn, STAGING_TABLE):
        raise RuntimeError(f"{STAGING_TABLE} 已存在，不是刚换完名的状态")
    cons, idx = _constraint_and_index_names(conn, PROD_TABLE)
    if set(cons + idx) != set(STAGING_TO_CANONICAL.values()):
        raise RuntimeError(
            f"线上价表的约束/索引名已不是换名后的规范名，不能自动回退：{sorted(cons + idx)}"
        )

    done: list[str] = []
    with conn.cursor() as cur:
        cur.execute(f"ALTER TABLE {q_ident(PROD_TABLE)} RENAME TO {STAGING_TABLE}")
        done.append(f"{PROD_TABLE} -> {STAGING_TABLE}")
        _rename_all(conn, STAGING_TABLE, CANONICAL_TO_STAGING, done)

        cur.execute(f"ALTER TABLE {q_ident(OLD_TABLE)} RENAME TO {PROD_TABLE}")
        done.append(f"{OLD_TABLE} -> {PROD_TABLE}")
        cons, idx = _constraint_and_index_names(conn, PROD_TABLE)
        _rename_all(
            conn,
            PROD_TABLE,
            {n: n[: -len(_OLD_SUFFIX)] for n in cons + idx if n.endswith(_OLD_SUFFIX)},
            done,
        )
    conn.commit()
    return done
