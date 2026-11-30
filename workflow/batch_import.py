from pathlib import Path
import json, subprocess, sys, tomllib
from datetime import date, datetime
from openpyxl import load_workbook
from . import store
from .import_bond import dates, import_bond, known_catalog
from .dm_source import CODE, DMSource, normalize_name

ROOT = Path(__file__).resolve().parents[1]
NEW_HEADERS = ('发行主体', '债券简称', '债券代码', '开始日期', '结束日期')
TRACK_HEADERS = ('发行主体', '债券简称', '债券代码', '发布到图览')

def read_rows(path, headers):
    wb = load_workbook(path, read_only=True, data_only=False)
    try:
        if len(wb.sheetnames) != 1: raise ValueError(f'{path.name}: 必须只有一个工作表')
        rows = list(wb.active.values)
        if not rows or tuple(rows[0][:len(headers)]) != headers or any(v is not None and str(v).strip() for v in rows[0][len(headers):]): raise ValueError(f'{path.name}: 表头不匹配')
        result = []
        for number, row in enumerate(rows[1:], 2):
            if not any(v is not None and str(v).strip() for v in row): continue
            if any(isinstance(v, str) and v.startswith('=') for v in row): raise ValueError(f'{path.name}:{number} 不支持公式')
            if any(v is not None and str(v).strip() for v in row[len(headers):]): raise ValueError(f'{path.name}:{number} 有额外列')
            values = list(row[:len(headers)])
            if len(values) < len(headers) or any(v is None or not str(v).strip() for v in values): raise ValueError(f'{path.name}:{number} 存在空字段')
            result.append(values)
        return result
    finally: wb.close()

def day(value):
    if isinstance(value, (datetime, date)): return value.date().isoformat() if isinstance(value, datetime) else value.isoformat()
    return str(value).strip()

def validate(new_path, track_path):
    new = read_rows(new_path, NEW_HEADERS); track = read_rows(track_path, TRACK_HEADERS)
    seen = set()
    for row in new:
        row[:3] = [str(x).strip() for x in row[:3]]
        row[3:] = [day(x) for x in row[3:]]
        if not CODE.fullmatch(row[2]): raise ValueError('新增清单代码须带市场后缀')
        dates(*row[3:])
        key = (row[2], row[3], row[4])
        if key in seen: raise ValueError('新增清单存在重复区间')
        seen.add(key)
    published = []; seen = set(); identities = {}
    for row in track:
        issuer, name, code, flag = [str(x).strip() for x in row]
        if not CODE.fullmatch(code) or code in seen: raise ValueError('跟踪清单代码无效或重复')
        if flag not in ('是', '否'): raise ValueError('发布到图览须填写是或否')
        seen.add(code)
        identities[code] = (normalize_name(issuer), normalize_name(name))
        if flag == '是': published.append(code)
    for issuer, name, code, _, _ in new:
        if identities.get(code) != (normalize_name(issuer), normalize_name(name)):
            raise ValueError(f'新增清单 {code} 须在跟踪清单中，且发行主体和简称一致')
    return new, published

def run(config_path=ROOT/'config.toml'):
    report = {'status':'failed', 'stage':'configuration', 'items':[], 'sync':None}
    reports = ROOT/'.work'/'历史批次'; reports.mkdir(parents=True, exist_ok=True)
    report_path = reports/(datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.json')
    try:
        config_path = Path(config_path)
        if config_path == ROOT/'config.toml' and not config_path.exists(): config_path = ROOT/'config.example.toml'
        config = tomllib.loads(config_path.read_text(encoding='utf-8-sig'))
        def path(key, default): return (ROOT / config.get(key, default)).resolve()
        report['stage'] = 'validation'
        new, published = validate(path('new_list','清单/新增取数清单.xlsx'), path('tracking_list','清单/全量跟踪清单.xlsx'))
        data = path('data_root','data'); db = path('database','data/store/observatory.sqlite')
        report['stage'] = 'import'
        catalog = known_catalog(data)
        if new:
            source = None
            for issuer, name, code, start, end in new:
                item = {'code':code, 'requested':[start,end], 'status':'failed'}; report['items'].append(item)
                try:
                    from .wind_source import collect_wind
                    if source is None:
                        source = DMSource(path('dm_root', '') if config.get('dm_root') else None)
                    target = source.resolve(code)
                    if any(normalize_name(a) != normalize_name(b) for a,b in ((issuer,target['issuer']), (name,target['name']), (code,target['bondCode']))):
                        raise ValueError('DM 返回的发行主体、简称或代码不匹配')
                    item['result'] = import_bond(target,start,end,data,source.collect,collect_wind,catalog)
                    item['status'] = 'complete'
                    catalog = known_catalog(data)
                except Exception as exc:
                    item['error'] = f'{type(exc).__name__}: {exc}' if isinstance(exc, ValueError) else f'{type(exc).__name__} (请检查本机数据源配置和会话)' 
        report['stage'] = 'sync'
        report['sync'] = store.sync(db, data/'imports')
        if any(x['status'] != 'complete' for x in report['items']): raise RuntimeError('部分债券导入失败；已同步成功的提交')
        report['stage'] = 'build'
        selection = reports/(report_path.stem+'-published.json')
        selection.write_text(json.dumps(published,ensure_ascii=False),encoding='utf8')
        command = [sys.executable, str(ROOT/'site/build.py'), '--database',str(db),'--published',str(selection),'--imports',str(data/'imports')]
        report['command'] = command
        subprocess.run(command, cwd=ROOT, check=True)
        report['status'] = 'complete'
        report['stage'] = 'complete'
    except Exception as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
    finally:
        report_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(f'报告: {report_path}')
    return 0 if report['status']=='complete' else 1

if __name__ == '__main__':
    raise SystemExit(run(Path(sys.argv[1]) if len(sys.argv)>1 else ROOT/'config.toml'))
