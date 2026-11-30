"""Stage both providers and commit an immutable bond interval for the website."""
import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import sys
import tempfile

from ._dm_audit import missing_intervals as windows
from .dm_source import CODE, DMSource, normalize_name
from .normalize import normalize


ROOT = Path(__file__).resolve().parents[1]


def load(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def write(path, value):
    data = json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf8')
    fd, temp = tempfile.mkstemp(prefix='.'+path.name+'-', dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp,path)
    finally:
        Path(temp).unlink(missing_ok=True)


@contextmanager
def writer_lock(root):
    root.mkdir(parents=True,exist_ok=True)
    with (root/'.import.lock').open('a+b') as lock:
        if lock.tell() == 0:
            lock.write(b'0')
            lock.flush()
        lock.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(),fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError('已有债券导入任务在执行') from exc
        yield


def dates(start, end):
    lo,hi = date.fromisoformat(start),date.fromisoformat(end)
    today = datetime.now(timezone(timedelta(hours=8))).date()
    if lo.isoformat()!=start or hi.isoformat()!=end or lo>hi or hi>today:
        raise ValueError('请输入有效的 ISO 日期区间，结束日不超过今天')
    return lo,hi


def receipt_intervals(data_root, code):
    entries = []
    for p in sorted((data_root/'imports'/code).glob('*/receipt.json')):
        receipt = load(p)
        if receipt.get('status')!='complete' or receipt.get('code')!=code:
            raise ValueError(f'无效导入回执 {p.name}')
        if digest(p.parent/'bundle.json') != receipt['bundleSha256']:
            raise ValueError(f'导入数据校验失败 {p.parent.name}')
        entries.append((receipt['start'],receipt['end']))
    return entries


def evidence_hashes(folder):
    return {p.relative_to(folder).as_posix():digest(p) for p in sorted(folder.rglob('*')) if p.is_file()}


def checkpoint(path, evidence, identity, fetch):
    if path.exists():
        saved = load(path)
        if saved['identity'] != identity or saved['evidence'] != evidence_hashes(evidence):
            raise ValueError('待续跑批次身份或源证据校验失败')
        return saved['result']
    evidence.mkdir(parents=True,exist_ok=True)
    result = fetch()
    write(path, {'identity':identity,'evidence':evidence_hashes(evidence),'result':result})
    return result


def decorate(ref, prefix, evidence):
    file = ref.get('file')
    if not file:
        return ref
    rel = PurePosixPath(str(file).replace('\\','/'))
    if rel.is_absolute() or '..' in rel.parts or str(rel) not in evidence or evidence[str(rel)] != ref.get('sha256'):
        raise ValueError('源文件引用不在本批次或哈希不符')
    return {**ref,'file':f'{prefix}/{rel.as_posix()}'}


def catalog_item(target, terms, catalog):
    code, issuer = target['bondCode'], target['issuer']
    old = next((item for item in catalog if item['id']==code),None)
    same_issuer = next((item for item in catalog if normalize_name(item.get('issuer'))==normalize_name(issuer)),None)
    if old and normalize_name(old.get('issuer')) != normalize_name(issuer):
        raise ValueError('同一债券代码对应不同发行主体，请核对后再导入')
    issuer_id = same_issuer['issuerId'] if same_issuer else 'i'+hashlib.sha256(normalize_name(issuer).encode()).hexdigest()[:12]
    interest = terms.get('interestStart')
    label = target.get('fullName','') or target['name']
    if any(word in label for word in ('二级资本债','无固定期限资本债')):
        category = '银行'
        product = '二级资本债' if '二级资本债' in label else '无固定期限资本债'
    else:
        category, product = '产业与城投', '普通债券'
    values = {'id':code,'code':code,'name':target['name'],'issuer':issuer,'issuerId':issuer_id,
              'shardKey':same_issuer['shardKey'] if same_issuer else issuer_id,'market':code.rsplit('.',1)[1],
              'category':category,'type':product,'issueDate':interest,'activeFrom':interest,
              'issueYear':int(interest[:4]) if interest else None,'waves':[],'role':'扩展导入',
              'coverage':'Wind 与 DM 按日期导入','terms':[], **terms}
    if old:
        values.update({key:value for key,value in old.items() if value is not None and value!=[]})
    return values


def import_bond(target, start, end, data_root, dm, wind, catalog=()):
    dates(start,end)
    root = Path(data_root).resolve()
    code = target['bondCode']
    if not CODE.fullmatch(code):
        raise ValueError('目标必须是完整市场代码')
    market = code.rsplit('.',1)[1]
    commits = []
    with writer_lock(root):
        missing = windows(start,end,receipt_intervals(root,code))
        for lo,hi in missing:
            interval = f'{lo}--{hi}'
            pending = root/'.pending'/code/interval
            ready = pending/'commit'
            raw = ready/'evidence'
            ready.mkdir(parents=True,exist_ok=True)
            identity = {'code':code,'issuer':target['issuer'],'bondUniCode':target['bondUniCode'],'comUniCode':target['comUniCode'],'start':lo,'end':hi}
            prefix = f'data/imports/{code}/{interval}/evidence'
            w = checkpoint(pending/'wind.json',raw/'wind',identity,lambda:wind(code,lo,hi,raw/'wind'))
            dm_rows = checkpoint(pending/'dm.json',raw/'dm',identity,lambda:dm(target,lo,hi,raw/'dm'))
            wind_hashes, dm_hashes = evidence_hashes(raw/'wind'),evidence_hashes(raw/'dm')
            trading = w['tradingDays']
            if w['market']!=market or sorted(set(trading))!=trading or any(not lo<=day<=hi for day in trading):
                raise ValueError('Wind 市场或交易日期越界')
            if any(row['date'] not in trading for row in w['rows']) or any(not lo<=row['issueTimeDisplay'][:10]<=hi for row,_ in dm_rows):
                raise ValueError('源数据日期越界')
            w_rows = [dict(row, source=decorate(row['source'],prefix+'/wind',wind_hashes)) for row in w['rows']]
            dm_rows = [(row,decorate(ref,prefix+'/dm',dm_hashes)) for row,ref in dm_rows]
            terms = dict(w['terms'])
            terms['sourceRefs'] = [decorate(ref,prefix+'/wind',wind_hashes) if isinstance(ref,dict) else ref
                                   for ref in terms.get('sourceRefs',[])]
            if isinstance(terms.get('source'),dict):
                terms['source'] = decorate(terms['source'],prefix+'/wind',wind_hashes)
                if terms['source'] not in terms['sourceRefs']:
                    terms['sourceRefs'].append(terms['source'])
            item = catalog_item(target,terms,catalog)
            observations, quantities = normalize(code,item,dm_rows,w_rows)
            a,b = date.fromisoformat(lo),date.fromisoformat(hi)
            closed = sorted({(a+timedelta(days=i)).isoformat() for i in range((b-a).days+1)}-set(trading))
            write(ready/'bundle.json',{'schemaVersion':1,'catalog':item,'start':lo,'end':hi,
                                       'observations':observations,'quantities':quantities,'sourceRows':[],
                                       'calendar':{market:trading},'closedCalendar':{market:closed}})
            receipt = {'status':'complete','code':code,'start':lo,'end':hi,
                       'bundleSha256':digest(ready/'bundle.json'),'rawEvidence':evidence_hashes(raw),
                       'dmRecords':len(dm_rows),'windFieldStatus':dict(Counter(row['status'] for row in w_rows)),
                       'observations':dict(Counter(row['kind'] for row in observations)), 'quantityDays':len(quantities)}
            write(ready/'receipt.json',receipt)
            final = root/'imports'/code/interval
            final.parent.mkdir(parents=True,exist_ok=True)
            ready.rename(final)
            commits.append(final.relative_to(root).as_posix())
            for name in ('dm.json','wind.json'):
                (pending/name).unlink()
            pending.rmdir()
    return {'code':code,'committed':commits,'requested':[start,end],'skipped':not missing}


def known_catalog(root):
    base = ROOT/'data/base/manifest.json'
    catalog = list(load(base)['catalog']) if base.exists() else []
    known = {item['id'] for item in catalog}
    for path in sorted((root/'imports').glob('*/*/receipt.json')):
        receipt = load(path)
        if receipt.get('status')=='complete' and receipt['code'] not in known:
            bundle = path.parent/'bundle.json'
            if digest(bundle)!=receipt['bundleSha256']:
                raise ValueError('导入数据校验失败')
            catalog.append(load(bundle)['catalog'])
            known.add(receipt['code'])
    return catalog


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bond',help='准确券名、完整名称或带市场后缀的代码')
    parser.add_argument('--start',required=True)
    parser.add_argument('--end',required=True)
    parser.add_argument('--data-root',type=Path,default=ROOT/'data')
    parser.add_argument('--dm-root',type=Path,help='DM 私有配置和会话目录')
    args = parser.parse_args()
    try:
        dates(args.start,args.end)
        catalog = known_catalog(args.data_root)
        query = normalize_name(args.bond)
        known = [item for item in catalog if item.get('kind')!='curve' and query in {normalize_name(item['id']),normalize_name(item['name'])}]
        if len(known)==1 and not windows(args.start,args.end,receipt_intervals(args.data_root,known[0]['id'])):
            result = {'code':known[0]['id'],'committed':[],'requested':[args.start,args.end],'skipped':True}
        else:
            from .wind_source import collect_wind
            source = DMSource(args.dm_root)
            target = source.resolve(args.bond)
            result = import_bond(target,args.start,args.end,args.data_root,source.collect,collect_wind,catalog)
        print(json.dumps(result,ensure_ascii=False))
        return 0
    except (OSError,ValueError,RuntimeError) as exc:
        print(f'导入失败，检查待续跑目录。{exc}',file=sys.stderr)
        return 1
    except Exception as exc:
        print(f'导入失败，检查本机 DM / Wind 会话。{getattr(exc,"code",type(exc).__name__)}',file=sys.stderr)
        return 1


if __name__=='__main__':
    raise SystemExit(main())
