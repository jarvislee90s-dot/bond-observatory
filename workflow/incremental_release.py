"""Build data updates on top of a verified published per-bond snapshot."""

from collections import defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil

from .bond_packages import finite, trade_days
from .coverage_audit import observation_windows, read_shard
from .dm_source import normalize_name
from .exercise_balance import attach_exercise_balance
from .export_published_tables import current_pages, current_workbook, digest, load_manifest
from .liquidity_index import apply_evidence, collect_liquidity
from .store import _fill, dm_trade_key


def entry_key(entry):
    return tuple(entry.get(key) for key in ('kind', 'bond', 'family', 'market', 'year'))


def trade_identity(row):
    return dm_trade_key(row) or ('raw', json.dumps(row, ensure_ascii=False, sort_keys=True))


def merge_trades(previous, additions):
    # One occurrence can match only one incoming record. Preserve source multiplicity.
    matches = defaultdict(list)
    for row in previous:
        matches[trade_identity(row)].append(row)
    for row in additions:
        entries = matches[trade_identity(row)]
        if entries:
            _fill(entries.pop(), row)
        else:
            previous.append(row)
    return previous


def merge_rows(previous, additions, key):
    indexed = {key(row): row for row in previous}
    for row in additions:
        k = key(row)
        if k in indexed:
            _fill(indexed[k], row)
        else:
            indexed[k] = row
            previous.append(row)
    return previous


def bind_snapshot(pages, manifest):
    """Retain the tested frontend and replace only its two declared data references."""
    old, = pages.glob('snapshot.*.json')
    snapshot = json.loads(old.read_bytes())
    snapshot['observatoryManifest'] = manifest
    snapshot.setdefault('meta', {})['releaseIdentity'] = digest(encode(manifest))
    raw = encode(snapshot)
    sha = digest(raw)
    target = pages/f'snapshot.{sha}.json'
    index = pages/'index.html'
    html = index.read_bytes()
    old_sha = old.name.split('.')[1]
    if html.count(old_sha.encode()) != 2:
        raise ValueError('正式首页的快照引用形式不受此数据更新入口支持')
    for name, before, after in (
        ('data-app-snapshot-sha256', old_sha, sha),
        ('bond-observatory-snapshot', old.name, target.name),
    ):
        tag = f'<meta name="{name}" content="{before}">'.encode()
        if html.count(tag) != 1:
            raise ValueError(f'正式首页缺少可核对的快照声明：{name}')
        html = html.replace(tag, f'<meta name="{name}" content="{after}">'.encode(), 1)
    target.write_bytes(raw)
    index.write_bytes(html)
    if target != old:
        old.unlink()
    return sha


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def build_incremental(pages, bundles, imports, *, base=None, workbook=None, curve_registry=(), curve_nodes=()):
    base = base or current_pages()
    workbook = workbook or current_workbook(base)
    manifest = load_manifest(base)
    if manifest.get('layout') != 'bond-history-v1':
        raise ValueError('当前正式包须使用单券历史分包布局')
    windows, missing = observation_windows(workbook, manifest)
    if missing:
        raise ValueError(f'正式 Excel 债券目录缺观察窗口：{len(missing)} 只')
    catalog = {item['id']: item for item in manifest['catalog']}
    for code, start, end in windows:
        declared = catalog[code].get('observationWindow')
        if declared and declared != [start, end]:
            raise ValueError(f'{code} 正式 Excel 与网页的观察窗口不一致')
        catalog[code]['observationWindow'] = [start, end]
    entries = {entry_key(entry): entry for entry in manifest['shards']}
    if len(entries) != len(manifest['shards']):
        raise ValueError('正式包包含重复分包身份')
    for entry in entries.values():
        if not re.fullmatch(r'data/[A-Za-z0-9_-]+\.json', entry['path']):
            raise ValueError('正式包分包路径无效')
    shutil.copytree(base, pages)

    def existing(**info):
        entry = entries.get(entry_key(info))
        return read_shard(pages, entry, manifest['version']) if entry else {}

    def emit(name, **info):
        payload = info.pop('payload')
        raw = encode({'version':manifest['version'], **payload})
        sha = digest(raw)
        path = f'data/{name}-{sha[:16]}.json'
        key = entry_key(info)
        previous = entries.get(key)
        if previous and previous['sha256'] == sha:
            return
        (pages/(path+'.gz')).write_bytes(gzip.compress(raw, compresslevel=6, mtime=0))
        if previous:
            (pages/(previous['path']+'.gz')).unlink()
        entries[key] = {'path':path, 'sha256':sha, **info}

    calendar = existing(kind='calendar')
    market_days = {field:defaultdict(set, {m:set(days) for m,days in calendar.get(field, {}).items()})
                   for field in ('calendar','closedCalendar')}
    for bundle in bundles:
        for field, markets in market_days.items():
            for market, dates in bundle[field].items():
                markets[market].update(dates)
    for market, open_days in market_days['calendar'].items():
        if open_days & market_days['closedCalendar'][market]:
            raise ValueError(f'{market} 正式包和本批交易日历冲突')
    updated_calendar = {field:{market:sorted(days) for market,days in markets.items() if days}
                        for field,markets in market_days.items()}
    if any(updated_calendar[field] != calendar.get(field,{}) for field in updated_calendar):
        emit('shared-calendar',kind='calendar',payload=updated_calendar)

    if curve_registry:
        registry = {r['family']:r for r in manifest.get('curveRegistry',[])}
        for row in curve_registry:
            old = registry.setdefault(row['family'],row)
            if (old['source'],old['provider_code']) != (row['source'],row['provider_code']):
                raise ValueError(f"{row['family']} 共同基准曲线来源冲突")
        manifest['curveRegistry'] = list(registry.values())
    by_family = defaultdict(list)
    for node in curve_nodes:
        by_family[node['family']].append(node)
    for family, additions in by_family.items():
        old = existing(family=family).get('curveNodes',[])
        if family not in manifest['families']:
            raise ValueError(f'正式包没有该曲线家族：{family}')
        nodes = {(n['date'],n['tenor']):n for n in old}
        for row in additions:
            key = (row['date'],row['tenor'])
            previous = nodes.get(key)
            if previous and finite(previous['value']) and previous['value'] != row['value']:
                raise ValueError(f'{family} {key} 曲线值与正式包冲突')
            if not previous or not finite(previous['value']):
                nodes[key] = row
        emit('curve-'+hashlib.sha256(family.encode()).hexdigest()[:12],family=family,payload={'curveNodes':list(nodes.values())})
        manifest.setdefault('curveCoverage',{})[family] = max(n['date'] for n in nodes.values() if finite(n['value']))

    liquidity = defaultdict(list)
    for bundle in bundles:
        item = bundle['catalog']
        code,start,end = item['id'],bundle['start'],bundle['end']
        cat = catalog.get(code)
        if cat is None:
            cat = catalog[code] = dict(item, observationWindow=[start,end])
            manifest['catalog'].append(cat)
        else:
            if normalize_name(cat['issuer']) != normalize_name(item['issuer']):
                raise ValueError(f'{code} 本批发行人与正式目录不一致')
            _fill(cat,item)
            a,b = cat['observationWindow']
            cat['observationWindow'] = [min(a,start),max(b,end)]
        cat['collectionWindows'] = sorted({tuple(w) for w in cat.get('collectionWindows',[])}|{(start,end)})
        name = 'bond-'+code.replace('.','-')
        daily = existing(kind='bondDaily',bond=code)
        detail = existing(kind='bondDetails',bond=code)
        incoming = bundle['observations']
        trades = merge_trades(detail.get('observations',[]),[r for r in incoming if r['kind']=='trade'])
        observations = merge_rows(daily.get('observations',[]),[r for r in incoming if r['kind']!='trade'],
                                  lambda r:(r['date'],r['kind'],r.get('basis') if r['kind']=='dailySummary' else None))
        quantities = merge_rows(daily.get('quantities',[]),bundle['quantities'],lambda r:r['date'])
        source_rows = detail.get('sourceRows',[]) + bundle['sourceRows']
        days = [r['date'] for r in incoming+bundle['quantities']]
        if days:
            observed = days + cat.get('observedWindow',[])
            cat['observedWindow'] = [min(observed),max(observed)]
        if trades or source_rows:
            emit(name+'-details',kind='bondDetails',bond=code,
                 payload={'observations':trades,'sourceRows':source_rows})
        emit(name+'-daily',kind='bondDaily',bond=code,
             payload={'observations':observations,'quantities':quantities,'tradeDays':trade_days(trades)})
        market = code.rsplit('.',1)[-1]
        opens = market_days['calendar'][market]
        attach_exercise_balance(cat,quantities,opens,market_days['closedCalendar'][market],imports)
        facts = collect_liquidity(code,[r for r in quantities if start<=r['date']<=end],
                                  [r for r in trades if start<=r['date']<=end])
        for row in apply_evidence(code,facts,imports,opens,start,end):
            liquidity[market,int(row['date'][:4])].append(row)
    for (market,year), additions in liquidity.items():
        info = dict(kind='liquidityIndex',market=market,year=year)
        old = existing(**info).get('liquidity',[])
        rows = {(row['id'],row['date']):row for row in old}
        rows.update(((row['id'],row['date']),row) for row in additions)
        emit(f'liquidity-{market}-{year}',**info,payload={'liquidity':list(rows.values())})
    manifest['shards'] = list(entries.values())
    if bundles:
        manifest['dateRange']['first'] = min(manifest['dateRange']['first'],*(b['start'] for b in bundles))
        manifest['dateRange']['last'] = max(manifest['dateRange']['last'],*(b['end'] for b in bundles))
    if any(f.stat().st_size > 25*1024*1024 for f in pages.rglob('*') if f.is_file()):
        raise ValueError('候选含超过 25 MiB 的发布文件')
    return bind_snapshot(pages,manifest)
