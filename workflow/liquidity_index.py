"""Compact same-snapshot liquidity facts for candidate sorting."""
from collections import defaultdict
import json
from .bond_packages import finite
from .coverage_audit import receipt_bundles, read_evidence, TRADE


def collect_liquidity(code, quantities, trades):
    days = {}
    for q in quantities:
        row = days.setdefault(q['date'], {'id': code, 'date': q['date'], 'face': None, 'balance': None, 'hasTrade': False, 'faceStatus': 'unknown'})
        face = q.get('face')
        if finite(face) and face > 0:
            row.update(face=face, faceStatus='valid', hasTrade=True)
        elif face == 0:
            row['faceStatus'] = 'zero_unconfirmed'
        refs = q.get('sourceRefs') or []
        if finite(q.get('balance')) and q['balance'] > 0 and any(r.get('字段') == 'historical_outstanding' for r in refs):
            row['balance'] = q['balance']
    for trade in trades:
        row = days.setdefault(trade['date'], {'id': code, 'date': trade['date'], 'face': None, 'balance': None, 'hasTrade': False, 'faceStatus': 'unknown'})
        row['hasTrade'] = True
    return list(days.values())


def apply_evidence(code, rows, imports, calendar, start, end):
    """Add only evidence-backed empty/zero states; invalid evidence stays unknown."""
    indexed = {row['date']: row for row in rows}
    spans, cells, days = defaultdict(list), {}, dict.fromkeys(calendar, True)
    for _, _, pair, error in receipt_bundles(code, start, end, imports, {}):
        if error or pair is None:
            continue
        bundle, files = pair
        local_spans, local_cells, local_days = defaultdict(list), {}, dict(days)
        try:
            read_evidence(code, bundle, files, local_spans, local_cells, local_days)
        except (OSError, ValueError, KeyError, TypeError):
            continue
        for path, raw in files.items():
            if path.startswith('evidence/dm/') and path.endswith('.json'):
                for trade in json.loads(raw)['records']:
                    day = trade['issueTimeDisplay'][:10]
                    row = indexed.setdefault(day, {'id':code, 'date':day, 'face':None, 'balance':None, 'hasTrade':False, 'faceStatus':'unknown'})
                    row['hasTrade'] = True
        for key, value in local_spans.items(): spans[key].extend(value)
        cells.update(local_cells)
        days.update(local_days)
    relevant = set(days) | {day for day, metric in cells if metric == 'volume_face10000'}
    for day in sorted(relevant):
        if not start <= day <= end: continue
        row = indexed.get(day)
        if row and row['faceStatus'] == 'valid': continue
        wind = cells.get((day, 'volume_face10000'))
        status = 'zero_unconfirmed' if wind == 'zero' else (
            'confirmed_empty' if wind != 'valid' and days.get(day) is True and any(a <= day <= b for a,b in spans[TRADE])
            and not (row and row['hasTrade']) else 'unknown')
        if status == 'unknown': continue
        if row is None:
            row = indexed[day] = {'id':code, 'date':day, 'face':None, 'balance':None, 'hasTrade':False, 'faceStatus':'unknown'}
        row['faceStatus'] = status
    return list(indexed.values())
