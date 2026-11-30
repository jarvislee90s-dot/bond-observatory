"""Balance evidence for the five market sessions after the first exercise reference."""
from datetime import date, timedelta
import hashlib
import json
from math import isfinite
from pathlib import Path


TERM_PORTIONS = json.loads(Path(__file__).with_name('term_portions.json').read_text(encoding='utf-8'))


def wind_cells(imports, code, window):
    if imports is None or not window:
        return {}
    wanted = set(window)
    cells = {}
    for receipt_path in sorted((imports / code).glob('*/receipt.json')):
        lo, hi = receipt_path.parent.name.split('--', 1)
        if hi < window[0] or lo > window[-1]:
            continue
        try:
            receipt = json.loads(receipt_path.read_bytes())
            if (receipt.get('status'), receipt.get('code'), receipt.get('start'), receipt.get('end')) != ('complete', code, lo, hi):
                continue
            filename = 'wind/quantities.json'
            expected = receipt.get('rawEvidence', {}).get(filename)
            if not expected:
                continue
            raw = (receipt_path.parent / 'evidence' / filename).read_bytes()
            if hashlib.sha256(raw).hexdigest() != expected:
                continue
            payload = json.loads(raw)
            if (payload.get('code'), payload.get('start'), payload.get('end')) != (code, lo, hi):
                continue
            for row in payload['rows']:
                day = row.get('date')
                if row.get('code') == code and day in wanted and lo <= day <= hi and row.get('metric') == 'historical_outstanding':
                    status = {'empty': 'no_return', 'zero_unconfirmed': 'zero_unconfirmed'}.get(row.get('status'))
                    if status:
                        cells[day] = status
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return cells


def attach_exercise_balance(item, quantities, open_days, closed_days, imports):
    code = item['id']
    if code in TERM_PORTIONS:
        item['termPortions'] = TERM_PORTIONS[code]
    exercise = item.get('firstExerciseDate')
    if not exercise:
        return
    # Stop at the first unknown calendar day: skipping it could change the five-session window.
    window = []
    cursor = date.fromisoformat(exercise)
    while len(window) < 5 and cursor < date.max:
        cursor += timedelta(days=1)
        day = cursor.isoformat()
        if day in open_days and day not in closed_days:
            window.append(day)
        elif day not in closed_days or day in open_days:
            break

    start, end = item.get('observationWindow') or ('0001-01-01', '9999-12-31')
    positive = set()
    for row in quantities:
        value = row.get('balance')
        if (start <= row['date'] <= end and isinstance(value, (int, float)) and not isinstance(value, bool)
                and isfinite(value) and value > 0
                and any(ref.get('字段') == 'historical_outstanding' for ref in row.get('sourceRefs', ()))):
            positive.add(row['date'])

    raw = wind_cells(imports, code, [day for day in window if start <= day <= end])
    zero = set(item.get('confirmedZeroBalanceDates') or [])
    conflicts = positive & (zero | {day for day, status in raw.items() if status == 'zero_unconfirmed'})
    days = [[day, 'out_of_window' if not start <= day <= end else
             'conflict' if day in conflicts else 'positive' if day in positive else
             'zero_confirmed' if day in zero else raw.get(day, 'unknown')] for day in window]
    post = sorted(day for day in positive - conflicts if day > exercise)
    item['postExerciseBalance'] = {
        'exerciseDate': exercise,
        'days': days,
        'firstPositiveDate': post[0] if post else None,
        'lastPositiveDate': post[-1] if post else None,
    }
