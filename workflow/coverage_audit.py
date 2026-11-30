
"""Audit requested bond data windows without contacting providers."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, timedelta
import gzip
import hashlib
from itertools import groupby
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from openpyxl import load_workbook

from ._dm_audit import missing_intervals, validate_audit
from .dm_source import CODE
from .export_published_tables import LEGACY, SCHEMAS, DAILY, data_rows, load_manifest
from .import_bond import write
from .store import ROOT, _validate_bundle

TRADE = 'DM逐笔成交'
VALUE = 'DM独立估值'
WIND = 'Wind银行间日量价'
EXCHANGE = 'DM交易所日量价'
BALANCE = 'Wind历史存量'
TABLES = (TRADE, VALUE, WIND, EXCHANGE, BALANCE, LEGACY)
BLOCKING = {'未查', '查询失败', '证据无效', '打包缺失', '导出回执不符', '分包无效', '批次未完成'}
DAY = timedelta(days=1)
MARKET_FIELDS = {'volume_face10000', 'avg_price1'}


def day_ranges(start, end):
    current, last = date.fromisoformat(start), date.fromisoformat(end)
    while current <= last:
        yield current
        current += DAY


def classify(applicable, active, is_open, returned, evidence):
    if not applicable:
        return '市场不适用'
    if evidence in ('failed', 'invalid', 'unreconciled'):
        return {'failed': '查询失败', 'invalid': '证据无效', 'unreconciled': '源间未能对账'}[evidence]
    if returned:
        return '已返回'
    if not active:
        return '已核期外'
    if is_open is False:
        return '休市'
    if evidence == 'zero':
        return '零待核'
    if is_open is None:
        return '日历待核'
    return '已查无返回' if evidence else '未查'


def reconcile_rows(expected, actual):
    missing = Counter()
    for (table, day, _), count in (expected - actual).items():
        missing[table, day] += count
    for (table, day), count in sorted(missing.items()):
        yield table, day, count


def receipt_bundles(code, start, end, imports, pending):
    folders = {p.parent.name: p.parent for p in (imports/code).glob('*/receipt.json')}
    for interval in sorted(folders.keys() | pending.keys()):
        lo, hi = interval.split('--')
        if hi < start or lo > end:
            continue
        try:
            files = pending.get(interval)
            if files is None:
                folder = folders[interval]
                files = {f.relative_to(folder).as_posix(): f.read_bytes()
                         for f in folder.rglob('*') if f.is_file()}
            bundle = _validate_bundle(files, code, interval)
        except (OSError, ValueError, KeyError) as exc:
            yield lo, hi, None, str(exc)
        else:
            yield lo, hi, (bundle, files), None


def read_evidence(code, bundle, files, spans, cells, market_days):
    start, end = bundle['start'], bundle['end']
    market = code.split('.')[-1]

    def span(table, lo, hi):
        if not start <= date.fromisoformat(lo).isoformat() <= date.fromisoformat(hi).isoformat() <= end:
            raise ValueError(f'源查询日期越界：{table}')
        spans[table].append((lo, hi))

    # Only the merged Wind market calendar represents explicit open and closed
    # days. A DM-only calendar can merely contain days with observed quotes.
    if 'evidence/wind/quantities.json' in files:
        for field, state in (('calendar', True), ('closedCalendar', False)):
            for day in bundle[field].get(market, []):
                if market_days.setdefault(day, state) != state:
                    raise ValueError(f'交易日历冲突：{market} {day}')

    source_trades = []
    for path, raw in files.items():
        if path.startswith('evidence/dm/') and path.endswith('.json'):
            payload = json.loads(raw)
            target = payload['target']
            if target['bondCode'] != code:
                raise ValueError('DM 逐笔主体或代码不符')
            info = validate_audit(payload, target)
            span(TRADE, info['start'], info['end'])
            if market != 'IB':
                source_trades.extend(payload['records'])

    valuation = files.get('evidence/valuation/dm_cnbd.json')
    if valuation is not None:
        payload = json.loads(valuation)
        if (payload['code'], payload['start'], payload['end'], payload['source']) != (code, start, end, '中债'):
            raise ValueError('DM 估值证据身份不符')
        if not isinstance(payload['rows'], list):
            raise ValueError('DM 估值回包格式无效')
        lo = payload.get('queryStart', start)
        if lo <= end:
            span(VALUE, lo, end)
        elif payload['rows']:
            raise ValueError('DM 估值记录日期越界')
        if any(not lo <= row['valuationDate'] <= end for row in payload['rows']):
            raise ValueError('DM 估值记录日期越界')

    wind = files.get('evidence/wind/quantities.json')
    if wind is not None:
        payload = json.loads(wind)
        if (payload['code'], payload['start'], payload['end']) != (code, start, end):
            raise ValueError('Wind 取数证据身份不符')
        for row in payload['rows']:
            day, metric, status = row['date'], row['metric'], row['status']
            if row['code'] != code or not start <= day <= end:
                raise ValueError('Wind 记录身份或日期越界')
            cells[day, metric] = {'valid_positive': 'valid', 'zero_unconfirmed': 'zero',
                                  'empty': 'none'}.get(status, 'failed')

    if market != 'IB':
        from .workbook_output import exchange_rollups
        from .normalize import normalize
        indexed = [(row, {'row': i}) for i, row in enumerate(source_trades, 1)]
        normalized, _ = normalize(code, bundle['catalog'], indexed, [])
        normalized_raw = [source_trades[row['source']['row']-1] for row in normalized]
        daily, rejected, _, _ = exchange_rollups(code, normalized_raw, normalized, f'{start}--{end}')
        # A source row excluded during normalization can also prevent reconciliation.
        accepted = {(row['date'], row['source'].split(' · ', 1)[-1]) for row in daily}
        channels = {'SH': {'上交所', '上固收'}, 'SZ': {'深交所'}}[market]
        rejected.extend((row['issueTimeDisplay'][:10], row['priceSourceDisplay'])
                        for row in source_trades if row.get('priceSourceDisplay') in channels
                        and (row['issueTimeDisplay'][:10], row['priceSourceDisplay']) not in accepted)
        for day, channel in rejected:
            cells.setdefault((day, EXCHANGE), set()).add(channel)


def combine_fields(states):
    if 'failed' in states:
        return 'failed'
    if None in states:
        return None
    return 'zero' if 'zero' in states else 'none'


def source_state(table, day, covered, cells):
    if table == WIND:
        return combine_fields([cells.get((day, field)) for field in MARKET_FIELDS])
    if table == BALANCE:
        return combine_fields([cells.get((day, 'historical_outstanding'))])
    if table == EXCHANGE and (day, EXCHANGE) in cells:
        return 'unreconciled'
    if table in (TRADE, VALUE, EXCHANGE) and any(a <= day <= b for a, b in covered):
        return 'none'
    return None


def row_counter(shards, start, end):
    keys = {**SCHEMAS, LEGACY: DAILY}
    result = Counter()
    for shard in shards:
        for table, row in data_rows(shard):
            if start <= row['date'] <= end:
                signature = tuple(row.get(key) for key, _ in keys[table])
                result[table, row['date'], signature] += 1
    return result


def wind_valuation_fields(shards, start, end):
    counts = Counter()
    for shard in shards:
        for row in shard.get('observations', []):
            if row['kind'] != 'valuation' or not start <= row['date'] <= end:
                continue
            providers = row.get('valuationSources') or {}
            fallback = 'Wind' if str(row.get('basis')).startswith('Wind') else None
            fields = {'price': row.get('price')}
            fields.update({item['yieldBasis']: item.get('yieldPct')
                           for item in row.get('yields') or [row] if item.get('yieldBasis')})
            for field, value in fields.items():
                source = providers.get(field) or {}
                if value is not None and source.get('provider', fallback) == 'Wind':
                    method = {'reuse': 'Wind旧值补位', 'new': 'Wind新查补位'}.get(source.get('method'), 'Wind原值或方式未注明')
                    counts[method, field] += 1
    return counts


def snapshot_shards(manifest):
    indexed = defaultdict(list)
    shared = []
    for entry in manifest['shards']:
        if entry.get('bond'):
            indexed[entry['bond']].append(entry)
        else:
            shared.append(entry)
    return indexed, shared


def read_shard(pages, entry, version):
    name = entry['path']
    if not re.fullmatch(r'data/[A-Za-z0-9_-]+\.json', name):
        raise ValueError(f'非法分包路径：{name}')
    raw = gzip.decompress((pages/(name+'.gz')).read_bytes())
    if hashlib.sha256(raw).hexdigest() != entry['sha256']:
        raise ValueError(f'分包哈希不符：{name}')
    shard = json.loads(raw)
    if shard.get('version') != version:
        raise ValueError(f'分包版本不符：{name}')
    return shard


def observation_windows(workbook, manifest):
    codes = {row['id'] for row in manifest['catalog'] if row.get('kind') != 'curve'}
    book = load_workbook(workbook, read_only=True, data_only=True)
    requests, missing = [], []
    try:
        rows = book['债券目录'].values
        labels, fields = next(rows), next(rows)
        has_windows = ((labels[11:13] == ('开始日期', '结束日期'))
                       or (fields[11:13] == ('observation_start', 'observation_end')))
        seen = set()
        for row in rows:
            code = row[0]
            if code not in codes or code in seen:
                raise ValueError(f'债券目录与快照代码不符：{code}')
            seen.add(code)
            try:
                if not has_windows:
                    raise ValueError
                start, end = (v.date().isoformat() if isinstance(v, datetime)
                              else date.fromisoformat(v).isoformat() for v in row[11:13])
                if start > end:
                    raise ValueError
            except (TypeError, ValueError):
                missing.append(code)
            else:
                requests.append((code, start, end))
        missing.extend(sorted(codes-seen))
    finally:
        book.close()
    return requests, missing


def audit(requests, imports, *, prepared=(), pages=None, manifest=None, errors=None,
          problems=None, missing=(), export_receipt=None, scope='batch'):
    errors = errors or {}
    problems = problems or {}
    counts, query_gaps, issues, results, curves = Counter(), [], [], [], {}
    per_bond = []
    staged = defaultdict(dict)
    for code, interval, files in prepared:
        staged[code][interval] = files
    catalogs = {c['id']: c for c in (manifest or {}).get('catalog', [])}
    market_calendar = defaultdict(dict)
    indexed, shared = snapshot_shards(manifest) if pages else ({}, [])
    published_counts = Counter()
    wind_values = Counter()
    wind_status = Counter()
    invalid_shards = False
    requested_codes = {code for code, _, _ in requests}
    for e in shared:
        try:
            shard = read_shard(pages, e, manifest['version'])
        except (OSError, ValueError, EOFError, KeyError) as exc:
            issues.append(dict(status='分包无效', path=e['path'], reason=str(exc)))
            invalid_shards = True
            continue
        for name, state in (('calendar', True), ('closedCalendar', False)):
            for market, days in shard.get(name, {}).items():
                market_calendar[market].update(dict.fromkeys(days, state))
        published_counts['市场交易日历'] += sum(len(days) for name in ('calendar', 'closedCalendar')
                                                 for days in shard.get(name, {}).values())
        nodes = shard.get('curveNodes', [])
        published_counts['基准曲线'] += len(nodes)
        if e.get('family'):
            last = max((r['date'] for r in nodes if r['value'] is not None), default=None)
            curves[e['family']] = last
    if export_receipt is not None:
        for code in indexed.keys() - requested_codes:
            for e in indexed[code]:
                try:
                    shard = read_shard(pages, e, manifest['version'])
                    published_counts.update(table for table, _ in data_rows(shard))
                except (OSError, ValueError, EOFError, KeyError) as exc:
                    issues.append(dict(code=code, status='分包无效', path=e['path'], reason=str(exc)))
                    invalid_shards = True
    for code, start, end in requests:
        market = code.split('.')[-1]
        cells, spans, days = {}, defaultdict(list), dict(market_calendar[market])
        bundles, receipt_windows, bad_windows = [], [], []
        terms = catalogs.get(code)
        for lo, hi, pair, error in receipt_bundles(code, start, end, imports, staged[code]):
            if pair is not None:
                bundle, files = pair
                terms = terms or bundle['catalog']
                try:
                    read_evidence(code, bundle, files, spans, cells, days)
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    error = str(exc)
                else:
                    receipt_windows.append((lo, hi))
                    bundles.append(bundle)
            if error is not None:
                bad_windows.append((lo, hi))
                issues.append(dict(code=code, start=lo, end=hi, status='证据无效', reason=error))
        for source, reason in errors.get(code, {}).items():
            issues.append(dict(code=code, start=start, end=end, status='查询失败',
                               table=source, reason=reason))
        if code in problems and not receipt_windows:
            issues.append(dict(code=code, start=start, end=end, status='批次未完成',
                               reason='；'.join(problems[code])))
        for lo, hi in missing_intervals(start, end, receipt_windows):
            query_gaps.append(dict(code=code, start=lo, end=hi))
        shards = []
        for e in indexed.get(code, []):
            try:
                shard = read_shard(pages, e, manifest['version'])
                shards.append(shard)
                published_counts.update(t for t, _ in data_rows(shard))
            except (OSError, ValueError, EOFError, KeyError) as exc:
                invalid_shards = True
                issues.append(dict(code=code, status='分包无效', path=e['path'], reason=str(exc)))
        expected = row_counter(bundles, start, end)
        output = row_counter(shards, start, end) if pages else expected
        wind_values.update(wind_valuation_fields(shards if pages else bundles, start, end))
        wind_status.update((field, state) for (day, field), state in cells.items()
                           if start <= day <= end and field != EXCHANGE)
        if pages and scope == 'batch':
            if code not in catalogs:
                issues.append(dict(code=code, start=start, end=end, status='打包缺失',
                                   reason='发布债券目录缺该代码'))
            for table, day, count in reconcile_rows(expected, output):
                issues.append(dict(code=code, table=table, start=day, end=day,
                                   status='打包缺失', records=count))
        available = {(t, d) for t, d, _ in output}
        table_days = defaultdict(list)
        table_rows = Counter()
        for (table, day, _), n in output.items():
            table_days[table].append(day)
            table_rows[table] += n
        bond = dict(code=code, start=start, end=end, tables={})
        per_bond.append(bond)
        terms = terms or {}
        active_from = terms.get('interestStart') or (terms.get('activeFrom') if terms.get('activeFromGrade') else None)
        exit_date = terms.get('exitDate') if terms.get('exitGrade') else None
        for table in TABLES:
            returned_days = table_days[table]
            stats = Counter()
            applicable = table not in (WIND, EXCHANGE, LEGACY) or (table == WIND) == (market == 'IB')
            covered = spans[TRADE if table == EXCHANGE else table]
            def states():
                for date_value in day_ranges(start, end):
                    day = date_value.isoformat()
                    active = (not active_from or day >= active_from) and (not exit_date or day <= exit_date)
                    evidence = source_state(table, day, covered, cells)
                    if any(lo <= day <= hi for lo, hi in bad_windows):
                        evidence = 'invalid'
                    elif not evidence and ('Wind' if table in (WIND, BALANCE) else 'DM') in errors.get(code, {}):
                        evidence = 'failed'
                    returned = (table, day) in available
                    is_open = days.get(day)
                    status = classify(applicable, active, is_open, returned, evidence)
                    if table == LEGACY and status == '未查':
                        status = '历史来源无记录'
                    needs_query = (table != LEGACY and applicable and (active or returned)
                                   and (is_open is not False or returned)
                                   and not evidence)
                    # Unknown calendar days never become confirmed no-trade days.
                    required = (needs_query and (table not in (WIND, BALANCE)
                                                 or is_open is True or returned))
                    yield (status, required, returned), day
            for (status, unqueried, returned), grouped in groupby(states(), key=lambda item: item[0]):
                first = last = next(grouped)[1]
                total = 1
                for _, last in grouped:
                    total += 1
                counts[table, status] += total
                stats[status] += total
                if unqueried:
                    counts[table, '缺查询证据'] += total
                    stats['缺查询证据'] += total
                if (status not in ('已返回', '已核期外', '市场不适用', '休市') or unqueried):
                    results.append(dict(code=code, table=table, start=first, end=last,
                                        status=status, days=total, returned=returned,
                                        query_missing=unqueried))
            bond['tables'][table] = dict(rows=table_rows[table],
                                         actual_start=min(returned_days, default=None),
                                         actual_end=max(returned_days, default=None), days=dict(stats))
    for code in missing:
        results.append(dict(code=code, status='观察范围缺失'))

    snapshot = next(pages.glob('snapshot.*.json')).name.split('.')[1] if pages else None
    if export_receipt is not None:
        expected_counts = export_receipt.get('rows', {})
        expected_counts = {table: expected_counts.get(table, -1) for table in TABLES}
        if (export_receipt.get('snapshot') != snapshot or invalid_shards
                or expected_counts != {table: published_counts[table] for table in TABLES}):
            issues.append(dict(status='导出回执不符', receipt_counts=expected_counts,
                               published_counts={table: published_counts[table] for table in TABLES}))
    blocked = any(x['status'] in BLOCKING for x in issues)
    blocked |= bool(missing) or any(
        x['table'] != LEGACY and (x['query_missing'] or x['status'] in BLOCKING)
        for x in results if 'table' in x)
    return dict(scope=scope, snapshot=snapshot, status='待处理' if blocked else '通过',
                bonds=len(requests)+len(missing),
                windows=[dict(start=start, end=end, bonds=n)
                         for (start, end), n in sorted(Counter((a, b) for _, a, b in requests).items())],
                by_bond=per_bond,
                summary={tab: {state: n for (t, state), n in counts.items() if t == tab} for tab in TABLES},
                wind_field_status=[dict(field=field, status=state, count=n)
                                   for (field, state), n in sorted(wind_status.items())],
                wind_valuation_fields=[dict(method=method, field=field, count=n)
                                       for (method, field), n in sorted(wind_values.items())],
                curve_actual_end=curves, receipt_window_gaps=query_gaps,
                observation_scope_missing=list(missing), issues=issues), results


def write_report(output, report, gaps):
    output.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=output, mode='w', encoding='utf-8-sig', newline='', delete=False) as handle:
        path = Path(handle.name)
        try:
            keys = ['code','table','start','end','status','days','returned','query_missing','reason','records']
            writer = csv.DictWriter(handle, fieldnames=keys, extrasaction='ignore')
            writer.writeheader()
            writer.writerows(gaps)
            writer.writerows(report['issues'])
            handle.close()
            os.replace(path, output/'覆盖缺口.csv')
        finally:
            handle.close()
            path.unlink(missing_ok=True)
    write(output/'覆盖验收.json', report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', required=True, type=Path)
    parser.add_argument('--pages', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    protected = (args.pages.resolve(), (ROOT/'data').resolve(), (ROOT/'清单').resolve())
    if any(output.is_relative_to(path) for path in protected):
        parser.error('覆盖报告须写入独立结果目录')
    manifest = load_manifest(args.pages)
    if manifest.get('layout') != 'bond-history-v1':
        parser.error('覆盖审计需要单券分包版发布目录')
    snapshot = next(args.pages.glob('snapshot.*.json')).name.split('.')[1]
    receipt = json.loads(args.catalog.with_suffix('.xlsx.receipt.json').read_bytes())
    with args.catalog.open('rb') as handle:
        workbook_sha = hashlib.file_digest(handle, 'sha256').hexdigest()
    if receipt.get('snapshot') != snapshot or receipt.get('sha256') != workbook_sha:
        parser.error('目录工作簿与发布快照或导出哈希不匹配')
    requests, missing = observation_windows(args.catalog, manifest)
    report, gaps = audit(requests, ROOT/'data/imports', pages=args.pages, manifest=manifest,
                         missing=missing, export_receipt=receipt, scope='catalog')
    write_report(args.output, report, gaps)
    print(f"{report['bonds']} 只券，覆盖审计{report['status']}：{args.output}")


if __name__ == '__main__':
    main()

