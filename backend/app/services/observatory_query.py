from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from collections import OrderedDict, defaultdict
from datetime import date, timedelta
from typing import Any

from backend.app.db.connection import open_connection
from workflow.exercise_balance import attach_exercise_balance
from workflow.normalize import number as normalize_number


MARKETS = ("IB", "SH", "SZ", "BJ")
SORTS = {
    "face": "m.face_wan",
    "volume": "m.face_wan",
    "days": "m.trade_days",
    "turnover": "_turnover",
    "maturity": "b.maturity_date",
    "code": "b.bond_code",
    "name": "b.short_name",
    "issuer": "b.issuer",
    "market": "b.market",
}


def _sort_expression(metric: str) -> str:
    """ORDER BY expression for a metric.

    Turnover is not a stored column; it is the same verified

    period-end balance ratio that is returned to the caller, so sorting never
    diverges from the displayed value.
    """
    expression = SORTS.get(metric, DEFAULT_SORT)
    if expression == "_turnover":
        return "(CASE WHEN m.outstanding_wan>0 THEN m.face_wan*100.0/m.outstanding_wan END)"
    return expression
# Only these orderings need the whole-library range aggregate.  Code, name and
# maturity paginate straight off bonds and compute liquidity for the returned
# page instead of grouping millions of daily rows on every request.
RANKED_SORTS = {"face", "volume", "days", "turnover"}
# Unknown sort metrics fall back to code order, which exists in both the
# cached (``b``) and page-only (``b``) query shapes and never names an alias
# that the chosen statement does not define.
DEFAULT_SORT = "b.bond_code"

# One cached range aggregate per database file.  It stores one row per bond
# with activity in the range (not one row per trading day), so even a 50k-bond
# library needs only a few megabytes.  Libraries whose aggregate exceeds the
# row cap fall back to inline aggregation instead of growing the cache.
_AGGREGATE_CACHE_LIMIT = 4
_AGGREGATE_MAX_ROWS = 200_000
_AGGREGATE_LOCK = threading.RLock()
_AGGREGATE_BUILD_LOCKS: dict[str, threading.Lock] = {}
_AGGREGATE_TABLE = "temp.basket_agg"


_AGGREGATE_CACHE: "OrderedDict[str, _AggregateEntry]" = OrderedDict()


def _json(value: str | None, fallback):
    if not value:
        return fallback
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def bond_meta(row: sqlite3.Row | dict, liquidity=None, coverage=None) -> dict[str, Any]:
    data = dict(row)
    code = data["bond_code"]
    extra = _json(data.get("extra_json"), {})
    history = _json(data.get("historical_terms_json"), [])
    if isinstance(history, dict):
        historical = history.get("historicalTerms", [])
        terms = history.get("terms", historical)
    else:
        historical = history
        terms = history
    result = {
        **extra,
        "id": code,
        "code": code,
        "bondCode": code,
        "name": data["short_name"],
        "shortName": data["short_name"],
        "issuer": data["issuer"],
        "issuerId": data["issuer"],
        "market": data["market"],
        "category": data.get("category"),
        "type": data.get("bond_type"),
        "bondType": data.get("bond_type"),
        "issueMethod": data.get("issue_method"),
        "issueDate": data.get("issue_date"),
        "interestStart": data.get("interest_start"),
        "activeFrom": data.get("interest_start") or data.get("issue_date"),
        "issueYear": (data.get("issue_date") or "")[:4] or None,
        "maturityDate": data.get("maturity_date"),
        "firstExerciseDate": data.get("first_exercise_date"),
        "issueSizeWan": data.get("issue_size_wan"),
        "termStructure": data.get("term_structure"),
        "structure": data.get("term_structure"),
        "callableFlag": bool(data.get("callable_flag")),
        "perpetualFlag": bool(data.get("perpetual_flag")),
        "cashflowFlag": bool(data.get("cashflow_flag")),
        "historicalTerms": historical,
        "terms": terms,
        "waves": _json(data.get("waves_json"), []),
        "updatedAt": data.get("updated_at"),
        "liquidity": liquidity or {"faceWan": 0, "tradeDays": 0, "turnoverPct": None},
        "coverage": coverage or {
            "balancePrecision": "none", "balanceExactRows": 0, "balanceApproxRows": 0,
            "windCoverage": "not_collected", "windRows": 0,
            "missingWindInterbankDays": 0, "noTradeDays": 0, "windApplicable": False,
        },
    }
    # Labels are derived from the two independent facts. A bond with no balance rows is
    # "暂无存量", not "Wind 精确"; a bond with missing Wind rows is "缺 N 日".
    coverage = result["coverage"]
    result["coverageLabel"] = _balance_label(coverage)
    result["windCoverageLabel"] = _wind_label(coverage)
    # "Has any approximate row", not "is wholly approximate": a mixed series still needs the
    # approximate-coverage warning, and the approx filter selects it for the same reason.
    result["hasApproxOutstanding"] = int(coverage.get("balanceApproxRows") or 0) > 0
    return result


def _balance_label(coverage: dict) -> str:
    precision = coverage.get("balancePrecision")
    if precision == "exact":
        return "Wind 精确存量"
    if precision == "approx":
        return "DM 发行规模近似"
    if precision == "mixed":
        return (
            f"部分精确（Wind 精确 {int(coverage.get('balanceExactRows') or 0)} 日 · "
            f"DM 近似 {int(coverage.get('balanceApproxRows') or 0)} 日）"
        )
    return "暂无存量记录"


def _wind_label(coverage: dict) -> str:
    state = coverage.get("windCoverage")
    if state == "not_applicable":
        return "银行间量价不适用"
    if state == "not_collected":
        return "银行间量价尚未采集"
    if state == "gaps":
        return f"缺银行间量价 {int(coverage.get('missingWindInterbankDays') or 0)} 日"
    return "银行间量价完整"


def _range(params: dict) -> tuple[str, str]:
    """Basket sort window.

    The picker sends ``sort_start``/``sort_end``; older callers (and the
    dataset browser) send ``start``/``end``.  Either spelling works, and a
    half-supplied pair falls back to the open-ended default for that side.
    """
    start = params.get("sort_start") or params.get("start") or "0001-01-01"
    end = params.get("sort_end") or params.get("end") or "9999-12-31"
    return str(start), str(end)


def _filters(params: dict) -> tuple[str, list]:
    clauses = []
    values: list = []
    search = str(params.get("search") or "").strip()
    if search:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        clauses.append("(b.bond_code LIKE ? ESCAPE '\\' OR b.short_name LIKE ? ESCAPE '\\' OR b.issuer LIKE ? ESCAPE '\\')")
        values.extend((like, like, like))
    for key, column in (("market", "b.market"), ("issuer", "b.issuer"), ("category", "b.category"), ("bond_type", "b.bond_type")):
        value = params.get(key)
        if value:
            clauses.append(f"{column}=?")
            values.append(value)
    exclude = params.get("exclude_ids") or []
    if exclude:
        clauses.append(f"b.bond_code NOT IN ({','.join('?' for _ in exclude)})")
        values.extend(exclude)
    ids = params.get("ids") or []
    if ids:
        clauses.append(f"b.bond_code IN ({','.join('?' for _ in ids)})")
        values.extend(ids)
    tenor_date = params.get("tenor_date")
    if tenor_date:
        tenor = "((julianday(b.maturity_date)-julianday(?))/365.2425)"
        if params.get("tenor_min") is not None:
            clauses.append(f"{tenor}>=?")
            values.extend((tenor_date, float(params["tenor_min"])))
        if params.get("tenor_max") is not None:
            clauses.append(f"{tenor}<=?")
            values.extend((tenor_date, float(params["tenor_max"])))
    start, end = _range(params)
    coverage = params.get("coverage_filter")
    if coverage == "approx":
        clauses.append("EXISTS (SELECT 1 FROM historical_outstanding h WHERE h.bond_code=b.bond_code AND h.is_approx=1)")
    elif coverage == "missing_wind":
        clauses.append("b.market='IB' AND EXISTS (SELECT 1 FROM dm_valuations v WHERE v.bond_code=b.bond_code AND v.trade_date BETWEEN ? AND ? AND NOT EXISTS (SELECT 1 FROM wind_interbank_daily w WHERE w.bond_code=v.bond_code AND w.trade_date=v.trade_date))")
        values.extend((start, end))
    return (" WHERE " + " AND ".join(clauses) if clauses else ""), values


# --------------------------------------------------------------- range cache
#
# The basket needs four range aggregates per bond: traded face, trade days,
# no-trade days and the period-end outstanding balance.  Running those as
# correlated subqueries for every bond is what makes a 50k catalogue slow
# (measured at ~260 ms unfiltered).  The cached aggregate groups each daily
# table once per range into a TEMP table of one row per bond, so paging is a
# join.
#
# Why TEMP tables on a throwaway read-only connection:
#   * writes go to temp store only, never the business database;
#   * nothing is added to the schema, so candidate/main migrations stay valid;
#   * memory is bounded by ``_AGGREGATE_MAX_ROWS``; an oversized library falls
#     back to inline aggregation instead of caching.
#
# WAL invalidation: ``PRAGMA data_version`` changes when *another* connection
# commits.  The cached key is (monitor data_version, file identity, start, end),
# so a package import or date-range delete misses the cache on the very next
# query without relying on main-file mtime, which a WAL commit can leave
# untouched and a reader checkpoint can rewrite without any logical change.


def _file_signature(db_path: str) -> tuple[int, int]:
    """Identity of the database *file*, not its bytes.

    Deliberately inode/device rather than mtime/size: WAL readers checkpoint on
    close, which rewrites the main file and removes the ``-wal`` sidecar without
    any logical change, so mtime-based keys would churn and rebuild the
    aggregate on every request.  What this still catches is the file being
    replaced (restore/export paths), while logical writes are detected by the
    monitor connection's ``PRAGMA data_version``.
    """
    try:
        stat = os.stat(db_path)
        return stat.st_ino, stat.st_dev
    except OSError:
        return 0, 0


class _AggregateEntry:
    """Cached TEMP aggregate plus the monitor that decides if it is current.

    ``monitor`` is a persistent read-only connection; its ``PRAGMA
    data_version`` bumps whenever *another* connection commits.  That is what
    makes the invalidation WAL-safe: a package import or date-range delete
    changes ``data_version`` even when the main file's mtime does not move.

    ``busy`` counts readers currently executing on ``connection``.  Eviction
    waits for it to drain before closing so an in-flight page query cannot hit
    "closed database"; ``retired`` tells a re-check after acquiring ``lock``
    that this entry was replaced meanwhile.
    """

    __slots__ = ("key", "connection", "monitor", "lock", "busy", "retired", "closed")

    def __init__(self, key: tuple, connection: sqlite3.Connection, monitor: sqlite3.Connection):
        self.key = key
        self.connection = connection
        self.monitor = monitor
        self.lock = threading.RLock()
        self.busy = 0
        self.retired = False
        self.closed = False

    def acquire(self) -> bool:
        """Mark the connection in use; False once another thread retired it."""
        with self.lock:
            if self.retired or self.closed:
                return False
            self.busy += 1
            return True

    def release(self) -> None:
        with self.lock:
            self.busy = max(0, self.busy - 1)

    def run(self, sql: str, params: list) -> list:
        """Execute a page query on the cached connection.

        A single sqlite3.Connection is not safe for concurrent ``execute``
        from several threads (interleaved cursors raise "bad parameter or other
        API misuse"), so cached reads serialize on ``lock``.  Each query is a
        small paged read, so this bounds contention to one page at a time.
        """
        with self.lock:
            if self.closed:
                raise sqlite3.ProgrammingError("cached aggregate connection is closed")
            return self.connection.execute(sql, params).fetchall()

    def data_version(self) -> int:
        with self.lock:
            if self.closed:
                return -1
            try:
                row = self.monitor.execute("PRAGMA data_version").fetchone()
                return int(row[0]) if row else -1
            except (sqlite3.DatabaseError, TypeError, IndexError):
                return -1

    def close(self) -> None:
        """Retire now; close immediately only when no query is in flight.

        Eviction can otherwise pull the rug from under an executing page read.
        Readers that are already inside keep the connection alive; the last
        ``release`` (via ``maybe_close``) performs the actual close.
        """
        self.retired = True
        with self.lock:
            if self.busy or self.closed:
                return
            self.closed = True
            for connection in (self.connection, self.monitor):
                try:
                    connection.close()
                except sqlite3.Error:
                    pass

    def maybe_close(self) -> None:
        with self.lock:
            if self.retired and not self.busy and not self.closed:
                self.closed = True
                for connection in (self.connection, self.monitor):
                    try:
                        connection.close()
                    except sqlite3.Error:
                        pass


def _monitor_version(monitor: sqlite3.Connection) -> int:
    try:
        return int(monitor.execute("PRAGMA data_version").fetchone()[0])
    except (sqlite3.DatabaseError, TypeError, IndexError):
        return -1


def _db_path_of(connection: sqlite3.Connection) -> str:
    try:
        row = connection.execute("PRAGMA database_list").fetchone()
        return str(row[2]) if row else ""
    except sqlite3.DatabaseError:
        return ""


def _cache_key(monitor: sqlite3.Connection, db_path: str, start: str, end: str) -> tuple:
    return (_monitor_version(monitor), _file_signature(db_path), str(start), str(end))


def _entry_is_current(entry: "_AggregateEntry", db_path: str, start: str, end: str) -> bool:
    """Compare the cached range against the monitor's live data_version.

    Going through the entry's own lock keeps the version read and the page
    query from interleaving with an eviction close on another thread.
    """
    if entry.key[2:] != (str(start), str(end)):
        return False
    return entry.key[:2] == (entry.data_version(), _file_signature(db_path))


def _build_aggregate(db_path: str, start: str, end: str) -> sqlite3.Connection:
    """Build the per-bond range aggregate into a private TEMP table.

    The table lives in the connection's temp store: the business database and
    its schema stay untouched (no migration, no extra business table), and
    dropping the connection frees the whole aggregate.
    """
    aggregate = open_connection(db_path, readonly=True, verify=False)
    try:
        aggregate.execute("PRAGMA temp_store=MEMORY")
        aggregate.execute(f"DROP TABLE IF EXISTS {_AGGREGATE_TABLE}")
        aggregate.execute(
            "CREATE TEMP TABLE basket_agg ("
            "bond_code TEXT PRIMARY KEY, face_wan REAL NOT NULL, trade_days INTEGER NOT NULL,"
            "no_trade_days INTEGER NOT NULL, outstanding_wan REAL)"
        )
        # SUM/COUNT only see Wind rows with fetch_status='OK'; NO_TRADE is a
        # confirmed zero, counted separately and never folded into the face
        # sum.  A bond with no rows in range has no aggregate row, so the join
        # reports zero face / zero days rather than invented data.
        #
        # The range indexes lead with trade_date, which makes SQLite read the
        # range in date order and then build a temp B-tree for GROUP BY
        # (measured 1-3 s on 3 M daily rows).  Walking the (bond_code,
        # trade_date) primary key instead lets each bond's rows arrive already
        # grouped, which is the same answer in a fraction of the time.
        aggregate.execute(
            "INSERT INTO temp.basket_agg(bond_code, face_wan, trade_days, no_trade_days) "
            "SELECT bond_code, SUM(face), SUM(days), SUM(no_trade) FROM ("
            " SELECT bond_code, COALESCE(SUM(face_volume_wan),0) AS face, COUNT(*) AS days, 0 AS no_trade"
            "  FROM wind_interbank_daily NOT INDEXED WHERE fetch_status='OK' AND trade_date BETWEEN ? AND ? GROUP BY bond_code"
            " UNION ALL SELECT bond_code, COALESCE(SUM(face_volume_wan),0), COUNT(*), 0"
            "  FROM dm_exchange_daily NOT INDEXED WHERE trade_date BETWEEN ? AND ? GROUP BY bond_code"
            " UNION ALL SELECT bond_code, 0, 0, COUNT(*)"
            "  FROM wind_interbank_daily NOT INDEXED WHERE fetch_status='NO_TRADE' AND trade_date BETWEEN ? AND ? GROUP BY bond_code"
            ") GROUP BY bond_code",
            (start, end, start, end, start, end),
        )
        # Period-end verified balance: latest is_approx=0 row inside the window
        # (<= end).  DM approximate issue size is not a turnover denominator, so
        # it stays out and turnover stays NULL (missing) rather than 0%.
        # Period-end balance only from an exact row whose unit evidence is reliable:
        # rows flagged ``待核：`` (unknown unit provenance) stay out of the denominator.
        from backend.app.services import balance_units
        exact_cond = "0=1" if balance_units.unit_version(aggregate) == balance_units.UNIT_LEGACY else "h.is_approx=0 AND h.source_label NOT LIKE '待核%'"
        aggregate.execute(
            "UPDATE temp.basket_agg SET outstanding_wan=("
            " SELECT h.outstanding_wan FROM historical_outstanding h"
            f" WHERE h.bond_code=basket_agg.bond_code AND {exact_cond} AND h.trade_date<=?"
            " ORDER BY h.trade_date DESC LIMIT 1)",
            (end,),
        )
        # End the read transaction so this connection never pins the WAL while
        # it sits in the cache between requests.
        aggregate.commit()
        count = aggregate.execute("SELECT count(*) FROM temp.basket_agg").fetchone()[0]
        if count > _AGGREGATE_MAX_ROWS:
            raise _AggregateTooLarge(count)
        return aggregate
    except Exception:
        aggregate.close()
        raise


class _AggregateTooLarge(Exception):
    def __init__(self, rows: int):
        super().__init__(f"range aggregate has {rows} rows")
        self.rows = rows


def _build_lock(db_path: str) -> threading.Lock:
    with _AGGREGATE_LOCK:
        return _AGGREGATE_BUILD_LOCKS.setdefault(db_path, threading.Lock())


def _cached_aggregate(connection: sqlite3.Connection, start: str, end: str):
    """Return a ready-to-use entry for this range, or None when too large.

    The ``data_version`` comparison runs on ``entry.monitor``, a connection
    that lives as long as the cache entry, so a commit by any other connection
    is always observed.  A racing replace retires the old entry instead of
    closing it outright, so readers already inside finish safely.
    """
    db_path = _db_path_of(connection)
    if not db_path:
        return None
    with _AGGREGATE_LOCK:
        entry = _AGGREGATE_CACHE.get(db_path)
        if entry is not None:
            if _entry_is_current(entry, db_path, start, end) and entry.acquire():
                _AGGREGATE_CACHE.move_to_end(db_path)
                return entry
            _AGGREGATE_CACHE.pop(db_path, None)
            entry.close()
    # Serialize cold builds per database: concurrent requests for the same
    # range would otherwise each scan the daily tables and race to replace one
    # another, which is what turns a burst into multi-second latency.
    with _build_lock(db_path):
        with _AGGREGATE_LOCK:
            entry = _AGGREGATE_CACHE.get(db_path)
            if entry is not None and _entry_is_current(entry, db_path, start, end) and entry.acquire():
                _AGGREGATE_CACHE.move_to_end(db_path)
                return entry
        monitor = open_connection(db_path, readonly=True, verify=False)
        try:
            key = _cache_key(monitor, db_path, start, end)
            try:
                aggregate = _build_aggregate(db_path, start, end)
            except _AggregateTooLarge:
                monitor.close()
                return None
        except Exception:
            monitor.close()
            raise
        entry = _AggregateEntry(key, aggregate, monitor)
        if not entry.acquire():
            entry.close()
            return None
        with _AGGREGATE_LOCK:
            previous = _AGGREGATE_CACHE.pop(db_path, None)
            if previous is not None:
                previous.close()
            _AGGREGATE_CACHE[db_path] = entry
            while len(_AGGREGATE_CACHE) > _AGGREGATE_CACHE_LIMIT:
                _, evicted = _AGGREGATE_CACHE.popitem(last=False)
                evicted.close()
        return entry


def invalidate_basket_cache(db_path=None) -> None:
    """Drop cached aggregates after an in-process write.

    ``packages.commit`` and ``dataset.delete`` already clear ``meta_cache``;
    calling this as well makes the write visible immediately instead of relying
    on ``data_version``/WAL-stat timing.  ``db_path`` narrows the eviction.
    """
    with _AGGREGATE_LOCK:
        keys = list(_AGGREGATE_CACHE) if db_path is None else [k for k in _AGGREGATE_CACHE if k == str(db_path)]
        for path in keys:
            entry = _AGGREGATE_CACHE.pop(path, None)
            if entry is not None:
                entry.close()
        _AGGREGATE_BUILD_LOCKS.clear() if db_path is None else _AGGREGATE_BUILD_LOCKS.pop(str(db_path), None)


def _inline_aggregate_cte() -> str:
    """Inline twin of the cached TEMP aggregate for oversized libraries.

    Same columns/aliases as ``temp.basket_agg`` so the paging statement stays
    a single query.  Placeholders are named to coexist with the filter params.
    """
    return """
      WITH agg AS (
        SELECT bond_code, SUM(face) AS face_wan, SUM(days) AS trade_days,
               SUM(no_trade) AS no_trade_days
        FROM (
          SELECT bond_code, COALESCE(SUM(face_volume_wan),0) AS face, COUNT(*) AS days, 0 AS no_trade
            FROM wind_interbank_daily NOT INDEXED WHERE fetch_status='OK' AND trade_date BETWEEN :agg_start AND :agg_end GROUP BY bond_code
          UNION ALL SELECT bond_code, COALESCE(SUM(face_volume_wan),0), COUNT(*), 0
            FROM dm_exchange_daily NOT INDEXED WHERE trade_date BETWEEN :agg_start AND :agg_end GROUP BY bond_code
          UNION ALL SELECT bond_code, 0, 0, COUNT(*)
            FROM wind_interbank_daily NOT INDEXED WHERE fetch_status='NO_TRADE' AND trade_date BETWEEN :agg_start AND :agg_end GROUP BY bond_code
        ) GROUP BY bond_code
      ),
      balances AS (
        SELECT h.bond_code, h.outstanding_wan,
               row_number() OVER(PARTITION BY h.bond_code ORDER BY h.trade_date DESC) AS rn
        FROM historical_outstanding h
        WHERE h.is_approx=0 AND h.source_label NOT LIKE '待核%'
          AND h.trade_date <= :agg_end
      )
      SELECT agg.bond_code, agg.face_wan, agg.trade_days, agg.no_trade_days, balances.outstanding_wan
      FROM agg LEFT JOIN balances ON balances.bond_code=agg.bond_code AND balances.rn=1
    """


def balance_precision(exact_rows: int, approx_rows: int) -> str:
    """Single source of truth for the four balance states.

    Both the per-bond and the per-page paths call this, so a mixed series can never be
    reported as "exact" by one route and "mixed" by the other.
    """
    if exact_rows and approx_rows:
        return "mixed"
    if exact_rows:
        return "exact"
    if approx_rows:
        return "approx"
    return "none"


def _coverage_batch(connection: sqlite3.Connection, codes: list[str], start: str, end: str) -> dict[str, dict]:
    """Coverage facts for one result page in three set-based queries.

    Per-bond lookups added three round trips per row, which is measurable at 50k bonds, so
    the page's facts are fetched once and joined in Python instead.
    """
    if not codes:
        return {}
    placeholders = ",".join("?" for _ in codes)
    facts: dict[str, dict] = {
        code: {
            "balancePrecision": "none", "balanceExactRows": 0, "balanceApproxRows": 0,
            "balanceFirstDate": None, "balanceLastDate": None,
            "windCoverage": "not_collected", "windRows": 0,
            "missingWindInterbankDays": 0, "noTradeDays": 0, "windApplicable": False,
        }
        for code in codes
    }
    for code, exact, approx, first, last in connection.execute(
        f"SELECT bond_code, SUM(CASE WHEN is_approx=0 AND source_label NOT LIKE '待核%' THEN 1 ELSE 0 END), "
        f"SUM(CASE WHEN is_approx=1 THEN 1 ELSE 0 END), MIN(trade_date), MAX(trade_date) "
        f"FROM historical_outstanding WHERE bond_code IN ({placeholders}) GROUP BY bond_code",
        codes,
    ):
        entry = facts[code]
        entry["balanceExactRows"] = int(exact or 0)
        entry["balanceApproxRows"] = int(approx or 0)
        entry["balanceFirstDate"] = first
        entry["balanceLastDate"] = last
        entry["balancePrecision"] = balance_precision(entry["balanceExactRows"], entry["balanceApproxRows"])
    for code, market in connection.execute(
        f"SELECT bond_code, market FROM bonds WHERE bond_code IN ({placeholders})", codes
    ):
        facts[code]["windApplicable"] = market == "IB"
    for code, rows, no_trade in connection.execute(
        f"SELECT bond_code, count(*), SUM(CASE WHEN fetch_status='NO_TRADE' THEN 1 ELSE 0 END) "
        f"FROM wind_interbank_daily WHERE bond_code IN ({placeholders}) GROUP BY bond_code",
        codes,
    ):
        facts[code]["windRows"] = int(rows or 0)
        facts[code]["noTradeDays"] = int(no_trade or 0)
    gaps = connection.execute(
        f"SELECT v.bond_code, count(*) FROM dm_valuations v "
        f"JOIN bonds b ON b.bond_code=v.bond_code "
        f"WHERE v.bond_code IN ({placeholders}) AND b.market='IB' AND v.trade_date BETWEEN ? AND ? "
        f"AND NOT EXISTS(SELECT 1 FROM wind_interbank_daily w "
        f"WHERE w.bond_code=v.bond_code AND w.trade_date=v.trade_date) "
        f"GROUP BY v.bond_code",
        [*codes, start, end],
    )
    for code, missing in gaps:
        facts[code]["missingWindInterbankDays"] = int(missing or 0)
    for entry in facts.values():
        if not entry["windApplicable"]:
            entry["windCoverage"] = "not_applicable"
        elif not entry["windRows"]:
            entry["windCoverage"] = "not_collected"
        elif entry["missingWindInterbankDays"]:
            entry["windCoverage"] = "gaps"
        else:
            entry["windCoverage"] = "complete"
    return facts


def _coverage_for(connection: sqlite3.Connection, code: str, start: str, end: str) -> dict:
    """Page-scoped coverage facts.

    Balance precision and Wind price coverage are two independent dimensions:
    "no approximate row" does not prove "an exact balance row exists", and a bond
    with no Wind rows at all is not "complete". Both facts are reported
    separately so the UI never labels an unknown as precise.

    ``NO_TRADE`` only exempts its own date (the gap join requires a missing Wind
    row), never the whole bond.
    """
    balances = connection.execute(
        "SELECT SUM(CASE WHEN is_approx=0 AND source_label NOT LIKE '待核%' THEN 1 ELSE 0 END), "
        "SUM(CASE WHEN is_approx=1 THEN 1 ELSE 0 END), "
        "MIN(trade_date), MAX(trade_date) "
        "FROM historical_outstanding WHERE bond_code=?",
        (code,),
    ).fetchone()
    exact_rows = int(balances[0] or 0)
    approx_rows = int(balances[1] or 0)
    # A bond can hold both exact and approximate rows across different dates. Reporting it
    # as "exact" just because one exact row exists would overstate the whole series, so the
    # mixed state is explicit and carries both counts.
    balance = balance_precision(exact_rows, approx_rows)
    market = connection.execute("SELECT market FROM bonds WHERE bond_code=?", (code,)).fetchone()
    market = market[0] if market else None
    # The venue table only exists for interbank bonds; anything else is "not applicable",
    # never an implied complete/zero state.
    applicable = market == "IB"
    wind_rows = connection.execute(
        "SELECT count(*), SUM(CASE WHEN fetch_status='NO_TRADE' THEN 1 ELSE 0 END) "
        "FROM wind_interbank_daily WHERE bond_code=?",
        (code,),
    ).fetchone()
    wind_total = int(wind_rows[0] or 0)
    no_trade_days = int(wind_rows[1] or 0)
    missing = 0
    if applicable:
        missing = connection.execute(
            "SELECT count(*) FROM dm_valuations v JOIN bonds b ON b.bond_code=v.bond_code "
            "WHERE v.bond_code=? AND b.market='IB' AND v.trade_date BETWEEN ? AND ? "
            "AND NOT EXISTS(SELECT 1 FROM wind_interbank_daily w "
            "WHERE w.bond_code=v.bond_code AND w.trade_date=v.trade_date)",
            (code, start, end),
        ).fetchone()[0]
    if not applicable:
        wind = "not_applicable"
    elif not wind_total:
        wind = "not_collected"
    elif int(missing):
        wind = "gaps"
    else:
        wind = "complete"
    return {
        "balancePrecision": balance,
        "balanceExactRows": exact_rows,
        "balanceApproxRows": approx_rows,
        "balanceFirstDate": balances[2],
        "balanceLastDate": balances[3],
        "windCoverage": wind,
        "windRows": wind_total,
        "missingWindInterbankDays": int(missing),
        "noTradeDays": no_trade_days,
        "windApplicable": applicable,
    }


def _liquidity_from_row(data: dict) -> tuple[dict, dict]:
    """Shape one page item's liquidity and coverage.

    A bond with no daily rows in the window has *no* aggregate row, so face and
    trade days stay ``None`` (unknown) rather than becoming a fabricated ``0``.
    A row that exists but sums to zero is a real observed zero and keeps ``0``.
    Turnover additionally needs a verified period-end balance; without one it
    stays ``None`` instead of dividing by an imagined denominator.
    """
    outstanding = data.get("outstanding_wan")
    face = data.get("face_wan")
    turnover = (
        100.0 * face / outstanding
        if isinstance(face, (int, float)) and isinstance(outstanding, (int, float)) and outstanding > 0
        else None
    )
    # ``tradeDays`` is None when the window has no aggregate row: unknown, not a real 0.
    liquidity = {"faceWan": face, "tradeDays": data.get("trade_days"), "turnoverPct": turnover}
    coverage = dict(data.get("coverage") or {})
    coverage.setdefault("balancePrecision", "none")
    coverage.setdefault("windCoverage", "not_collected")
    coverage.setdefault("windApplicable", False)
    coverage.setdefault("missingWindInterbankDays", 0)
    coverage.setdefault("noTradeDays", 0)
    coverage["hasApproxOutstanding"] = int(coverage.get("balanceApproxRows") or 0) > 0
    return liquidity, coverage


def _exercise_evidence(
    connection: sqlite3.Connection,
    items: list[dict],
) -> None:
    """Attach five-session post-exercise evidence to bond items.

    Both the selection payload and the basket page call this so a bond shows the
    same evidence everywhere the UI reads it (``selectedItems`` and the picker's
    ``selectedMap``).  The post-exercise window is derived from the bond's own
    ``firstExerciseDate`` and its own market calendar, *independently of the
    requested display range*: a user who views 2026-06 must still see what the
    five sessions after a 2026-01-22 exercise established.  Quantities are read
    from the whole exercise window, not the display window, so the evidence is
    never truncated away.

    Existing source evidence is kept when the database has no balance rows
    covering the window, so an older bond does not lose what the published
    package already established.
    """
    targets = [item for item in items if item.get("firstExerciseDate")]
    if not targets:
        return
    by_market: dict[str, list[dict]] = defaultdict(list)
    for item in targets:
        market = str(item.get("market") or str(item["id"]).rsplit(".", 1)[-1])
        by_market[market].append(item)
    for market, group in by_market.items():
        codes = [item["id"] for item in group]
        placeholders = ",".join("?" for _ in codes)
        exercises = sorted(item["firstExerciseDate"] for item in group)
        first_exercise, last_exercise = exercises[0], exercises[-1]
        # Enough open sessions after the latest exercise, plus margin for a
        # holiday run, so every bond's five-day window is fully inside the read.
        calendar_end = _shift(last_exercise, 45)
        open_days: set[str] = set()
        closed_days: set[str] = set()
        for row in connection.execute(
            "SELECT trade_date,is_open FROM market_calendar WHERE market=? "
            "AND trade_date BETWEEN ? AND ? ORDER BY trade_date",
            (market, first_exercise, calendar_end),
        ):
            (open_days if row["is_open"] else closed_days).add(row["trade_date"])
        if not open_days:
            continue
        balances: dict[str, list[dict]] = defaultdict(list)
        for row in connection.execute(
            f"SELECT bond_code,trade_date,outstanding_wan FROM historical_outstanding "
            f"WHERE bond_code IN ({placeholders}) AND is_approx=0 AND source_label NOT LIKE '待核%' "
            f"AND trade_date BETWEEN ? AND ? ORDER BY bond_code,trade_date",
            [*codes, first_exercise, calendar_end],
        ):
            balances[row["bond_code"]].append(
                {"id": row["bond_code"], "date": row["trade_date"], "balance": row["outstanding_wan"],
                 "sourceRefs": [{"字段": "historical_outstanding", "值": row["outstanding_wan"]}]}
            )
        for item in group:
            series = balances.get(item["id"]) or []
            # Only replace evidence the database can actually adjudicate; an
            # unrelated bond keeps whatever the package already recorded.
            if not any(row["date"] > item["firstExerciseDate"] for row in series):
                continue
            attach_exercise_balance(item, series, open_days, closed_days, None)


def query_basket_codes(connection: sqlite3.Connection, params: dict, limit: int | None = None) -> dict:
    """Complete code list for a basket filter, without any page cap.

    ``query_basket`` clamps ``page_size`` to 200 because a catalogue page is a display
    concern. Export scopes need every matching bond, so this runs the SAME filters over
    ``bond_code`` only — no liquidity aggregate, no term/exercise evidence — and returns
    the full list. ``limit`` exists so a caller can prove "more than my cap" instead of
    silently receiving a truncated list.
    """
    where, values = _filters(params)
    total = connection.execute(f"SELECT count(*) FROM bonds b{where}", values).fetchone()[0]
    sql = f"SELECT b.bond_code FROM bonds b{where} ORDER BY b.bond_code"
    if limit is not None:
        sql += " LIMIT ?"
        values = [*values, int(limit) + 1]
    codes = [str(row[0]) for row in connection.execute(sql, values)]
    truncated = limit is not None and len(codes) > limit
    if truncated:
        codes = codes[:limit]
    return {"total": int(total), "codes": codes, "truncated": truncated}


def query_basket(connection: sqlite3.Connection, params: dict, facets=None) -> dict:
    page = max(1, int(params.get("page") or 1))
    page_size = min(200, max(1, int(params.get("page_size") or 50)))
    start, end = _range(params)
    where, values = _filters(params)
    total = connection.execute(f"SELECT count(*) FROM bonds b{where}", values).fetchone()[0]
    sort_metric = str(params.get("sort_metric") or "face")
    metric = _sort_expression(sort_metric)
    direction = "ASC" if str(params.get("sort_dir") or "desc").lower() == "asc" else "DESC"
    limit, offset = page_size, (page - 1) * page_size

    if sort_metric in RANKED_SORTS:
        entry = _cached_aggregate(connection, start, end)
        rows = None
        if entry is not None:
            try:
                sql = f"""
                  SELECT b.*, m.face_wan AS face_wan, m.trade_days AS trade_days,
                         m.no_trade_days AS no_trade_days, m.outstanding_wan AS outstanding_wan
                  FROM bonds b LEFT JOIN temp.basket_agg m ON m.bond_code=b.bond_code
                  {where}
                  ORDER BY {metric} {direction} NULLS LAST, b.bond_code ASC LIMIT ? OFFSET ?
                """
                rows = entry.run(sql, [*values, limit, offset])
            except sqlite3.DatabaseError:
                # A concurrent eviction or schema change can invalidate the
                # cached temp table; retry once through the inline path.
                rows = None
            finally:
                entry.release()
                entry.maybe_close()
        if rows is None:
            named = {f"v{index}": value for index, value in enumerate(values)}
            named_where = where
            for index in range(len(values)):
                named_where = named_where.replace("?", f":v{index}", 1)
            named.update({"limit": limit, "offset": offset, "agg_start": start, "agg_end": end})
            rows = connection.execute(
                f"SELECT b.*, m.face_wan AS face_wan, m.trade_days AS trade_days,"
                f" m.no_trade_days AS no_trade_days, m.outstanding_wan AS outstanding_wan"
                f" FROM bonds b LEFT JOIN ({_inline_aggregate_cte()}) m ON m.bond_code=b.bond_code{named_where}"
                f" ORDER BY {metric} {direction} NULLS LAST, b.bond_code ASC LIMIT :limit OFFSET :offset",
                named,
            ).fetchall()
    else:
        # Code/name/maturity pages do not need the library-wide aggregate; the
        # returned page still gets exact liquidity from one grouped query.
        sql = f"SELECT * FROM bonds b{where} ORDER BY {metric} {direction} NULLS LAST, b.bond_code ASC LIMIT ? OFFSET ?"
        rows = connection.execute(sql, [*values, limit, offset]).fetchall()
        page_codes = [row["bond_code"] for row in rows]
        if page_codes:
            placeholders = ",".join("?" for _ in page_codes)
            aggregates = {
                row["bond_code"]: dict(row)
                for row in connection.execute(
                    f"SELECT bond_code, SUM(face) AS face_wan, SUM(days) AS trade_days, SUM(no_trade) AS no_trade_days"
                    f" FROM ("
                    f"  SELECT bond_code, COALESCE(SUM(face_volume_wan),0) AS face, COUNT(*) AS days, 0 AS no_trade"
                    f"   FROM wind_interbank_daily WHERE fetch_status='OK' AND trade_date BETWEEN ? AND ?"
                    f"   AND bond_code IN ({placeholders}) GROUP BY bond_code"
                    f"  UNION ALL SELECT bond_code, COALESCE(SUM(face_volume_wan),0), COUNT(*), 0"
                    f"   FROM dm_exchange_daily WHERE trade_date BETWEEN ? AND ? AND bond_code IN ({placeholders}) GROUP BY bond_code"
                    f"  UNION ALL SELECT bond_code, 0, 0, COUNT(*)"
                    f"   FROM wind_interbank_daily WHERE fetch_status='NO_TRADE' AND trade_date BETWEEN ? AND ?"
                    f"   AND bond_code IN ({placeholders}) GROUP BY bond_code"
                    f" ) GROUP BY bond_code",
                    [start, end, *page_codes, start, end, *page_codes, start, end, *page_codes],
                )
            }
        else:
            aggregates = {}
        rows = [
            {**dict(row), **aggregates.get(row["bond_code"], {}), "outstanding_wan": None}
            for row in rows
        ]

    coverage = _coverage_batch(connection, [row["bond_code"] for row in rows], start, end)
    items = []
    for row in rows:
        data = dict(row)
        data["coverage"] = coverage.get(data["bond_code"]) or _coverage_for(connection, data["bond_code"], start, end)
        if data.get("outstanding_wan") is None:
            # Period-end balance: latest verified (is_approx=0) row at or
            # before the window end.  The start bound only limits the scan; a
            # bond whose last verified balance predates the window must still
            # report it instead of pretending the denominator is missing.
            from backend.app.services import balance_units
            if balance_units.unit_version(connection) == balance_units.UNIT_LEGACY:
                balance = None
            else:
                balance = connection.execute(
                    "SELECT outstanding_wan FROM historical_outstanding WHERE bond_code=? AND is_approx=0 "
                    "AND source_label NOT LIKE '待核%' AND trade_date<=? ORDER BY trade_date DESC LIMIT 1",
                    (data["bond_code"], end),
                ).fetchone()
            data["outstanding_wan"] = balance[0] if balance else None
        liquidity, coverage = _liquidity_from_row(data)
        items.append(bond_meta(data, liquidity, coverage))
    _exercise_evidence(connection, items)
    return {"total": total, "page": page, "page_size": page_size, "items": items, "facets": facets or get_facets(connection)}


def get_facets(connection: sqlite3.Connection) -> dict:
    categories = [row[0] for row in connection.execute("SELECT DISTINCT category FROM bonds WHERE category IS NOT NULL ORDER BY category")]
    types = [row[0] for row in connection.execute("SELECT DISTINCT bond_type FROM bonds WHERE bond_type IS NOT NULL ORDER BY bond_type")]
    return {"markets": list(MARKETS), "categories": categories, "bondTypes": types}


def get_meta(connection: sqlite3.Connection) -> dict:
    defaults = [row[0] for row in connection.execute("SELECT bond_code FROM bonds ORDER BY bond_code LIMIT 4")]
    items = []
    if defaults:
        rows = connection.execute(f"SELECT * FROM bonds WHERE bond_code IN ({','.join('?' for _ in defaults)}) ORDER BY bond_code", defaults)
        items = [bond_meta(row) for row in rows]
    bounds = connection.execute("SELECT min(trade_date),max(trade_date) FROM market_calendar").fetchone()
    observed = connection.execute("SELECT min(trade_date),max(trade_date) FROM dm_valuations").fetchone()
    registries = connection.execute("SELECT * FROM curve_registry ORDER BY family").fetchall()
    families = [row["family"] for row in registries]
    tenors = {}
    coverage = {}
    curve_items = []
    for family in families:
        values = [row[0] for row in connection.execute(
            "SELECT DISTINCT tenor_years FROM benchmark_curves b JOIN curve_registry r ON r.curve_id=b.curve_id WHERE r.family=? ORDER BY tenor_years", (family,)
        )]
        tenors[family] = values
        coverage[family] = connection.execute(
            "SELECT max(b.trade_date) FROM benchmark_curves b JOIN curve_registry r ON r.curve_id=b.curve_id WHERE r.family=?", (family,)
        ).fetchone()[0]
        for tenor in values:
            curve_items.append({"id": f"curve:{family}:{tenor:g}", "kind": "curve", "name": f"{family} {tenor:g}Y", "family": family, "tenor": tenor})
    return {
        "defaultIds": defaults,
        "defaultItems": items,
        "calendarBounds": {"first": bounds[0], "last": bounds[1]},
        "observationBounds": {"first": observed[0], "last": observed[1]},
        "curveFamilies": families,
        "curveTenors": tenors,
        "curveCoverage": coverage,
        "curveItems": curve_items,
        "facets": get_facets(connection),
    }


def list_issuers(connection: sqlite3.Connection, query: str, limit: int = 30) -> list[dict]:
    like = f"%{query.strip()}%"
    return [dict(row) for row in connection.execute(
        "SELECT issuer,count(*) AS bondCount FROM bonds WHERE (?='' OR issuer LIKE ?) GROUP BY issuer ORDER BY issuer LIMIT ?",
        (query.strip(), like, min(100, max(1, limit))),
    )]


def _source(table: str, code: str, day: str, label: str, raw: str | None) -> dict:
    digest = hashlib.sha256(f"{table}|{code}|{day}|{label}|{raw or ''}".encode()).hexdigest()
    return {"file": f"sqlite:///{table}/{code}/{day}", "sha256": digest, "来源": label, "raw": raw}


def _ref(base: dict, field: str, value) -> dict:
    return {**base, "字段": field, "值": value}


def _basis_tenors(data: dict, legacy_tenor) -> tuple[float | None, float | None]:
    """Return (YTM tenor, YTE tenor) from source_json, falling back to legacy column."""
    ytm = yte = None
    raw = data.get("source_json")
    if isinstance(raw, str) and raw:
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                ytm = normalize_number(obj.get("ytm_years"))
                yte = normalize_number(obj.get("yte_years"))
        except (TypeError, ValueError):
            pass
    if ytm is None and yte is None:
        ytm = yte = normalize_number(legacy_tenor)
    return ytm, yte


def _yield(value, basis: str, tenor, source: dict) -> dict | None:
    clean = normalize_number(value)
    if clean is None:
        return None
    return {"yieldPct": clean, "yieldBasis": basis, "tenor": tenor, "tenorYears": tenor, "tenorSource": "DM 同日平台期限" if tenor is not None else None, "spreadEligible": tenor is not None, "status": "source_observed", "sourceRefs": [source]}


def _trade_from_row(row: sqlite3.Row | dict) -> dict:
    data = dict(row)
    code, day = data["bond_code"], data["trade_date"]
    base = _source("dm_trades", code, day, data.get("channel") or "DM", data.get("source_json"))
    base.update({"时点": data.get("trade_time"), "渠道": data.get("channel"), "dedupHash": data.get("dedup_hash")})
    ytm_tenor, yte_tenor = _basis_tenors(data, data.get("tenor_years"))
    yields = [item for item in (_yield(data.get("ytm_pct"), "YTM", ytm_tenor, base),
                                _yield(data.get("yte_pct"), "YTE", yte_tenor, base)) if item]
    basis = data.get("yield_basis")
    if basis == "RAW":
        display = normalize_number(data.get("display_yield_pct"))
        preferred = {
            "yieldPct": display, "yieldBasis": "RAW", "tenor": None, "tenorYears": None,
            "tenorSource": None, "spreadEligible": False,
            "status": "source_observed" if display is not None else "unknown",
            "sourceRefs": [base],
        } if display is not None else {}
    else:
        matched = next((item for item in yields if item["yieldBasis"] == basis), None)
        preferred = matched if matched is not None else (yields[-1] if basis is None and yields else {})
    return {
        "id": code, "date": day, "time": data.get("trade_time"), "kind": "trade",
        "basis": "DM 来源记录 · 净价", "price": normalize_number(data.get("clean_price")),
        "volumeWan": data.get("volume_wan"), "source": base, "sourceRefs": [base], "yields": yields,
        "priceFlag": data.get("price_flag"), **preferred,
    }


def _trade_summaries(connection: sqlite3.Connection, ids: list[str], start: str, end: str) -> list[dict]:
    placeholders = ",".join("?" for _ in ids)
    price_sql = f"""
      WITH ranked AS (
        SELECT bond_code,trade_date,clean_price,channel,source_json,
          row_number() OVER(PARTITION BY bond_code,trade_date ORDER BY clean_price) rn,
          count(*) OVER(PARTITION BY bond_code,trade_date) n,
          count(*) OVER(PARTITION BY bond_code,trade_date) trade_count
        FROM dm_trades WHERE bond_code IN ({placeholders}) AND trade_date BETWEEN ? AND ? AND clean_price IS NOT NULL
      ) SELECT bond_code,trade_date,avg(clean_price) price,max(trade_count) trade_count,max(channel) channel,max(source_json) source_json
        FROM ranked WHERE rn IN ((n+1)/2,(n+2)/2) GROUP BY bond_code,trade_date ORDER BY trade_date,bond_code
    """
    summaries = []
    for row in connection.execute(price_sql, [*ids, start, end]):
        data = dict(row)
        base = _source("dm_trades", data["bond_code"], data["trade_date"], data["channel"], data["source_json"])
        source = _ref(base, "netPrice", data["price"])
        summaries.append({"id": data["bond_code"], "date": data["trade_date"], "kind": "trade", "summaryMetric": "price", "tradeCount": data["trade_count"], "basis": "DM 来源记录 · 净价", "price": data["price"], "source": source, "sourceRefs": [source]})
    yield_sql = f"""
      WITH ranked AS (
        SELECT bond_code,trade_date,yield_basis,display_yield_pct,tenor_years,channel,source_json,
          row_number() OVER(PARTITION BY bond_code,trade_date,yield_basis ORDER BY display_yield_pct) rn,
          count(*) OVER(PARTITION BY bond_code,trade_date,yield_basis) n,
          avg(tenor_years) OVER(PARTITION BY bond_code,trade_date,yield_basis) mean_tenor
        FROM dm_trades WHERE bond_code IN ({placeholders}) AND trade_date BETWEEN ? AND ? AND display_yield_pct IS NOT NULL
      ) SELECT bond_code,trade_date,yield_basis,avg(display_yield_pct) yield_pct,avg(mean_tenor) tenor,max(channel) channel,max(source_json) source_json,count(*) trade_count
        FROM ranked WHERE rn IN ((n+1)/2,(n+2)/2) GROUP BY bond_code,trade_date,yield_basis
    """
    for row in connection.execute(yield_sql, [*ids, start, end]):
        data = dict(row)
        basis = data["yield_basis"] or "RAW"
        base = _source("dm_trades", data["bond_code"], data["trade_date"], data["channel"], data["source_json"])
        source = _ref(base, "displayYieldPct", data["yield_pct"])
        tenor = data["tenor"]
        summaries.append({"id": data["bond_code"], "date": data["trade_date"], "kind": "trade", "summaryMetric": "yield", "basis": f"DM 来源 · {basis}", "price": None, "yieldPct": data["yield_pct"], "yieldBasis": basis, "tenor": tenor, "tenorYears": tenor, "tenorSource": "DM 同日平台期限" if tenor is not None else None, "spreadEligible": tenor is not None, "source": source, "sourceRefs": [source], "tradeCount": connection.execute("SELECT count(*) FROM dm_trades WHERE bond_code=? AND trade_date=? AND yield_basis IS ?", (data["bond_code"], data["trade_date"], data["yield_basis"])).fetchone()[0]})
    return summaries


def _shift(day: str, days: int) -> str:
    """Shift an ISO date, returning the input unchanged when unparseable."""
    try:
        return (date.fromisoformat(day) + timedelta(days=days)).isoformat()
    except (TypeError, ValueError):
        return day


def _coverage_alerts(connection: sqlite3.Connection, ids: list[str], start: str, end: str) -> dict:
    approx, missing = [], []
    for code in ids:
        bond = connection.execute("SELECT market FROM bonds WHERE bond_code=?", (code,)).fetchone()
        if not bond:
            continue
        if connection.execute("SELECT 1 FROM historical_outstanding WHERE bond_code=? AND is_approx=1 LIMIT 1", (code,)).fetchone():
            approx.append({"bondCode": code, "reason": "DM 发行规模近似"})
        if bond[0] == "IB":
            rows = connection.execute(
                "SELECT v.trade_date FROM dm_valuations v WHERE v.bond_code=? AND v.trade_date BETWEEN ? AND ? AND NOT EXISTS(SELECT 1 FROM wind_interbank_daily w WHERE w.bond_code=v.bond_code AND w.trade_date=v.trade_date) ORDER BY v.trade_date",
                (code, start, end),
            ).fetchall()
            if rows:
                missing.append({"bondCode": code, "missingDays": len(rows), "firstDate": rows[0][0], "lastDate": rows[-1][0]})
    return {"approxOutstanding": approx, "missingWindInterbank": missing}


def get_selection(connection: sqlite3.Connection, params: dict) -> dict:
    ids = list(dict.fromkeys(params.get("ids") or []))
    start, end = _range(params)
    details = bool(params.get("details"))
    warmup = max(0, int(params.get("warmupDays") or params.get("warmup_days") or 0))
    # The frontend asks for a warm-up margin so moving averages and period
    # volumes have history before the visible range.  It is a real calendar
    # shift in both directions, and the calendar payload must match it.
    low = _shift(start, -warmup) if warmup else start
    high = _shift(end, warmup) if warmup else end
    if not ids:
        return {"observations": [], "quantities": [], "curveNodes": [], "curveTenors": {}, "calendar": {m: [] for m in MARKETS}, "closedCalendar": {m: [] for m in MARKETS}, "sourceRows": [], "coverageAlerts": {"approxOutstanding": [], "missingWindInterbank": []}, "selectedItems": [], "start": start, "end": end}
    placeholders = ",".join("?" for _ in ids)
    observations, source_rows = [], []
    quantities: dict[tuple[str, str], dict] = {}
    bonds = {row["bond_code"]: bond_meta(row) for row in connection.execute(f"SELECT * FROM bonds WHERE bond_code IN ({placeholders})", ids)}

    def quantity_for(code: str, day: str) -> dict:
        return quantities.setdefault(
            (code, day),
            {"id": code, "date": day,
             "market": bonds.get(code, {}).get("market") or code.rsplit(".", 1)[-1],
             "sourceRefs": []},
        )

    for row in connection.execute(f"SELECT * FROM dm_valuations WHERE bond_code IN ({placeholders}) AND trade_date BETWEEN ? AND ? ORDER BY trade_date,bond_code", [*ids, low, high]):
        data = dict(row)
        code, day = data["bond_code"], data["trade_date"]
        base = _source("dm_valuations", code, day, data["valuation_source"], data.get("source_json"))
        ytm_tenor, yte_tenor = _basis_tenors(data, data.get("tenor_years"))
        yields = [item for item in (_yield(data.get("ytm_pct"), "YTM", ytm_tenor, base),
                                    _yield(data.get("yte_pct"), "YTE", yte_tenor, base)) if item]
        preferred = yields[-1] if yields else {}
        observation = {"id": code, "date": day, "kind": "valuation", "basis": data["valuation_source"], "price": normalize_number(data.get("clean_price")), "source": base, "sourceRefs": [base], "yields": yields, **preferred}
        observations.append(observation)
        source_rows.append({"代码": code, "日期": day, "口径": data["valuation_source"], **base, "净价": data.get("clean_price"), "YTM": data.get("ytm_pct"), "YTE": data.get("yte_pct")})
    for table, basis, price_field, face_field in (
        ("wind_interbank_daily", "Wind 日成交均价", "avg_price1", "volume_face10000"),
        ("dm_exchange_daily", "DM 日成交均价", "dm_daily_avg_price", "dm_daily_face"),
    ):
        for row in connection.execute(f"SELECT * FROM {table} WHERE bond_code IN ({placeholders}) AND trade_date BETWEEN ? AND ? ORDER BY trade_date,bond_code", [*ids, low, high]):
            data = dict(row)
            code, day = data["bond_code"], data["trade_date"]
            base = _source(table, code, day, data["source_label"], data.get("source_json"))
            price = normalize_number(data.get("avg_clean_price"))
            face = data.get("face_volume_wan")
            if price is not None:
                source = _ref(base, price_field, price)
                observations.append({"id": code, "date": day, "kind": "dailySummary", "basis": basis, "price": price, "source": source, "sourceRefs": [source]})
            quantity = quantity_for(code, day)
            if table == "wind_interbank_daily":
                # fetch_status is the three-state contract: OK carries values,
                # NO_TRADE is a confirmed empty session, and its NULL face must
                # stay missing rather than becoming a fabricated zero.
                quantity["fetchStatus"] = data.get("fetch_status")
                quantity["hasTrade"] = data.get("fetch_status") == "OK"
                if data.get("fetch_status") == "NO_TRADE":
                    quantity["faceStatus"] = "confirmed_empty"
                    quantity.setdefault("face", None)
                elif face is not None:
                    quantity["face"] = face
                    quantity["faceStatus"] = "valid"
                    quantity["sourceRefs"].append(_ref(base, face_field, face))
            elif face is not None:
                quantity["face"] = face
                quantity["faceStatus"] = "valid"
                quantity["sourceRefs"].append(_ref(base, face_field, face))
            if data.get("amount_wan") is not None:
                quantity["amount"] = data["amount_wan"]
                quantity["sourceRefs"].append(_ref(base, "amount1", data["amount_wan"]))
    for row in connection.execute(f"SELECT * FROM historical_outstanding WHERE bond_code IN ({placeholders}) AND trade_date BETWEEN ? AND ? ORDER BY trade_date,bond_code", [*ids, low, high]):
        data = dict(row)
        code, day = data["bond_code"], data["trade_date"]
        base = _source("historical_outstanding", code, day, data["source_label"], str(data.get("is_approx")))
        quantity = quantity_for(code, day)
        # Only verified exact rows (is_approx=0, not unit-pending) are a usable turnover
        # denominator.  Approximate rows stay available for display under ``balanceApprox``
        # and pending rows under ``balancePending`` — neither ever becomes ``balance``.
        exact_verified = int(data.get("is_approx") or 0) == 0 and not str(data.get("source_label") or "").startswith("待核")
        if exact_verified:
            quantity["balance"] = data["outstanding_wan"]
            quantity["isApprox"] = False
        elif int(data.get("is_approx") or 0) == 1:
            quantity["balanceApprox"] = data["outstanding_wan"]
            quantity["isApprox"] = True
        else:
            quantity["balancePending"] = data["outstanding_wan"]
            quantity["isPendingUnit"] = True
        quantity["sourceRefs"].append(_ref(base, "historical_outstanding", data["outstanding_wan"]))
    if details:
        raw = connection.execute(f"SELECT * FROM dm_trades WHERE bond_code IN ({placeholders}) AND trade_date BETWEEN ? AND ? ORDER BY trade_date,trade_time,bond_code", [*ids, low, high])
        observations.extend(_trade_from_row(row) for row in raw)
    else:
        observations.extend(_trade_summaries(connection, ids, low, high))
    calendar = {market: [] for market in MARKETS}
    closed = {market: [] for market in MARKETS}
    for row in connection.execute("SELECT market,trade_date,is_open FROM market_calendar WHERE trade_date BETWEEN ? AND ? ORDER BY trade_date", (low, high)):
        (calendar if row[2] else closed)[row[0]].append(row[1])
    family = params.get("family")
    curve_params: list = []
    curve_where = ""
    if family:
        curve_where = "WHERE r.family=?"
        curve_params.append(family)
    curve_nodes, curve_tenors = [], defaultdict(set)
    for row in connection.execute(f"SELECT r.family,b.* FROM benchmark_curves b JOIN curve_registry r ON r.curve_id=b.curve_id {curve_where} AND b.trade_date BETWEEN ? AND ? ORDER BY b.trade_date,r.family,b.tenor_years" if curve_where else "SELECT r.family,b.* FROM benchmark_curves b JOIN curve_registry r ON r.curve_id=b.curve_id WHERE b.trade_date BETWEEN ? AND ? ORDER BY b.trade_date,r.family,b.tenor_years", [*curve_params, low, high]):
        node = {"family": row["family"], "curveId": row["curve_id"], "date": row["trade_date"], "tenor": row["tenor_years"], "value": row["yield_pct"], "source": _source("benchmark_curves", row["curve_id"], row["trade_date"], row["family"], row["source_json"])}
        curve_nodes.append(node)
        curve_tenors[row["family"]].add(row["tenor_years"])
        source_rows.append({"曲线": row["family"], "日期": row["trade_date"], "期限": row["tenor_years"], "收益率": row["yield_pct"], **node["source"]})
    quantity_rows = sorted(quantities.values(), key=lambda row: (row["date"], row["id"]))
    for row in quantity_rows:
        for ref in row["sourceRefs"]:
            source_rows.append({"代码": row["id"], "日期": row["date"], "口径": "量能", **ref})
    selected_items = list(bonds.values())
    # Exercise evidence is read from each bond's own market calendar and the
    # full window after its first exercise date, not from the display range:
    # a user viewing a later period must still see what the five post-exercise
    # sessions established.  The shared helper also serves the basket page, so
    # ``selectedItems`` and the picker's ``selectedMap`` agree.
    _exercise_evidence(connection, selected_items)
    return {
        "observations": observations, "quantities": quantity_rows, "curveNodes": curve_nodes,
        "curveTenors": {key: sorted(value) for key, value in curve_tenors.items()}, "calendar": calendar,
        "closedCalendar": closed, "sourceRows": source_rows, "coverageAlerts": _coverage_alerts(connection, ids, start, end),
        "selectedItems": selected_items, "start": start, "end": end,
    }


def get_trades_page(connection: sqlite3.Connection, bond_code: str, start: str, end: str, page: int, page_size: int) -> dict:
    page = max(1, page)
    page_size = min(500, max(1, page_size))
    total = connection.execute("SELECT count(*) FROM dm_trades WHERE bond_code=? AND trade_date BETWEEN ? AND ?", (bond_code, start, end)).fetchone()[0]
    rows = connection.execute("SELECT * FROM dm_trades WHERE bond_code=? AND trade_date BETWEEN ? AND ? ORDER BY trade_date,trade_time,dedup_hash LIMIT ? OFFSET ?", (bond_code, start, end, page_size, (page - 1) * page_size))
    return {"total": total, "page": page, "page_size": page_size, "items": [_trade_from_row(row) for row in rows]}
