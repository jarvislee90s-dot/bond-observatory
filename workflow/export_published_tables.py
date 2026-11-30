"""Export a published observatory package to bilingual Excel tables."""
import argparse
from datetime import datetime
import gzip
import hashlib
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell

BASE = [('code','债券代码'),('date','日期')]
RATES = [('ytm_pct','到期收益率（%）'),('yte_pct','行权收益率（%）'),
         ('ytm_years','到期待偿期（年）'),('yte_years','行权待偿期（年）')]
SIZE = [('face_10k','成交面额（万元）'),('amount_yuan','成交金额（元）')]
DAILY = BASE+[('source','量价来源'),('price','日成交均价')]+SIZE
SCHEMAS = {
    '请求清单': [('code','债券代码'),('start_date','开始日期（选填）'),('end_date','结束日期（选填）')],
    '债券目录': [('code','债券代码'),('name','债券简称'),('issuer','发行人名称'),('market','市场'),
                 ('interest_start','起息日'),('issue_years','初始发行期限（年）'),('issue_structure','期限结构'),
                 ('first_exercise_date','首次行权日'),('maturity_date','到期日'),('exit_date','确认退出日'),
                 ('source_refs','条款证据'), ('observation_start','开始日期'), ('observation_end','结束日期'), ('issue_method','发行方式')],
    'DM逐笔成交': BASE+[('trade_time','成交时点'),('source','取数来源／报告渠道'),('source_record_id','源成交编号'),('price','成交净价')]+RATES+SIZE,
    'DM独立估值': BASE+[('source','估值取数来源'),('price','估值净价')]+RATES+
        [('price_source','净价来源'),('ytm_source','到期收益率来源'),('yte_source','行权收益率来源')],
    'Wind银行间日量价': DAILY,
    'DM交易所日量价': DAILY,
    'Wind历史存量': BASE+[('balance_10k','历史存量（万元）'),('balance_source','存量来源')],
    '市场交易日历': [('market','市场'),('date','日期'),('is_open','是否开市')],
    '曲线登记': [('family','曲线家族'),('source','数据源'),('provider_code','供应商曲线代码'),('enabled','全量更新'),('evidence','核验证据')],
    '基准曲线': [('family','曲线家族'),('date','日期'),('tenor','节点期限（年）'),('value','节点收益率（%）'),('source','来源'),('provider_code','供应商曲线代码'),('evidence','核验证据')],
}
LEGACY = '历史交易所日量价'
ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT/'output'
RELEASES = ROOT/'data/releases'
CANDIDATES = ROOT/'.work/候选发布包'


def current_release():
    releases = RELEASES if (RELEASES/'current-release.txt').is_file() else OUTPUT
    release = (releases/'current-release.txt').read_text(encoding='utf-8').strip()
    if not release or Path(release).name != release or release in ('.', '..'):
        raise ValueError('当前发布版本指针无效')
    return releases/release


def current_pages():
    pages = current_release()/'pages'
    if not (pages/'index.html').is_file():
        raise FileNotFoundError(f'当前发布包缺首页：{pages}')
    return pages


def current_workbook(pages=None):
    pages = pages or current_pages()
    release = pages.parent
    return verified_workbook(release, pages, OUTPUT if release.parent == RELEASES else release)


def verified_workbook(release, pages, workbook_folder):
    receipt_path, = release.glob('全量数据_*.xlsx.receipt.json')
    receipt = json.loads(receipt_path.read_bytes())
    name = receipt['file']
    if Path(name).name != name or not name.endswith('.xlsx'):
        raise ValueError('全量 Excel 回执中的文件名无效')
    workbook = workbook_folder/name
    snapshot, = pages.glob('snapshot.*.json')
    load_manifest(pages)
    with workbook.open('rb') as stream:
        if (receipt['snapshot'] != snapshot.name.split('.')[1]
                or hashlib.file_digest(stream,'sha256').hexdigest() != receipt['sha256']):
            raise ValueError('全量 Excel 与正式快照校验不符')
    return workbook


def candidate_release():
    pointer = CANDIDATES/'current-candidate.json'
    if not pointer.is_file():
        raise FileNotFoundError('没有已通过验收的候选，请先运行一键导入')
    identity = json.loads(pointer.read_bytes())
    name = identity['release']
    if not name.startswith('候选_') or Path(name).name != name:
        raise ValueError('候选版本指针无效')
    release = (CANDIDATES/name).resolve()
    if release.parent != CANDIDATES.resolve():
        raise ValueError('候选版本路径超出候选目录')
    pages = release/'pages'
    report = json.loads((release/'覆盖验收.json').read_bytes())
    snapshot, = pages.glob('snapshot.*.json')
    if report.get('status') != '通过' or report.get('snapshot') != identity['snapshot'] or snapshot.name.split('.')[1] != identity['snapshot']:
        raise ValueError('候选指针、快照和验收回执不一致')
    verified_workbook(release,pages,release)
    return release


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load_manifest(root):
    snapshot, = root.glob('snapshot.*.json')
    raw = snapshot.read_bytes()
    if digest(raw) != snapshot.name.split('.')[1] or snapshot.name.encode() not in (root/'index.html').read_bytes():
        raise ValueError('发布包快照校验失败')
    return json.loads(raw)['observatoryManifest']


def headers(sheet, columns):
    sheet.freeze_panes = 'C3'
    for i in (1, 0):
        sheet.append([pair[i] for pair in columns])


def append(sheet, columns, row):
    cells = []
    for field, _ in columns:
        value = row.get(field)
        if isinstance(value, (list, dict)):
            value = json.dumps(value, ensure_ascii=False)
        if isinstance(value, str):
            cell = WriteOnlyCell(sheet, value=value)
            cell.data_type = 's'
            cells.append(cell)
        else:
            cells.append(value)
    sheet.append(cells)


def quotes(row):
    result = {'code':row['id'], 'date':row['date'], 'price':row.get('price')}
    src = row.get('source') or {}
    if row['kind'] == 'trade':
        stamp = src.get('时点') or ''
        provider = 'DM' if row.get('basis','').startswith('DM') else row.get('basis') or '来源待核'
        result.update(trade_time=stamp.split()[-1] if stamp else None,
                      source=provider+(' · '+src['源'] if src.get('源') else ''), source_record_id=src.get('record_id'),
                      ytm_pct=src.get('来源YTM'), yte_pct=src.get('来源YTE'),
                      face_10k=row.get('face'), amount_yuan=row.get('amount'))
    else:
        result['source'] = row.get('basis')
        providers = row.get('valuationSources') or {}
        default = 'DM' if str(result['source']).startswith('DM') else 'Wind' if str(result['source']).startswith('Wind') else result['source']
        if row.get('price') is not None:
            result['price_source'] = (providers.get('price') or {}).get('provider', default)
    for y in row.get('yields') or [row]:
        basis=y.get('yieldBasis')
        if basis in ('YTM','YTE'):
            stem=basis.lower()
            result[stem+'_pct']=y.get('yieldPct')
            result[stem+'_years']=y.get('tenorYears',y.get('tenor'))
            if row['kind']=='valuation' and y.get('yieldPct') is not None:
                result[stem+'_source'] = (providers.get(basis) or {}).get('provider', default)
    return result


def data_rows(shard):
    """Project the published observations to the six bond data tables."""
    quantities={(r['id'],r['date']):r for r in shard.get('quantities',[])}
    seen=set()
    for row in shard.get('observations',[]):
        kind=row.get('kind')
        if kind=='trade':yield 'DM逐笔成交', quotes(row)
        elif kind=='valuation':yield 'DM独立估值', quotes(row)
        elif kind=='dailySummary':
            code,day=row['id'],row['date']
            src='DM' if row.get('basis','').startswith('DM ') else 'Wind'
            q=quantities.get((code,day),{})
            if src!='DM' or not q.get('dailyChannels'):
                yield (('DM交易所日量价' if src=='DM' else 'Wind银行间日量价' if code.endswith('.IB') else LEGACY),
                     dict(code=code,date=day,source=src,price=row.get('price'),face_10k=q.get('face'),amount_yuan=q.get('amount')))
            seen.add((code,day))
    for (code,day),q in quantities.items():
        for channel in q.get('dailyChannels') or ():
            yield 'DM交易所日量价', channel
        if (code,day) not in seen and not q.get('dailyChannels') and (q.get('face') is not None or q.get('amount') is not None):
            refs=q.get('sourceRefs') or []
            src='DM' if any(r.get('字段')=='dm_daily_face' for r in refs) else 'Wind'
            yield (('DM交易所日量价' if src=='DM' else 'Wind银行间日量价' if code.endswith('.IB') else LEGACY),
                 dict(code=code,date=day,source=src,face_10k=q.get('face'),amount_yuan=q.get('amount')))
        if q.get('balance') is not None:
            yield 'Wind历史存量', dict(code=code,date=day,balance_10k=q['balance'],balance_source='Wind')


def export(root, output, only=None, *, workbook=False, observation_windows=None):
    observation_windows = observation_windows or {}
    m=load_manifest(root)
    schemas={**SCHEMAS, LEGACY:DAILY}
    if not workbook:
        del schemas['请求清单']
    names=list(schemas) if only is None else [only]
    if any(name not in schemas for name in names): raise ValueError('未知表名')
    if workbook:
        output=output.resolve()
        if only or output.suffix.lower()!='.xlsx':
            raise ValueError('合并工作簿需要 .xlsx 输出路径')
        protected=(root.resolve(), (ROOT/'data').resolve(), (ROOT/'清单').resolve())
        if any(output.is_relative_to(folder) for folder in protected) or output.exists():
            raise ValueError('请选择新的 .xlsx 文件，避免覆盖模板、源数据或已有导出')
        output.parent.mkdir(parents=True,exist_ok=True)
        combined=Workbook(write_only=True)
        books=dict.fromkeys(names,combined)
    else:
        output.mkdir(parents=True,exist_ok=False)
        books={name:Workbook(write_only=True) for name in names}
    sheets={name:book.create_sheet(name) for name,book in books.items()}
    counts={name:0 for name in names}
    for name,sheet in sheets.items():headers(sheet,schemas[name])
    def emit(name,row):
        if name in sheets:
            if counts[name]>=1048574:
                raise ValueError(f'{name} 超过 Excel 单表行数上限')
            append(sheets[name],schemas[name],row)
            counts[name]+=1
            if counts[name] == 940000:
                print(f'Excel 容量提醒：{name} 已达 940000 行，剩余 {1048574-counts[name]} 行', flush=True)

    for row in m.get('curveRegistry', []):
        emit('曲线登记', row)
    for c in m['catalog']:
        if c.get('kind')=='curve':continue
        wind=c.get('windRaw') or {}
        start, end = observation_windows.get(c['code'], c.get('observationWindow') or (None, None))
        emit('债券目录',dict(code=c['code'],name=c['name'],issuer=c['issuer'],market=c.get('market'),
             interest_start=c.get('interestStart'),issue_years=wind.get('issueYears') if isinstance(wind,dict) else None,
             issue_structure=wind.get('structure') if isinstance(wind,dict) else None,
             first_exercise_date=c.get('firstExerciseDate'),maturity_date=c.get('maturityDate'),
             exit_date=c.get('exitDate'),source_refs=c.get('sourceRefs'),
             observation_start=start, observation_end=end, issue_method=c.get('issueMethod')))
    curve_registry={row['family']:row for row in m.get('curveRegistry',[])}
    for e in m['shards']:
        name=e['path']
        if Path(name).name!=name.split('/')[-1] or not name.startswith('data/') or name.count('/')!=1 or not name.endswith('.json'):
            raise ValueError('无效分包路径')
        if e.get('kind')=='liquidityIndex':
            continue
        raw=gzip.decompress((root/(name+'.gz')).read_bytes())
        if digest(raw)!=e['sha256']:raise ValueError(f'分包哈希不符：{name}')
        shard=json.loads(raw)
        for state,is_open in (('calendar',True),('closedCalendar',False)):
            for market,days in shard.get(state,{}).items():
                for day in days:emit('市场交易日历',dict(market=market,date=day,is_open=is_open))
        for node in shard.get('curveNodes',[]):
            registered=curve_registry.get(node['family'])
            if registered and str(node.get('curveId'))==registered['provider_code']:
                node={**node,'provider_code':registered['provider_code'],
                      'source':registered['source'],'evidence':node.get('evidence') or node.get('source')}
            emit('基准曲线',node)
        for table, row in data_rows(shard):
            emit(table, row)
    receipt={'snapshot':digest(next(root.glob('snapshot.*.json')).read_bytes()),'rows':counts}
    if workbook:
        with TemporaryDirectory(prefix='.export-', dir=output.parent) as folder:
            temporary=Path(folder)/output.name
            combined.save(temporary)
            temporary.rename(output)
        receipt_path=output.with_suffix('.xlsx.receipt.json')
        with output.open('rb') as handle:
            receipt.update(file=output.name, sha256=hashlib.file_digest(handle,'sha256').hexdigest())
    else:
        for name,book in books.items():book.save(output/(name+'.xlsx'))
        receipt_path=output/'导出回执.json'
    receipt_path.write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
    return counts


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--published',type=Path)
    parser.add_argument('--current-pages',action='store_true')
    parser.add_argument('--candidate-pages',action='store_true')
    parser.add_argument('--candidate-workbook',action='store_true')
    parser.add_argument('--current-workbook',action='store_true')
    parser.add_argument('--copy-current',action='store_true')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--table')
    parser.add_argument('--workbook',action='store_true')
    parser.add_argument('--schema-json',action='store_true')
    args=parser.parse_args()
    if args.current_pages:
        print(current_pages())
    elif args.candidate_pages:
        print(candidate_release()/'pages')
    elif args.candidate_workbook:
        release = candidate_release()
        receipt, = release.glob('全量数据_*.xlsx.receipt.json')
        print(release/json.loads(receipt.read_bytes())['file'])
    elif args.current_workbook:
        print(current_workbook())
    elif args.copy_current:
        workbook = current_workbook()
        stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        folder = ROOT/'.work'/'导出'/stamp
        folder.mkdir(parents=True)
        shutil.copy2(workbook, folder/workbook.name)
        shutil.copy2(current_release()/(workbook.name+'.receipt.json'), folder/(workbook.name+'.receipt.json'))
        print(f'导出位置 {folder/workbook.name}')
    elif args.schema_json:
        print(json.dumps(SCHEMAS,ensure_ascii=False))
    else:
        output=args.output
        if args.workbook and output is None:
            timestamp=datetime.now().strftime('%Y%m%d-%H%M%S-%f')
            output=ROOT/'.work'/'导出'/f'全量数据_{timestamp}.xlsx'
        if output is None:
            parser.error('分表导出需要 --output')
        print(f'正在导出 {output.resolve()}',flush=True)
        print(json.dumps(export(args.published or current_pages(),output,args.table,workbook=args.workbook),ensure_ascii=False))
        print(f'导出位置 {output.resolve()}')


if __name__=='__main__':main()
