"""Fill the request workbook and build a reviewable release from the same evidence."""

import argparse
from collections import defaultdict
from datetime import datetime
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from .dm_only import valuations
from .coverage_audit import audit, write_report
from .dm_source import normalize_name
from .export_published_tables import export, load_manifest, quotes
from .import_bond import catalog_item, known_catalog, write, writer_lock
from .normalize import normalize, number
from .store import BASE, ROOT, _hash, _validate_bundle, sync
from .workbook_batch import TEMPLATE, collect_dm, collect_wind, load_bundle, request_rows, write_workbook


def exchange_rollups(code, rows, observations, scope):
    """Keep exchange feeds separate and require amount/price/volume reconciliation."""
    channels = {'SH': ('上交所', '上固收'), 'SZ': ('深交所',)}.get(code.rsplit('.', 1)[-1], ())
    groups = defaultdict(list)
    for raw, point in zip(rows, observations, strict=True):
        channel = raw.get('priceSourceDisplay')
        if channel in channels:
            groups[point['date'], channel].append((raw, point))
    daily = []
    rejected = []
    for (day, channel), group in sorted(groups.items()):
        measures = [(number(raw.get('volume')), number(raw.get('amount')), point['price']) for raw, point in group]
        if any(v is None or v <= 0 or a is None or a <= 0 or p is None or p <= 0 or
               abs(v / 10 * p / 100 - a) > max(.01, a * .0001) for v, a, p in measures):
            rejected.append([day, channel])
            continue
        face = sum(v / 10 for v, _, _ in measures)
        amount = sum(a * 10000 for _, a, _ in measures)
        price = sum(v / 10 * p for v, _, p in measures) / face
        for (_, point), (volume, value, _) in zip(group, measures, strict=True):
            point.update(face=volume / 10, amount=value * 10000)
        daily.append(dict(code=code, date=day, source=f'DM · {channel}', price=price, face_10k=face,
                          amount_yuan=amount, refs=[point['source'] for _, point in group]))
    quantities, prices = [], []
    for day in sorted({row['date'] for row in daily}):
        choices = {r['source']:r for r in daily if r['date']==day}
        item = next(choices[f'DM · {channel}'] for channel in channels if f'DM · {channel}' in choices)
        # Published day bars choose one reconciled feed. The workbook retains both Shanghai feeds.
        anchor = {**item['refs'][0], '源':item['source']}
        provenance = {**anchor, '字段':'dm_daily_face', '值':item['face_10k'], 'scope':scope}
        quantities.append(dict(id=code, date=day, market=code.rsplit('.', 1)[-1],
                               face=item['face_10k'], amount=item['amount_yuan'], sourceRefs=[provenance],
                               dailyChannels=[{k:v for k,v in r.items() if k!='refs'} for r in choices.values()]))
        prices.append(dict(id=code, date=day, kind='dailySummary', price=item['price'], basis='DM 日成交均价',
                           source={**anchor, '字段':'dm_daily_avg_price', '值':item['price']}))
    return daily, rejected, prices, quantities


def merge_batches(code, start, end, dm, dm_files, wind, wind_files, wind_item, catalog, *, verified_issuers=()):
    interval = f'{start}--{end}'
    prefix = f'data/imports/{code}/{interval}/evidence/'
    dm_issuer, wind_issuer=dm['catalog']['issuer'],wind_item['issuer']
    if normalize_name(dm_issuer) != normalize_name(wind_issuer) and (
        frozenset(map(normalize_name,(dm_issuer,wind_issuer))) not in verified_issuers
    ):
        raise ValueError(f'{code} Wind 和 DM 的发行人不一致')
    evidence = {k:v for files in (dm_files, wind_files) for k,v in files.items() if k.startswith('evidence/')}
    terms = {key:value for key,value in wind_item.items() if key not in ('name','issuer','code','fields') and value is not None}
    static = 'wind/catalog.json'
    evidence['evidence/'+static] = json.dumps(wind_item, ensure_ascii=False).encode()
    terms['sourceRefs'] = [{'file':prefix+static, 'sha256':_hash(evidence['evidence/'+static]), 'row':1, '源':'Wind Excel'}]
    old=next((row for row in catalog if row['id']==code),None)
    old_issuer=old['issuer'] if old else None
    canonical=old_issuer if old_issuer and (
        normalize_name(old_issuer)==normalize_name(wind_issuer) or
        frozenset(map(normalize_name,(old_issuer,wind_issuer))) in verified_issuers
    ) else wind_issuer
    target = {'bondCode':code, 'name':wind_item['name'], 'issuer':canonical,
              'fullName':dm['catalog'].get('fullName','')}
    item = catalog_item(target, terms, catalog)
    if wind_item.get('issueMethod') in ('公募', '私募'):
        item['issueMethod'] = wind_item['issueMethod']
    if item.get('name') != wind_item['name'] and item.get('issuer') == wind_item['issuer']:
        item['name'] = wind_item['name']
    if not any(c['id']==code for c in catalog):
        for key in ('category','type'):
            if key in dm['catalog']:
                item[key] = dm['catalog'][key]
    dm_rows = []
    for path, raw in sorted(evidence.items()):
        if path.startswith('evidence/dm/'):
            ref = {'file':prefix+path[len('evidence/'):], 'sha256':_hash(raw)}
            dm_rows.extend((row, {**ref, 'row':index}) for index,row in enumerate(json.loads(raw)['records'], 1))
    trade, _ = normalize(code, item, dm_rows, [])
    by_ref = {(ref['file'],ref['row']):row for row,ref in dm_rows}
    kept = [by_ref[(point['source']['file'],point['source']['row'])] for point in trade]
    for row, point in zip(kept, trade, strict=True):
        identifier = row.get('dealId') or row.get('id')
        if identifier:
            point['source']['record_id'] = str(identifier)
    exchange, excluded, daily_price, daily_quantity = exchange_rollups(code, kept, trade, interval)
    val_file = 'valuation/dm_cnbd.json'
    value_raw = evidence['evidence/'+val_file]
    valuation_issues = []
    val = valuations(code, item, json.loads(value_raw)['rows'], prefix+val_file, _hash(value_raw),valuation_issues)
    quantities = {row['date']:dict(row) for row in wind['quantities']}
    for row in daily_quantity:
        old = quantities.get(row['date'], {})
        quantities[row['date']] = {**old, **row, 'sourceRefs':old.get('sourceRefs', [])+row['sourceRefs']}
    result = {'schemaVersion':1, 'catalog':item, 'start':start, 'end':end,
              'observations':trade + val + wind['observations'] + daily_price,
              'quantities':list(quantities.values()), 'sourceRows':[],
              'calendar':wind['calendar'], 'closedCalendar':wind['closedCalendar']}
    raw = json.dumps(result, ensure_ascii=False, separators=(',', ':')).encode()
    receipt = dict(status='complete', code=code, start=start, end=end, bundleSha256=_hash(raw),
                   exchangeUnreconciled=excluded,
                   valuationIssues=valuation_issues,
                   rawEvidence={key[len('evidence/'):]:_hash(data) for key,data in evidence.items()})
    files = {**evidence, 'bundle.json':raw, 'receipt.json':json.dumps(receipt).encode()}
    _validate_bundle(files, code, interval)
    return result, files, exchange, excluded


def catalog_row(item):
    wind = item.get('windRaw') or {}
    return dict(code=item['code'], name=item['name'], issuer=item['issuer'], market=item['market'],
                interest_start=item.get('interestStart'), issue_years=wind.get('issueYears'),
                issue_structure=wind.get('structure'), first_exercise_date=item.get('firstExerciseDate'),
                maturity_date=item.get('maturityDate'), exit_date=item.get('exitDate'),
                source_refs=item.get('sourceRefs'), issue_method=item.get('issueMethod'))


def audit_curve_coverage(receipt, nodes):
    for item in receipt:
        selected = [n for n in nodes if n['family'] == item['family'] and n['date'] <= item['target_date']]
        tenors = {n['tenor'] for n in selected}
        present = {n['tenor'] for n in selected if n['date'] == item['target_date']}
        missing = sorted(tenors - present)
        item.update(actual_end=max((n['date'] for n in selected), default=None),
                    missing_tenors=missing, missing_tenor_count=len(missing) if tenors else None,
                    expected_tenors_basis='候选历史已出现节点' if tenors else '未知')


def prepare(workbook, batch, curve_workbook=None, curve_target=None):
    curve_build_arguments(curve_workbook, curve_target)
    requests = request_rows(workbook)
    if not requests:
        raise ValueError('请求清单没有债券代码')
    from .export_published_tables import SCHEMAS
    rows = {name:[] for name in SCHEMAS}
    rows['请求清单'] = [dict(code=c, start_date=a, end_date=b) for c,a,b in requests]
    path = batch/'wind-catalog.json'
    wind_catalog = json.loads(path.read_bytes()) if path.exists() else {}
    dm_errors, wind_errors = [
        json.loads(file.read_bytes()) if file.is_file() else {}
        for file in (batch/'dm-errors.json', batch/'wind-errors.json')
    ]
    catalog = known_catalog(ROOT/'data')
    committed = ROOT/'data/imports'
    reports = []
    prepared = []
    calendars = {}
    for code,start,end in requests:
        status = dict(code=code, requested=[start,end], dm=True, wind=True, identity=True, problems=[])
        reports.append(status)
        try:
            bundle, files = load_bundle(committed, code, start, end)
        except (OSError, ValueError) as exc:
            status['problems'].append(f'证据无效：{exc}')
            continue
        exchange = []
        excluded = []
        wind_status = {}
        if bundle is not None:
            status['reused_committed_bundle'] = True
            exchange = [channel for row in bundle['quantities'] for channel in row.get('dailyChannels', [])]
        else:
            try:
                dm, dm_files = load_bundle(batch/'dm', code, start, end)
                wind, wind_files = load_bundle(batch/'wind', code, start, end)
            except (OSError, ValueError) as exc:
                status['problems'].append(f'证据无效：{exc}')
                continue
            status.update(dm=bool(dm),wind=bool(wind),identity=code in wind_catalog)
            if not dm or not wind or code not in wind_catalog:
                if not dm:
                    status['problems'].append(dm_errors.get(code, 'DM 尚未完成'))
                if not wind:
                    status['problems'].append(wind_errors.get(code, 'Wind 尚未完成'))
                if code in wind_catalog:
                    rows['债券目录'].append({**catalog_row({**wind_catalog[code], 'market':code.rsplit('.',1)[-1]}), 'observation_start':start, 'observation_end':end})
                if dm:
                    for observation in dm['observations']:
                        name = 'DM逐笔成交' if observation['kind']=='trade' else 'DM独立估值'
                        rows[name].append(quotes(observation))
                continue
            try:
                bundle, files, exchange, excluded = merge_batches(
                    code, start, end, dm, dm_files, wind, wind_files, wind_catalog[code], catalog)
            except ValueError as exc:
                status['problems'].append(str(exc))
                continue
            wind_status = json.loads(wind_files['receipt.json']).get('windFieldStatus',{})
        prepared.append((code, f'{start}--{end}', files))
        rows['债券目录'].append({**catalog_row(bundle['catalog']), 'observation_start':start, 'observation_end':end, 'issue_method':wind_catalog.get(code, {}).get('issueMethod') or bundle['catalog'].get('issueMethod')})
        rows['DM交易所日量价'].extend(exchange)
        status['exchange_unreconciled'] = excluded
        status['valuation_issues'] = json.loads(files['receipt.json']).get('valuationIssues', [])
        status['trades'] = 0
        status['valuations'] = 0
        status['wind_field_status'] = wind_status
        for kind in ('trade','valuation'):
            days = [row['date'] for row in bundle['observations'] if row['kind']==kind]
            status[f'{kind}_date_range'] = [min(days),max(days)] if days else None
        q = {r['date']:r for r in bundle['quantities']}
        avg = {r['date']:r['price'] for r in bundle['observations']
               if r['kind']=='dailySummary' and r.get('basis','').startswith('Wind')}
        for observation in bundle['observations']:
            if observation['kind']=='trade':
                rows['DM逐笔成交'].append(quotes(observation))
                status['trades'] += 1
            elif observation['kind']=='valuation':
                rows['DM独立估值'].append(quotes(observation))
                status['valuations'] += 1
        for day in sorted(set(avg) | {d for d, item in q.items() if code.endswith('.IB') and 'face' in item}):
            rows['Wind银行间日量价'].append(dict(code=code,date=day,source='Wind',
                price=avg.get(day),face_10k=q.get(day,{}).get('face'),amount_yuan=q.get(day,{}).get('amount')))
        for day, item in q.items():
            if 'balance' in item:
                rows['Wind历史存量'].append(dict(code=code,date=day,balance_10k=item['balance'],balance_source='Wind'))
        for field, state in (('calendar',True),('closedCalendar',False)):
            for market, days in bundle[field].items():
                for day in days:
                    key = (market, day)
                    if calendars.setdefault(key, state) != state:
                        raise ValueError(f'市场日历冲突：{market} {day}')
    rows['市场交易日历'] = [dict(market=m,date=d,is_open=o) for (m,d),o in sorted(calendars.items())]
    start = min(r[1] for r in requests)
    end = max(r[2] for r in requests)
    manifest = load_manifest(BASE/'pages')
    for entry in manifest['shards']:
        shard = json.loads(gzip.decompress((BASE/'pages'/(entry['path']+'.gz')).read_bytes()))
        rows['基准曲线'].extend(r for r in shard.get('curveNodes',()) if start<=r['date']<=end)
    curve_receipt = []
    if curve_workbook is not None:
        from .curve_source import read_curve_workbook
        registry, nodes, curve_receipt = read_curve_workbook(curve_workbook, curve_target)
        rows['曲线登记'] = registry
        existing = {(n['family'], n['date'], n['tenor']): n for n in rows['基准曲线']}
        for node in nodes:
            key = (node['family'], node['date'], node['tenor'])
            old = existing.get(key)
            if old is not None and old['value'] != node['value']:
                raise ValueError(f'曲线节点与历史值冲突：{key}')
            existing[key] = node
        rows['基准曲线'] = list(existing.values())
        audit_curve_coverage(curve_receipt, rows['基准曲线'])
    curve_end = max((r['date'] for r in rows['基准曲线']), default=None)
    receipt = dict(ready=len(prepared), requested=len(requests), rows={k:len(v) for k,v in rows.items()},
                   curve_last_date=curve_end, curves=curve_receipt, items=reports)
    return rows, prepared, receipt


def curve_build_arguments(workbook, target):
    if (workbook is None) != (target is None):
        raise ValueError('曲线工作簿和目标日须同时提供')
    return ['--curve-workbook', str(workbook), '--curve-target', target] if workbook is not None else []


def build_candidate(batch, prepared, curve_workbook=None, curve_target=None):
    imports = ROOT/'data/imports'
    db = ROOT/'data/store/observatory.sqlite'
    with writer_lock(ROOT/'data'):
        for code,interval,files in prepared:
            start,end = interval.split('--')
            for old in (imports/code).glob('*/receipt.json'):
                lo,hi = old.parent.name.split('--')
                if start<=hi and lo<=end:
                    _, saved = load_bundle(imports, code, lo, hi)
                    if old.parent.name != interval or saved != files:
                        raise ValueError(f'{code} 有已提交的重叠区间 {old.parent.name}，请将请求改为未覆盖区间')
        for code,interval,files in prepared:
            final = imports/code/interval
            if final.exists():
                continue
            final.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='.commit-', dir=final.parent) as temp:
                stage = Path(temp)/'ready'
                for name, raw in files.items():
                    path = stage/name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(raw)
                stage.rename(final)
        sync(db, imports)
        env = dict(os.environ)
        command = [sys.executable, str(ROOT/'site/build.py'), '--bond-files', '--imports', str(imports), '--output', str(batch/'pages')]
        command.extend(curve_build_arguments(curve_workbook, curve_target))
        subprocess.run(command, cwd=ROOT, check=True, env=env)
    with tempfile.TemporaryDirectory(prefix='.full-',dir=batch) as temporary:
        stage = Path(temporary)/'excel'
        export(batch/'pages', stage)
        result = batch/'全量数据'
        previous = None
        if result.exists():
            if (result/'导出回执.json').read_bytes() == (stage/'导出回执.json').read_bytes():
                return result
            previous = batch/('全量数据_'+datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
            result.rename(previous)
        try:
            stage.rename(result)
        except OSError:
            if previous:
                previous.rename(result)
            raise
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('fetch','fill','build','all'))
    parser.add_argument('--workbook', type=Path, default=TEMPLATE)
    parser.add_argument('--batch', type=Path, required=True)
    parser.add_argument('--curve-workbook', type=Path)
    parser.add_argument('--curve-target')
    parser.add_argument('--curve-collect-start')
    parser.add_argument('--curve-control-day')
    parser.add_argument('--refresh-curves', action='store_true')
    parser.add_argument('--save-candidate', action='store_true')
    args = parser.parse_args()
    try:
        curve_build_arguments(args.curve_workbook, args.curve_target)
    except ValueError as exc:
        parser.error(str(exc))
    batch = args.batch.resolve()
    batch.mkdir(parents=True, exist_ok=True)
    refresh_status = None
    if args.refresh_curves:
        if args.curve_workbook is None or args.curve_collect_start or args.curve_control_day:
            parser.error('--refresh-curves 需要曲线工作簿和目标日，且不能与手动补采日期并用')
        from .curve_chinabond import collect, refresh_plan
        try:
            start, control = refresh_plan(args.curve_workbook, args.curve_target)
            if start <= args.curve_target:
                from uuid import uuid4
                collected = collect(args.curve_workbook, start, args.curve_target, control,
                                    batch/('中债曲线补采_'+uuid4().hex))
                args.curve_workbook = collected/'curves.xlsx'
                refresh_status = json.loads((collected/'receipt.json').read_text(encoding='utf8'))
            else:
                refresh_status = {'status':'已覆盖目标日', 'start':start}
        except Exception as exc:
            refresh_status = {'status':'补采失败，保留原曲线工作簿', 'error':f'{type(exc).__name__}: {exc}'}
    if (args.curve_collect_start is None) != (args.curve_control_day is None):
        parser.error('曲线补采起始日和正控日须同时提供')
    if args.curve_collect_start is not None:
        if args.curve_workbook is None:
            parser.error('曲线补采需要曲线工作簿及目标日')
        from .curve_chinabond import collect
        collected = collect(args.curve_workbook, args.curve_collect_start, args.curve_target,
                            args.curve_control_day, batch/'中债曲线补采')
        args.curve_workbook = collected/'curves.xlsx'
    requests = request_rows(args.workbook)
    if args.stage in ('all','fetch'):
        if not requests:
            parser.error('请求清单没有债券代码')
        pending=[(code,start,end) for code,start,end in requests
                 if not (ROOT/'data/imports'/code/f'{start}--{end}'/'receipt.json').is_file()]
        if pending:
            try:
                collect_wind(pending, batch)
            except Exception as exc:
                write(batch/'wind-errors.json', {code:f'{type(exc).__name__}: {exc}' for code,_,_ in pending})
            collect_dm(pending, batch)
    rows, prepared, receipt = prepare(args.workbook, batch, args.curve_workbook, args.curve_target)
    if refresh_status is not None:
        receipt['curve_refresh'] = refresh_status
    failures = defaultdict(dict)
    pending_codes = {item['code'] for item in receipt['items'] if item['problems']}
    for source, filename in (('DM', 'dm-errors.json'), ('Wind', 'wind-errors.json')):
        path = batch/filename
        if path.is_file():
            for code, error in json.loads(path.read_bytes()).items():
                if code in pending_codes:
                    failures[code][source] = error
    problems = {item['code']: item['problems'] for item in receipt['items'] if item['problems']}
    coverage, gaps = audit(requests, ROOT/'data/imports', prepared=prepared, errors=failures, problems=problems)
    coverage['curves'] = receipt['curves']
    coverage['curve_refresh'] = refresh_status
    write_report(batch, coverage, gaps)
    receipt['coverage'] = coverage['status']
    write(batch/'批次回执.json', receipt)
    if len(prepared)!=receipt['requested'] or coverage['status'] != '通过':
        filled=batch/'取数结果_待补.xlsx'
    else:
        filled=args.workbook if args.curve_workbook is None else batch/'取数结果.xlsx'
    try:
        write_workbook(filled, rows)
    except PermissionError:
        if filled != args.workbook:
            raise
        filled = batch/'取数结果.xlsx'
        write_workbook(filled, rows)
        print('模板正被占用，完整结果已另存。')
    print(f'工作簿：{filled}（{receipt["ready"]}/{receipt["requested"]} 只券两路回执已核对）')
    if len(prepared) != receipt['requested'] or coverage['status'] != '通过':
        return 1
    if args.stage in ('build','all'):
        folder = build_candidate(batch, prepared, args.curve_workbook, args.curve_target)
        pages = batch/'pages'
        export_receipt = json.loads((folder/'导出回执.json').read_bytes())
        coverage, gaps = audit(requests, ROOT/'data/imports', pages=pages, manifest=load_manifest(pages),
                               export_receipt=export_receipt)
        coverage['curves'] = receipt['curves']
        coverage['curve_refresh'] = refresh_status
        write_report(batch, coverage, gaps)
        receipt['coverage'] = coverage['status']
        write(batch/'批次回执.json', receipt)
        if coverage['status'] != '通过':
            print(f'候选未通过覆盖验收：{batch/"覆盖验收.json"}')
            return 1
        if args.save_candidate:
            run = '候选_'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')
            deliveries, evidence = ROOT/'.work'/'候选发布包', ROOT/'evidence'/'批次'
            deliveries.mkdir(parents=True, exist_ok=True)
            evidence.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='.candidate-', dir=deliveries) as temporary:
                stage = Path(temporary)/run
                shutil.copytree(pages, stage/'pages')
                shutil.copytree(folder, stage/'全量数据')
                shutil.copy2(batch/'批次回执.json', stage/'批次回执.json')
                shutil.copy2(batch/'批次回执.json', evidence/(run+'.json'))
                for name in ('覆盖验收.json', '覆盖缺口.csv'):
                    shutil.copy2(batch/name, stage/name)
                    shutil.copy2(batch/name, evidence/(run+'_'+name))
                stage.rename(deliveries/run)
            folder, pages = deliveries/run/'全量数据', deliveries/run/'pages'
        print(f'全量 Excel：{folder}\n本地网页包：{pages}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
