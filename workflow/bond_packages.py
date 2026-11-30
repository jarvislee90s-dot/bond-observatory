"""Repackage verified site shards into full-history daily and detail files per bond."""

from collections import defaultdict
import gzip
import hashlib
import json
from math import isfinite


def finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def median(values):
    values = sorted(value for value in values if finite(value))
    if not values:
        return None
    center = (len(values) - 1) / 2
    low = int(center)
    return values[low] + (values[-low-1] - values[low]) * (center - low)


def trade_days(rows):
    groups = defaultdict(list)
    for row in rows:
        for metric, key in (('price', 'price'), ('yield', 'yieldPct')):
            if finite(row.get(key)):
                group = row.get('yieldBasis') or row.get('basis') if metric == 'yield' else row.get('basis')
                groups[metric, row['date'], group].append(row)
    result = []
    for (metric, date, _), day in groups.items():
        first = day[0]
        point = {k: first[k] for k in ('id', 'kind', 'basis', 'yieldBasis', 'tenor', 'tenorSource',
                                      'termRegimeId', 'status', 'source') if k in first}
        if first.get('termPortion') and all(r.get('termPortion') == first['termPortion'] for r in day):
            point['termPortion'] = first['termPortion']
        point.update(date=date, summaryMetric=metric,
                     summaryBases=list(dict.fromkeys(r.get('yieldBasis') or '待核' for r in day)),
                     yieldPct=median(r.get('yieldPct') for r in day), tradeCount=len(day))
        if metric == 'price':
            point['price'] = median(r.get('price') for r in day)
        if any(r.get('termRegimeId') != first.get('termRegimeId') for r in day):
            point['termRegimeId'] = 'mixed:' + date
        for row in day:
            flag = (row.get('source') or {}).get('收益率标记') or {}
            value = flag.get((row.get('yieldBasis') or '').lower())
            if value:
                point['summaryYieldFlag'] = value
                break
        result.append(point)
    return result


def repackage(stage, manifest, *, valuation_overrides=None, curve_nodes=(), imports=None):
    groups = defaultdict(list)
    shared = defaultdict(list)
    for entry in manifest['shards']:
        if entry.get('group'):
            groups[entry['group']].append(entry)
        else:
            shared[entry.get('family') or entry['kind']].append(entry)
    entries = []
    liquidity = defaultdict(list)
    allowed_ids = {r['id'] for r in manifest['catalog'] if r.get('kind') != 'curve'}
    catalog = {r['id']:r for r in manifest['catalog'] if r.get('kind') != 'curve'}
    curve_registry={row['family']:row for row in manifest.get('curveRegistry',[])}
    if valuation_overrides:
        from .candidate_valuations import apply_valuations, validate_overrides
        validate_overrides(valuation_overrides, allowed_ids)

    def read(entry):
        path = stage / (entry['path'] + '.gz')
        data = gzip.decompress(path.read_bytes())
        if hashlib.sha256(data).hexdigest() != entry['sha256']:
            raise ValueError('shard hash mismatch: ' + entry['path'])
        path.unlink()
        return json.loads(data)

    def emit(name, payload, **info):
        raw = json.dumps({'version': manifest['version'], **payload}, ensure_ascii=False,
                         separators=(',', ':')).encode()
        sha = hashlib.sha256(raw).hexdigest()
        path = f'data/{name}-{sha[:16]}.json'
        (stage / (path + '.gz')).write_bytes(gzip.compress(raw, compresslevel=6, mtime=0))
        entries.append(dict(path=path, sha256=sha, **info))

    from .exercise_balance import attach_exercise_balance
    open_days, closed_days = defaultdict(set), defaultdict(set)
    for entry in shared.get('calendar', []):
        raw = gzip.decompress((stage / (entry['path'] + '.gz')).read_bytes())
        if hashlib.sha256(raw).hexdigest() != entry['sha256']:
            raise ValueError('shard hash mismatch: ' + entry['path'])
        calendar = json.loads(raw)
        for market, dates in calendar.get('calendar', {}).items():
            open_days[market].update(dates)
        for market, dates in calendar.get('closedCalendar', {}).items():
            closed_days[market].update(dates)

    for group in groups.values():
        records = defaultdict(lambda: defaultdict(list))
        for entry in group:
            for field, rows in read(entry).items():
                if field not in ('observations', 'quantities', 'sourceRows'):
                    continue
                for row in rows:
                    code = row.get('id') or row.get('代码')
                    if code not in allowed_ids:
                        raise ValueError('unknown bond in shard')
                    records[code][field].append(row)
        for code, fields in sorted(records.items()):
            name = 'bond-' + code.replace('.', '-')
            trades = [row for row in fields['observations'] if row['kind'] == 'trade']
            daily = [row for row in fields['observations'] if row['kind'] != 'trade']
            if valuation_overrides:
                daily = apply_valuations(daily, code, valuation_overrides)
            from .liquidity_index import collect_liquidity, apply_evidence
            facts = collect_liquidity(code, fields['quantities'], trades)
            if imports is not None:
                bounds = manifest.get('dateRange', {})
                facts = apply_evidence(code, facts, imports, open_days[code.rsplit('.', 1)[-1]],
                                       bounds.get('first', '1900-01-01'), bounds.get('last', '9999-12-31'))
            for row in facts:
                liquidity[code.rsplit('.', 1)[-1], row['date'][:4]].append(row)
            dates = [row['date'] for row in (*trades, *daily, *fields['quantities'])]
            if dates:
                catalog[code]['observedWindow'] = [min(dates),max(dates)]
            market = code.rsplit('.', 1)[-1]
            attach_exercise_balance(catalog[code], fields['quantities'], open_days[market], closed_days[market], imports)
            emit(name+'-daily', {'observations': daily, 'quantities': fields['quantities'],
                                 'tradeDays': trade_days(trades)}, bond=code, kind='bondDaily')
            if trades or fields['sourceRows']:
                emit(name+'-details', {'observations': trades, 'sourceRows': fields['sourceRows']},
                     bond=code, kind='bondDetails')
    for key, chunks in sorted(shared.items()):
        if key == 'calendar':
            payload = {'calendar': defaultdict(set), 'closedCalendar': defaultdict(set)}
            for entry in chunks:
                data = read(entry)
                for field in payload:
                    for market, dates in data.get(field, {}).items():
                        payload[field][market].update(dates)
            emit('shared-calendar', {k: {m: sorted(d) for m, d in v.items()} for k, v in payload.items()},
                 kind='calendar')
        else:
            nodes = [node for entry in chunks for node in read(entry).get('curveNodes', ())]
            registered=curve_registry.get(key)
            if registered:
                for node in nodes:
                    if str(node.get('curveId'))==registered['provider_code'] and not node.get('provider_code'):
                        node['provider_code']=registered['provider_code']
                        node['provider']=registered['source']
            indexes = {(node['date'],node['tenor']):node for node in nodes}
            for node in curve_nodes:
                if node['family'] != key:
                    continue
                old=indexes.get((node['date'],node['tenor']))
                if old is not None and old.get('value') is not None and old['value'] != node['value']:
                    raise ValueError(f"Curve node conflicts with baseline: {key} {node['date']} {node['tenor']}")
                indexes[node['date'],node['tenor']]=node
            nodes=list(indexes.values())
            emit('curve-'+hashlib.sha256(key.encode()).hexdigest()[:12], {'curveNodes': nodes}, family=key)
            manifest.setdefault('curveCoverage', {})[key]=max((node['date'] for node in nodes if finite(node['value'])),default=None)
    for (market, year), rows in sorted(liquidity.items()):
        emit(f'liquidity-{market}-{year}', {'liquidity': rows}, kind='liquidityIndex', market=market, year=int(year))
    manifest['shards'] = entries
    manifest['layout'] = 'bond-history-v1'
