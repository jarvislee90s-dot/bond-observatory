"""Verified DM audit helpers, reused from the historical observatory pipeline."""
from datetime import date, timedelta

def missing_intervals(start, end, windows):
    start, end = date.fromisoformat(start), date.fromisoformat(end)
    if start > end:
        raise ValueError('invalid interval')
    spans = []
    for a, b in windows:
        a, b = date.fromisoformat(a), date.fromisoformat(b)
        if a > b:
            raise ValueError('invalid coverage interval')
        if b >= start and a <= end:
            spans.append((max(a, start), min(b, end)))
    result, cursor = [], start
    for a, b in sorted(spans):
        if a > cursor:
            result.append((cursor.isoformat(), (a-timedelta(days=1)).isoformat()))
        cursor = max(cursor, b+timedelta(days=1))
    if cursor <= end:
        result.append((cursor.isoformat(), end.isoformat()))
    return result


def validate_audit(payload, target):
    keys = ('kind', 'bondCode', 'comUniCode', 'bondUniCode')
    if target.get('kind') != 'bond' or any(target.get(k) is None or str(payload.get('target', {}).get(k)) != str(target[k]) for k in keys):
        raise ValueError('target mismatch')
    pages = payload.get('pages')
    if not isinstance(pages, list) or not pages:
        raise ValueError('missing pages')
    rows, seen, previous, window = [], set(), None, None
    for index, page in enumerate(pages):
        req, response = page['request'], page['response']
        for key in ('comUniCode', 'bondUniCode'):
            if str(req.get(key)) != str(target[key]):
                raise ValueError('request identity mismatch')
        interval = (req.get('startDate'), req.get('endDate'))
        try:
            if date.fromisoformat(interval[0]) > date.fromisoformat(interval[1]):
                raise ValueError('invalid window')
        except (TypeError, ValueError):
            raise ValueError('invalid window') from None
        if window is None: window = interval
        if interval != window: raise ValueError('window mismatch')
        if previous is None:
            if req.get('startPageId') is not None or req.get('endPageId') is not None: raise ValueError('initial cursor')
        elif req.get('direction') is not True or (req.get('startPageId'), req.get('endPageId')) != previous:
            raise ValueError('cursor chain mismatch')
        items = response.get('list')
        if not isinstance(items, list): raise ValueError('missing list')
        has_next = response.get('hasNextPage')
        if not isinstance(has_next, bool) or has_next != (index < len(pages)-1): raise ValueError('missing terminal page')
        if not items and (has_next or index > 0): raise ValueError('empty continuation page')
        if response.get('resetPaging'): raise ValueError('reset paging')
        cursors = (response.get('startPageId'), response.get('endPageId'))
        if items:
            if any(not isinstance(c, str) or not c for c in cursors) or cursors in seen: raise ValueError('invalid cursor')
            seen.add(cursors)
        previous = cursors
        for row in items:
            if any(str(row.get(k)) != str(target[k]) for k in ('bondCode','comUniCode','bondUniCode')): raise ValueError('row identity mismatch')
            try: day = date.fromisoformat(row['issueTimeDisplay'][:10])
            except (KeyError, TypeError, ValueError): raise ValueError('invalid row date') from None
            if not date.fromisoformat(window[0]) <= day <= date.fromisoformat(window[1]): raise ValueError('row outside window')
        rows.extend(items)
    if rows != payload.get('records'): raise ValueError('flatten mismatch')
    dates = [r['issueTimeDisplay'][:10] for r in rows]
    return {'start':window[0], 'end':window[1], 'pages':len(pages), 'records':len(rows), 'minDate':min(dates) if dates else None, 'maxDate':max(dates) if dates else None}

# Only source data fields are persisted; session metadata never enters an audit.
_REQUEST = {'startDate','endDate','pageSize','comUniCode','bondUniCode','direction','startPageId','endPageId'}
_RESPONSE = {'hasPreviousPage','hasNextPage','pageSize','startPageId','endPageId','resetPaging'}
_ROW = {'issueTime','issueTimeDisplay','priceSource','priceSourceDisplay','bondUniCode','comUniCode','bondCode','bondShortName','remainingTenor','comShortName','netPrice','yield','volume','amount','cbYtm','cbYte','cbNetPrice','yieldSubCbStr','netPriceSubCbStr','publicOffering','ytm','yte','csYte','csYtm','csNetPrice','yieldSubCs','netPriceSubCs'}


def safe_page(page):
    request, response = page['request'], page['response']
    def scalar(v):
        if v is not None and not isinstance(v, (str, int, float, bool)): raise ValueError('non-scalar audit value')
        return v
    for obj, allowed in [(request, _REQUEST), (response, _RESPONSE), *((row, _ROW) for row in response['list'])]:
        for k, v in obj.items():
            if k in allowed: scalar(v)
    return {'request': {k:v for k,v in request.items() if k in _REQUEST},
            'response': {**{k:v for k,v in response.items() if k in _RESPONSE},
                         'list': [{k:v for k,v in row.items() if k in _ROW} for row in response['list']]}}


def write_audit(path, payload):
    import hashlib
    import json
    from pathlib import Path
    path = Path(path)
    data = (json.dumps(payload, ensure_ascii=False, separators=(',', ':'), allow_nan=False) + '\n').encode('utf8')
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != data: raise ValueError('audit path already exists with different content')
    else:
        import os, tempfile
        fd, temp = tempfile.mkstemp(prefix='.dm-', suffix='.tmp', dir=path.parent)
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(data); f.flush(); os.fsync(f.fileno())
            try: os.link(temp, path)
            except FileExistsError:
                if path.read_bytes() != data: raise ValueError('audit path already exists with different content')
        finally:
            os.unlink(temp)
    return hashlib.sha256(data).hexdigest()


