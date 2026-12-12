from __future__ import annotations

import hashlib
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


QUOTE_FIELDS = ("clean_price", "ytm_pct", "yte_pct", "volume_wan")
SIX_PLACES = Decimal("0.000001")


def _number(value) -> str:
    if value is None or value == "":
        return ""
    try:
        number = Decimal(str(value)).quantize(SIX_PLACES, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"Invalid numeric quote value: {value!r}") from exc
    if number == 0:
        number = abs(number)
    return format(number, ".6f")


def compute_quote_key(row: dict) -> str:
    return "|".join(_number(row.get(field)) for field in QUOTE_FIELDS)


def assign_dedup_hashes(rows: list[dict]) -> list[dict]:
    buckets: dict[tuple[str, ...], int] = {}
    assigned = []
    for source in rows:
        row = dict(source)
        quote_key = compute_quote_key(row)
        identity = tuple(str(row.get(field, "")) for field in ("bond_code", "trade_date", "trade_time", "channel"))
        bucket = (*identity, quote_key)
        sequence = buckets.get(bucket, 0) + 1
        buckets[bucket] = sequence
        row["seq_in_bucket"] = sequence
        payload = "|".join((*identity, quote_key, str(sequence)))
        row["dedup_hash"] = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        assigned.append(row)
    return assigned
