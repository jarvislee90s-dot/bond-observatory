"""Bounded, batched local context for one issuer candidate pool.

The issuer candidate list is resolved from the formal DM detail first.  Only the
surviving candidate codes are then joined to local facts — never a full ``SELECT * FROM
bonds`` and never a scan of unrelated bonds' valuation history:

  * one window query for the latest local valuation per candidate as of the node date;
  * one grouped query for local coverage (first/last valuation);
  * one union/grouped query for observed volume and trade days over the shared statistics
    window (missing rows stay ``None`` — never a fabricated 0).

Every statement is parameterized by the candidate codes in bounded chunks, so the number
of SQLite statements does not grow with library size.
"""
from __future__ import annotations

import sqlite3
from datetime import date
from typing import Iterable


CHUNK = 500
DEFAULT_STATS_DAYS = 20


def _chunks(codes: list[str]) -> Iterable[list[str]]:
    for offset in range(0, len(codes), CHUNK):
        yield codes[offset:offset + CHUNK]


def stats_window(connection: sqlite3.Connection, node_date: str,
                 stats_days: int = DEFAULT_STATS_DAYS) -> dict:
    """Shared statistics window ending on ``node_date`` (inclusive).

    The last ``stats_days`` open dates on any market calendar at or before the node date
    define one common window for every candidate, so volume/trade-days are comparable
    across markets.  When no calendar covers the date the window is empty (unknown, not
    fabricated).
    """
    days = max(1, min(int(stats_days or DEFAULT_STATS_DAYS), 250))
    rows = connection.execute(
        "SELECT DISTINCT trade_date FROM market_calendar WHERE is_open=1 AND trade_date<=? "
        "ORDER BY trade_date DESC LIMIT ?",
        (node_date, days),
    ).fetchall()
    dates = sorted(row[0] for row in rows)
    if not dates:
        return {"start": None, "end": node_date, "dates": [], "days": 0, "requested": days}
    return {"start": dates[0], "end": node_date, "dates": dates, "days": len(dates), "requested": days}


def _volume_and_days(connection: sqlite3.Connection, codes: list[str],
                     window: dict) -> dict[str, dict]:
    """Observed volume (万元) and trade days per candidate within the shared window."""
    if not codes or not window.get("start"):
        return {}
    out: dict[str, list[float | int]] = {}
    start, end = window["start"], window["end"]
    for chunk in _chunks(codes):
        placeholders = ",".join("?" for _ in chunk)
        for row in connection.execute(
            "SELECT bond_code, SUM(face) AS face, SUM(days) AS days FROM ("
            " SELECT bond_code, COALESCE(SUM(face_volume_wan),0) AS face, COUNT(*) AS days"
            f"  FROM wind_interbank_daily WHERE fetch_status='OK' AND trade_date BETWEEN ? AND ?"
            f"   AND bond_code IN ({placeholders}) GROUP BY bond_code"
            " UNION ALL"
            " SELECT bond_code, COALESCE(SUM(face_volume_wan),0), COUNT(*)"
            f"  FROM dm_exchange_daily WHERE trade_date BETWEEN ? AND ?"
            f"   AND bond_code IN ({placeholders}) GROUP BY bond_code"
            ") GROUP BY bond_code",
            [start, end, *chunk, start, end, *chunk],
        ):
            out[row[0]] = [row[1], row[2]]
    return {code: {"volume_wan": values[0], "trade_days": values[1]} for code, values in out.items()}


def _latest_valuations(connection: sqlite3.Connection, codes: list[str],
                       node_date: str) -> dict[str, dict]:
    """Latest valuation per candidate with trade_date <= node_date (as-of, never later)."""
    out: dict[str, dict] = {}
    for chunk in _chunks(codes):
        placeholders = ",".join("?" for _ in chunk)
        for row in connection.execute(
            "SELECT bond_code,trade_date,clean_price,ytm_pct,yte_pct FROM ("
            " SELECT bond_code,trade_date,clean_price,ytm_pct,yte_pct,"
            "  row_number() OVER (PARTITION BY bond_code ORDER BY trade_date DESC) AS rn"
            f" FROM dm_valuations WHERE bond_code IN ({placeholders}) AND trade_date<=?"
            ") WHERE rn=1",
            [*chunk, node_date],
        ):
            out[row[0]] = {
                "trade_date": row[1], "clean_price": row[2],
                "ytm_pct": row[3], "yte_pct": row[4],
            }
    return out


def _coverage(connection: sqlite3.Connection, codes: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    if not codes:
        return out
    for chunk in _chunks(codes):
        placeholders = ",".join("?" for _ in chunk)
        for row in connection.execute(
            "SELECT bond_code, MIN(trade_date), MAX(trade_date), COUNT(*)"
            f" FROM dm_valuations WHERE bond_code IN ({placeholders}) GROUP BY bond_code",
            chunk,
        ):
            out[row[0]] = {"first": row[1], "last": row[2], "count": row[3], "local": True}
    return out


def _masters(connection: sqlite3.Connection, codes: list[str]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for chunk in _chunks(codes):
        placeholders = ",".join("?" for _ in chunk)
        for row in connection.execute(
            "SELECT bond_code,short_name,issuer,market,issue_date,interest_start,maturity_date,"
            "callable_flag,perpetual_flag,issue_size_wan "
            f"FROM bonds WHERE bond_code IN ({placeholders})",
            chunk,
        ):
            out[row[0]] = {
                "bond_code": row[0], "short_name": row[1], "issuer": row[2], "market": row[3],
                "issue_date": row[4], "interest_start": row[5], "maturity_date": row[6],
                "callable_flag": row[7], "perpetual_flag": row[8], "issue_size_wan": row[9],
            }
    return out


def resolve_local_context(connection: sqlite3.Connection, codes: list[str],
                          node_date: str | None = None,
                          stats_days: int = DEFAULT_STATS_DAYS) -> dict:
    """Batched local facts for the candidate codes only.

    Statement count is constant: 1 master query + 1 latest-valuation window query + 1
    coverage group query + 1 volume/days union query per 500-code chunk (one chunk for
    normal issuer pools of a few hundred bonds).
    """
    unique = list(dict.fromkeys(str(code) for code in codes if code))
    node = node_date or date.today().isoformat()
    window = stats_window(connection, node, stats_days)
    masters = _masters(connection, unique)
    valuations = _latest_valuations(connection, unique, node)
    coverage = _coverage(connection, unique)
    observed = _volume_and_days(connection, unique, window)
    local: dict[str, dict] = {}
    for code in unique:
        master = dict(masters.get(code) or {})
        observation = observed.get(code) or {}
        master.update({
            "volume_wan": observation.get("volume_wan"),
            "trade_days": observation.get("trade_days"),
            "observed_window": window,
        })
        local[code] = master
    return {
        "local": local,
        "valuations": valuations,
        "coverage": coverage,
        "window": window,
        "node_date": node,
        "stats_days": stats_days,
        "candidate_count": len(unique),
    }
