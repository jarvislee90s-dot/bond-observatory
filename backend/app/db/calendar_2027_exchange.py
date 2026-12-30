"""2027 mainland on-exchange trading days, not settlement or interbank days."""
from __future__ import annotations

import logging
import sqlite3
from datetime import date, timedelta

# Independently checked annual notices, all published on 2026-12-23:
# SH: 上证函〔2026〕4229号 https://www.sse.com.cn/disclosure/announcement/general/c/c_20261223_10841920.shtml
# SZ: 深证会〔2026〕492号 https://www.szse.cn/disclosure/notice/general/t20261223_624535.html
# BJ: 北证公告〔2026〕52号 https://www.bse.cn/important_news/200030305.html
# Each specifies these same seven closures and ordinary weekends. Share the
# date facts, not provenance: no market inherits its data from another market.
_CLOSURES = (
    ("01-01", "01-03"), ("02-05", "02-13"), ("04-03", "04-05"),
    ("05-01", "05-05"), ("06-09", "06-09"), ("09-15", "09-15"),
    ("10-01", "10-07"),
)
_NOTICES = {
    "SH": ("sse_2026-12-23", _CLOSURES),
    "SZ": ("szse_2026-12-23", _CLOSURES),
    "BJ": ("bse_2026-12-23", _CLOSURES),
}
EXCHANGES = tuple(_NOTICES)

# Explicit old values in the released v0.1.0 fallback; no owner or version
# metadata exists beyond market/date/source/flag. Never infer other old rows.
_LEGACY_FLAGS = {
    "01-04": 0, "01-05": 0, "01-06": 0, "04-06": 0, "06-09": 1,
    "06-11": 0, "06-14": 0, "09-13": 0, "09-14": 0, "10-08": 0,
}
_LOGGER = logging.getLogger(__name__)


def exchange_source(market: str) -> str:
    return _NOTICES[market][0]


def official_exchange_2027(market: str) -> dict[str, int]:
    _, closures = _NOTICES[market]
    calendar = {}
    first = date(2027, 1, 1)
    for offset in range((date(2028, 1, 1) - first).days):
        day = first + timedelta(days=offset)
        key = day.isoformat()
        calendar[key] = int(day.weekday() < 5 and not any(lo <= key[5:] <= hi for lo, hi in closures))
    return calendar


def migrate_legacy_exchange_2027(connection: sqlite3.Connection) -> None:
    """Repair only exact old fallback rows within the caller's calendar transaction.

    Do not backfill missing dates or relabel already-correct values. An edit
    retaining both the old flag and 'fallback' is indistinguishable from a
    released row; explicitly custom/source-attributed edits always survive.
    """
    for market in EXCHANGES:
        calendar = official_exchange_2027(market)
        dates = [f"2027-{md}" for md in _LEGACY_FLAGS]
        connection.executemany(
            "UPDATE market_calendar SET is_open=?,source=? "
            "WHERE market=? AND trade_date=? AND source='fallback' AND is_open=?",
            ((calendar[d], exchange_source(market), market, d, _LEGACY_FLAGS[d[5:]]) for d in dates),
        )
        placeholders = ",".join("?" for _ in dates)
        conflicts = [day for day, flag in connection.execute(
            f"SELECT trade_date,is_open FROM market_calendar WHERE market=? AND trade_date IN ({placeholders})",
            (market, *dates),
        ) if flag != calendar[day]]
        if conflicts:
            _LOGGER.warning("Preserved conflicting non-fallback 2027 %s calendar dates: %s",
                            market, ", ".join(sorted(conflicts)))
