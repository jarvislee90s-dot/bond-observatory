"""Collect enabled ChinaBond curves into a new auditable workbook directory."""
import argparse
from datetime import date, timedelta
import gzip
import json
from pathlib import Path
import tempfile
import time
import httpx
from openpyxl import Workbook
from .curve_source import REGISTRY, NODES, read_curve_workbook
from .export_published_tables import headers

ROOT = Path(__file__).resolve().parents[1]
TREE = 'https://yield.chinabond.com.cn/cbweb-mn/yc/queryTree?locale=CN'
QUERY = 'https://yield.chinabond.com.cn/cbweb-mn/yc/searchYc'


def refresh_dates(coverage, target):
    if not coverage or any(not value for value in coverage.values()):
        raise ValueError('启用曲线缺少历史覆盖')
    last = min(coverage.values())
    return (date.fromisoformat(last) + timedelta(days=1)).isoformat(), last


def refresh_plan(workbook, target):
    registry, nodes, _ = read_curve_workbook(workbook, target)
    families = {r['family'] for r in registry if r['enabled'] and r['source'] == '中债官网'}
    if not families:
        raise ValueError('没有启用的中债官网曲线登记')
    pages = ROOT/'data/base/pages'
    manifest = json.loads(next(pages.glob('snapshot.*.json')).read_text(encoding='utf8'))['observatoryManifest']
    base = {family: None for family in families}
    for entry in manifest['shards']:
        family = entry.get('family')
        if family not in families:
            continue
        shard = json.loads(gzip.decompress((pages/(entry['path']+'.gz')).read_bytes()))
        days = [n['date'] for n in shard.get('curveNodes', []) if n['date'] <= target]
        if days:
            base[family] = max(filter(None, (base[family], max(days))))
    _, control = refresh_dates(base, target)
    coverage = dict(base)
    grids = manifest['curveTenors']
    by_day = {}
    for node in nodes:
        family = node['family']
        if family in coverage and node['date'] <= target:
            coverage[family] = max(filter(None, (coverage[family], node['date'])))
            by_day.setdefault((family,node['date']),set()).add(node['tenor'])
    start, _ = refresh_dates(coverage, target)
    gaps=[day for (family,day),tenors in by_day.items() if day>control and
          not set(grids[family]).issubset(tenors)]
    if gaps:
        start=min(start,*gaps)
    return start, control


def check_control(old, points):
    values = {round(float(k), 2): float(v) for k,v in points}
    # Official yields publish 4 decimals; the frozen golden fixture stored some nodes with
    # 3-decimal precision (e.g. 1.683 vs live 1.6829).  A half-unit-at-3-decimals tolerance
    # (0.0005) accepts that known rounding while still rejecting real drift (0.0001 is not
    # the only possible change; any 0.001+ difference fails).
    return [r['tenor'] for r in old if round(r['tenor'],2) not in values
            or abs(values[round(r['tenor'],2)]-r['value']) > 0.0005]


def post(url, **kwargs):
    for attempt in range(3):
        try:
            response = httpx.post(url, timeout=30, **kwargs)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError):
            if attempt == 2:
                raise
            time.sleep(attempt + 1)


def collect(workbook, start, end, control_day, output):
    start, end, control_day = (date.fromisoformat(x) for x in (start,end,control_day))
    if end < start or (end-start).days > 30 or control_day >= start:
        raise ValueError('查询范围须不超过31天，正控日须早于起始日')
    output = Path(output).resolve()
    if output.exists():
        raise ValueError('输出目录已存在')
    all_registry, existing_nodes, _ = read_curve_workbook(workbook, end.isoformat())
    registry = [x for x in all_registry if x['enabled'] and x['source'] == '中债官网']
    if not registry:
        raise ValueError('没有启用的中债官网曲线登记')
    tree = post(TREE)
    identities = {(x['name'],x['id']) for x in tree if x['isParent']=='false'}
    if any((r['family'],r['provider_code']) not in identities for r in registry):
        raise ValueError('登记家族或代码与官方曲线树不匹配')
    pages = ROOT/'data/base/pages'
    manifest=json.loads(next(pages.glob('snapshot.*.json')).read_text(encoding='utf8'))['observatoryManifest']
    baseline=[]
    for entry in manifest['shards']:
        if entry.get('family') in {r['family'] for r in registry}:
            shard=json.loads(gzip.decompress((pages/(entry['path']+'.gz')).read_bytes()))
            baseline.extend(n for n in shard.get('curveNodes',[]) if n['date']==control_day.isoformat())
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.curve-',dir=output.parent) as temp:
        stage=Path(temp)/'result';stage.mkdir()
        (stage/'curve-tree.json').write_text(json.dumps(tree,ensure_ascii=False),encoding='utf8')
        book=Workbook();book.remove(book.active)
        headers(book.create_sheet('曲线登记'),REGISTRY);headers(book.create_sheet('基准曲线'),NODES)
        for item in all_registry:
            book['曲线登记'].append([item[k] for k,_ in REGISTRY])
        for item in existing_nodes:
            book['基准曲线'].append([item[k] for k,_ in NODES])
        existing_keys = {(n['source'],n['provider_code'],n['date'],n['tenor']): n['value'] for n in existing_nodes}
        audit=[]
        days=[control_day.isoformat()]+[(start+timedelta(days=i)).isoformat() for i in range((end-start).days+1)]
        for row in registry:
            try:
                family, code=row['family'],row['provider_code']
                old=[n for n in baseline if n['family']==family]
                if not old:
                    raise ValueError(f'{family} 无历史正控节点')
                responses=[]
                for offset in range(0,len(days),6):
                    chunk=days[offset:offset+6]
                    params=dict(xyzSelect='txym',workTimes=','.join(chunk)+','*(6-len(chunk)),dxbj='0',qxll='0,',yqqxN='N',yqqxK='K',ycDefIds=code+',',locale='CN')
                    data=post(QUERY,params=params)
                    (stage/f'{code}-{chunk[0]}.json').write_text(json.dumps(data,ensure_ascii=False),encoding='utf8')
                    responses.extend(data)
                control=next((x for x in responses if x.get('worktime')==control_day.isoformat() and x.get('ycDefId')==code),None)
                if not control or check_control(old,control['seriesData']):
                    raise ValueError(f'{family} 历史正控失败')
                evidence=f'中债官网曲线树及 {control_day} 与冻结历史 {len(old)} 节点对照'
                expected=manifest['curveTenors'][family]; status={}
                pending=[]
                for point in responses:
                    day=point.get('worktime')
                    if not day or not start.isoformat() <= day <= end.isoformat() or point.get('ycDefId')!=code: continue
                    values={round(float(k),2):v for k,v in point['seriesData']}
                    missing=[]
                    for tenor in expected:
                        if round(tenor,2) not in values:missing.append(tenor);continue
                        key=('中债官网',code,day,tenor)
                        value=values[round(tenor,2)]
                        if key in existing_keys and existing_keys[key] != value:
                            raise ValueError(f'{family} {day} {tenor} 与已有节点冲突')
                        if key not in existing_keys:
                            pending.append([family,day,tenor,value,'中债官网',code,f'searchYc 回包 {code} {day}'])
                    status[day]=missing
                for item in pending:
                    book['基准曲线'].append(item)
                audit.append(dict(family=family,code=code,control_count=len(old),missing_tenors_by_date=status,dates_without_response=[d for d in days[1:] if d not in status]))
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                audit.append(dict(family=row['family'], code=row['provider_code'], error=f'{type(exc).__name__}: {exc}', missing_tenors_by_date={}, dates_without_response=days[1:]))
        book.save(stage/'curves.xlsx')
        (stage/'receipt.json').write_text(json.dumps(dict(source=QUERY,control_day=control_day.isoformat(),families=audit),ensure_ascii=False,indent=2),encoding='utf8')
        stage.rename(output)
    return output


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--workbook',required=True);p.add_argument('--start',required=True);p.add_argument('--end',required=True)
    p.add_argument('--control-day',required=True);p.add_argument('--output',required=True)
    a=p.parse_args();print(collect(a.workbook,a.start,a.end,a.control_day,a.output))

if __name__=='__main__':main()
