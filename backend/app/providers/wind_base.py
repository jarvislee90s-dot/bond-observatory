"""Shared Wind driver contract: value parsing, unit conversion and the driver ABC.

Two rules this module exists to keep identical on macOS and Windows:
  * ``b_dq_amount`` is yuan and must be divided by 10000 exactly once;
  * a cell that is empty, ``#N/A``, ``--`` or a WIND loading token is *unresolved* — never 0
    and never a fabricated value. "Confirmed blank" (a stable read of an empty cell) is a
    different fact from "not confirmed", and only the former may become NO_TRADE.
"""
from __future__ import annotations

import math
from abc import ABC, abstractmethod
from typing import Any

from backend.app.providers.base import ProviderHealth

#: Positive control from the probe report.  The add-in's raw units are mixed:
#: ``b_dq_amount`` is yuan, while ``b_info_outstandingbalance`` is 亿元 (100 million
#: yuan).  ``b_dq_volume(...,10000)`` is already face amount in 万元.
CONTROL_CODE = "232680045.IB"
CONTROL_DATE = "2026-10-30"
CONTROL_EXPECTED = {"b_dq_volume": 332000.0, "b_dq_amount": 3324050400.0,
                    "b_dq_avgprice": 100.122}
BALANCE_YI_TO_WAN = 10000.0

#: Displayed WIND/Excel states that mean "still working", not "no data".
PENDING_TOKENS = ("fetch", "retrieving", "加载", "计算中", "#n/a", "#busy!", "#value!", "#name?")
#: Excel error codes seen through COM (0x800A07xx family) are reported as large ints.
EXCEL_ERRORS = {0x800a07d0, 0x800a07d7, 0x800a07df, 0x800a07e2, 0x800a07e7, 0x800a07ec,
                0x800a07f4, 0x800a07fa, 2146826281, 2146826288, 2146826259, 2146826252,
                2146826273, 2146826246, 2146826255}


class WindDriverUnavailableError(RuntimeError):
    """The driver exists but cannot run (no Excel, automation denied, add-in missing)."""


def is_pending(value: Any) -> bool:
    text = str(value or "").strip().lower()
    if not text:
        return False
    return any(token in text for token in PENDING_TOKENS)


def cell_state(value: Any) -> str:
    """Classify one read cell: ``number``, ``blank``, ``pending`` or ``invalid``.

    ``blank`` and ``pending`` must not be conflated: only a blank on a *finished* read means
    "confirmed no trade", while a pending token means "ask again later". A cell containing a
    formula's own text (e.g. an AppleScript write that landed as a string) is ``invalid`` —
    accepting it would store a formula as a price.
    """
    if value is None:
        return "blank"
    if isinstance(value, bool):
        return "invalid"
    if isinstance(value, int) and (value & 0xFFFFFFFF) in EXCEL_ERRORS:
        return "pending"
    if isinstance(value, (int, float)):
        return "number" if math.isfinite(float(value)) else "invalid"
    text = str(value).strip()
    if not text:
        return "blank"
    if is_pending(text):
        return "pending"
    if text.startswith("=") or "(" in text and ")" in text:
        return "invalid"
    if text in ("--", "-", "#N/A", "#VALUE!", "#NAME?", "#BUSY!", "#REF!"):
        return "pending"
    try:
        number = float(text.replace(",", ""))
    except ValueError:
        return "invalid"
    return "number" if math.isfinite(number) else "invalid"


def parse_wind_cell_value(value: Any) -> float | None:
    """Normalise one WIND cell. Booleans, error codes, blanks and texts become ``None``."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int) and not isinstance(value, bool) and (value & 0xFFFFFFFF) in EXCEL_ERRORS:
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    text = str(value).strip().replace(",", "")
    if not text or text in ("--", "-", "#N/A", "#VALUE!", "#NAME?", "#BUSY!", "#REF!"):
        return None
    if is_pending(text):
        return None
    try:
        number = float(text)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def convert_yuan_to_wan(raw_amount_yuan: float | None) -> float | None:
    """``b_dq_amount`` is yuan; the schema stores 万元. Exactly one division."""
    if raw_amount_yuan is None:
        return None
    return raw_amount_yuan / 10000.0


def convert_yi_to_wan(raw_balance_yi: float | None) -> float | None:
    """``b_info_outstandingbalance`` is 亿元; ``outstanding_wan`` is 万元.

    Independent issuer disclosures pin the add-in's unit:
      149358.SZ (H1万科02): Wind 6.67661, issuer balance 667,661,000 元 = 66,766.1 万元;
      232480007.IB (24建行二级资本债01B): Wind 300.0, issuer issue size 300 亿元
      = 3,000,000 万元.
    Applying the conversion once at the provider boundary keeps the database, workbook,
    template and turnover ratio on the same 万元 unit.
    """
    if raw_balance_yi is None:
        return None
    return raw_balance_yi * BALANCE_YI_TO_WAN


def _positive(value: Any) -> float | None:
    number = parse_wind_cell_value(value)
    return number if number is not None and number > 0 else None


def normalize_ib_day(bond_code: str, row: dict, imported_at: str) -> dict | None:
    """One date's interbank row -> ``wind_interbank_daily`` row (or None if unresolved).

    ``confirmed`` means the driver read a stable, finished calculation for that date.
    Confirmed+all-empty is NO_TRADE with three NULL value columns (the schema CHECK
    requires exactly that); anything unconfirmed is simply not written, so the next run
    still sees it as a gap.
    """
    if not row.get("confirmed"):
        return None
    status = row.get("status")
    if status == "error":
        # A displayed Excel error is not "no trade" — it is an unresolved query.
        return None
    # Raw cells may be None, 0, strings or errors.  A normalized all-empty row is NOT
    # enough to prove no trade: a stable complete *blank* is a no-trade observation, but
    # numeric zeros require explicit source evidence (``no_trade_basis``/status no_trade)
    # before they can become NO_TRADE.
    raw_price, raw_face, raw_amount = (row.get("b_dq_avgprice"), row.get("b_dq_volume"),
                                       row.get("b_dq_amount"))
    price = _positive(raw_price)
    face = _positive(raw_face)
    amount = convert_yuan_to_wan(_positive(raw_amount))
    all_blank = all(
        value is None or (isinstance(value, str) and value.strip() in ("", "__BLANK__"))
        for value in (raw_price, raw_face, raw_amount)
    )
    explicit_no_trade = status == "no_trade" or bool(row.get("no_trade_basis"))
    if (all_blank or explicit_no_trade) and price is None and face is None and amount is None:
        return {
            "bond_code": bond_code,
            "trade_date": row["trade_date"],
            "fetch_status": "NO_TRADE",
            "avg_clean_price": None,
            "face_volume_wan": None,
            "amount_wan": None,
            "source_label": "Wind Excel",
            "imported_at": imported_at,
        }
    # A quote with positive amount/price but a missing/zero face (Wind sometimes returns
    # 0 for an active date — e.g. 232680045.IB 2026-10-30) is anomalous, not a finished
    # answer and not a zero-size trade.  Refuse to write OK: leaving the date unresolved
    # keeps it reviewable instead of permanently skipping it as answered.
    if price is None or face is None or amount is None:
        return None
    # Cross-check price/face/amount coherence before accepting OK.  Amount is turnover in
    # 元; one unit of face is 100 yuan, so amount ~= face_wan * 10000 * price / 100.
    expected_amount_yuan = face * 10000.0 * price / 100.0
    tolerance = max(0.01 * 10000.0, expected_amount_yuan * 0.005)
    if abs(amount * 10000.0 - expected_amount_yuan) > tolerance:
        # A positive price, face and amount that disagree by more than the allowed
        # tolerance is a data contradiction, never a clean OK.
        return None
    return {
        "bond_code": bond_code,
        "trade_date": row["trade_date"],
        "fetch_status": "OK",
        "avg_clean_price": price,
        "face_volume_wan": face,
        "amount_wan": amount,
        "source_label": "Wind Excel",
        "imported_at": imported_at,
    }


def normalize_outstanding(bond_code: str, row: dict, imported_at: str) -> dict | None:
    """Exact balance row in 万元.

    ``b_info_outstandingbalance`` is 亿元; convert once to the schema's 万元 unit.
    The previously committed golden fixture predates this correction and stores the raw
    亿元 magnitude under ``outstanding_wan``; it is protected and is not rewritten here.
    """
    if not row.get("confirmed") or row.get("status") == "error":
        return None
    raw = parse_wind_cell_value(row.get("b_info_outstandingbalance"))
    if raw is None or raw <= 0:
        return None
    return {
        "bond_code": bond_code,
        "trade_date": row["trade_date"],
        "outstanding_wan": convert_yi_to_wan(raw),
        "is_approx": 0,
        "source_label": "Wind Excel",
        "imported_at": imported_at,
    }


class BaseWindDriver(ABC):
    """One platform's Excel automation."""

    name: str
    batch_size: int = 20
    stable_seconds: float = 3.0

    @abstractmethod
    def probe(self) -> ProviderHealth:
        """Detect the driver *and* whether Excel + the Wind add-in can be driven."""

    @abstractmethod
    def fetch_interbank_daily(self, bond_code: str, dates: list[str]) -> list[dict]:
        """Rows for ``wind_interbank_daily`` inputs: trade_date + b_* cells + confirmed."""

    @abstractmethod
    def fetch_historical_outstanding(self, bond_code: str, dates: list[str]) -> list[dict]:
        """Rows carrying ``b_info_outstandingbalance`` and a confirmation flag."""

    def close(self) -> None:
        """Release any process this driver created."""
