"""Regular interbank bond-market calendar, not the retail counter calendar."""
from __future__ import annotations

import logging
import sqlite3
from datetime import date, timedelta

# CFETS, China Central Depository & Clearing, and Shanghai Clearing House:
# https://www.shclearing.com.cn/xwgg/tzgg/202612/t20261221_1925915.html
SOURCE = "cfets_cdc_shch_2026-12-21"
_CLOSED_RANGES = (
    ("01-01", "01-03"),
    ("02-05", "02-13"),
    ("04-03", "04-05"),
    ("05-01", "05-05"),
    ("06-09", "06-09"),
    ("09-15", "09-15"),
    ("10-01", "10-07"),
)
_OPEN_WEEKENDS = frozenset(("01-31", "02-14", "05-08", "09-26", "10-09"))

# Only these dates disagreed with the released v0.1.0 fallback. The legacy
# value is the opposite of the official flag for each of these dates.
_LEGACY_DIFFERENCES = (
    "01-04", "01-05", "01-06", "01-31", "02-14", "04-06", "05-08",
    "06-09", "06-11", "06-14", "09-13", "09-14", "09-26", "10-08", "10-09",
)
_LOGGER = logging.getLogger(__name__)


def official_ib_2027() -> dict[str, int]:
    first = date(2027, 1, 1)
    result = {}
    for offset in range((date(2028, 1, 1) - first).days):
        day = first + timedelta(days=offset)
        key = day.isoformat()
        month_day = key[5:]
        is_open = month_day in _OPEN_WEEKENDS or (
            day.weekday() < 5
            and not any(start <= month_day <= end for start, end in _CLOSED_RANGES)
        )
        result[key] = int(is_open)
    return result


def migrate_legacy_ib_2027(connection: sqlite3.Connection) -> None:
    """Correct only released fallback rows that still match the old flag.

    Do not insert missing dates, reclassify matching dates or overwrite
    authoritative/custom rows. Source + released flag is the available
    provenance; a custom edit must carry a non-fallback source to distinguish
    it from an untouched legacy row with the same value.
    """
    calendar = official_ib_2027()
    corrections = [(f"2027-{day}", calendar[f"2027-{day}"]) for day in _LEGACY_DIFFERENCES]
    with connection:
        connection.executemany(
            "UPDATE market_calendar SET is_open=?,source=? "
            "WHERE market='IB' AND trade_date=? AND source='fallback' AND is_open=?",
            ((official, SOURCE, key, 1 - official) for key, official in corrections),
        )
        existing = dict(connection.execute(
            "SELECT trade_date,is_open FROM market_calendar WHERE market='IB' "
            "AND trade_date BETWEEN '2027-01-01' AND '2027-12-31'"
        ))
    conflicts = [key for key, official in corrections if key in existing and existing[key] != official]
    if conflicts:
        _LOGGER.warning("Preserved conflicting non-fallback 2027 IB calendar dates: %s", ", ".join(conflicts))
