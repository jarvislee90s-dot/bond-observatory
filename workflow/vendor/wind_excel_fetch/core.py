"""Pure functions shared by the Wind Excel workflow."""
from datetime import timedelta
from math import isfinite
import re

METRICS = (
    ('估值', 'b_anal_net_cnbd', '1'),
    ('成交量', 'b_dq_volume', '10000'),
    ('均价', 'b_dq_avgprice', '1'),
    ('最低价', 'b_dq_low', '1'),
    ('最高价', 'b_dq_high', '1'),
    ('最低价（可复权）', 'b_dq_adjlow', '2,1'),
    ('最高价（可复权）', 'b_dq_adjhigh', '2,1'),
)

def formulas(row):
    if row < 2:
        raise ValueError('data rows start at 2')
    return [f'={function}($A$1,$A{row},{tail})' for _, function, tail in METRICS]

def candidates(start, end):
    if start > end:
        raise ValueError('start must not be after end')
    return [start + timedelta(days=i) for i in range((end-start).days+1)
            if (start + timedelta(days=i)).weekday() < 5]

def normalize_codes(codes):
    result, seen = [], {}
    for value in codes:
        code = value.strip()
        if not code:
            continue
        if len(code) > 31 or re.search(r'[\[\]:*?/\\]', code) or code.startswith("'") or code.endswith("'"):
            raise ValueError(f'invalid Excel sheet name: {code!r}')
        key = code.casefold()
        if key in seen and seen[key] != code:
            raise ValueError(f'case-insensitive sheet name collision: {seen[key]!r}, {code!r}')
        if key not in seen:
            result.append(code)
            seen[key] = code
    if not result:
        raise ValueError('no bond codes')
    return result

def classify(value):
    if isinstance(value, bool):
        return 'error'
    if isinstance(value, (int, float)):
        if not isfinite(value) or value < 0:
            return 'error'
        return 'valid' if value > 0 else 'pending'
    return 'pending'
