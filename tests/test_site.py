import gzip, hashlib, importlib.util, json, re, shutil, subprocess, sys
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[1]
def run(*args): subprocess.run([sys.executable,str(ROOT/'site/build.py'),*map(str,args)],check=True)
def load_builder():
    spec=importlib.util.spec_from_file_location('observatory_site_build',ROOT/'site/build.py')
    builder=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    return builder
def spy_compile(builder):
    real=builder.compile_app; calls=[]
    def spy(stage, manifest):
        calls.append(stage); real(stage, manifest)
    builder.compile_app=spy
    return calls

def test_baseline(tmp_path):
    builder=load_builder()
    calls=spy_compile(builder)
    out=tmp_path/'out'; builder.build(tmp_path/'empty',out)
    assert len(calls)==1, f'compile_app called {len(calls)} times on empty increment'
    base=json.loads((ROOT/'data/base/manifest.json').read_text(encoding='utf-8'))
    snapshot=json.loads(next(out.glob('snapshot.*.json')).read_text(encoding='utf-8'))
    assert snapshot['observatoryManifest']==base
    authored=json.loads((ROOT/'site/app/src/data.json').read_text(encoding='utf-8'))
    assert snapshot['buildStatus']==authored['buildStatus']=='complete'
    for e in base['shards']:
        assert (out/(e['path']+'.gz')).read_bytes()==(ROOT/'data/base/pages'/(e['path']+'.gz')).read_bytes()

def test_full_published_compiles_once(tmp_path):
    builder=load_builder()
    calls=spy_compile(builder)
    base=json.loads((ROOT/'data/base/manifest.json').read_text(encoding='utf-8'))
    published={c['code'] for c in base['catalog'] if c.get('kind')!='curve'}
    out=tmp_path/'out'; builder.build(tmp_path/'empty',out,published)
    assert len(calls)==1, f'compile_app called {len(calls)} times on full published selection'

def test_compile_failure_keeps_existing_output(tmp_path):
    builder=load_builder()
    real=builder.compile_app; calls=[]
    def failing(stage, manifest):
        calls.append(stage)
        if len(calls)==1: real(stage, manifest)
        else: raise RuntimeError('compile failed')
    builder.compile_app=failing
    out=tmp_path/'out'
    builder.build(tmp_path/'empty',out)
    first_html=(out/'index.html').read_bytes()
    first=next(out.glob('snapshot.*.json')); first_name=first.name
    first_sha=hashlib.sha256(first.read_bytes()).hexdigest()
    with pytest.raises(RuntimeError, match='compile failed'):
        builder.build(tmp_path/'empty',out)
    assert (out/'index.html').read_bytes()==first_html
    again=next(out.glob('snapshot.*.json'))
    assert again.name==first_name and hashlib.sha256(again.read_bytes()).hexdigest()==first_sha

def test_public_build_uses_only_listed_assets(tmp_path, monkeypatch):
    builder=load_builder()
    base=tmp_path/'base'; shutil.copytree(ROOT/'data/base',base)
    (base/'pages'/'private-config.json').write_text('{}')
    (base/'pages'/'data'/'unlisted.json.gz').write_bytes(b'development cache')
    monkeypatch.setattr(builder,'BASE',base)
    out=tmp_path/'out'
    builder.build(tmp_path/'empty',out)
    assert not (out/'private-config.json').exists()
    assert not (out/'data'/'unlisted.json.gz').exists()
def test_new_bond(tmp_path):
    imports=tmp_path/'imports'; folder=imports/'TEST.IB'/'2026-11-01--2026-11-02'; folder.mkdir(parents=True)
    bundle={'schemaVersion':1,'catalog':{'id':'TEST.IB','code':'TEST.IB','issuer':'Test issuer','issuerId':'itest','shardKey':'itest','market':'IB','name':'Test','category':'其他','type':'债','issueDate':'2026-01-01','activeFrom':'2026-01-01'},'start':'2026-11-01','end':'2026-11-02','observations':[{'id':'TEST.IB','date':'2026-11-02','kind':'dailySummary','price':100}],'quantities':[],'sourceRows':[],'calendar':{'IB':['2026-11-02']},'closedCalendar':{}}
    raw=json.dumps(bundle).encode(); (folder/'bundle.json').write_bytes(raw); (folder/'receipt.json').write_text(json.dumps({'status':'complete','bundleSha256':hashlib.sha256(raw).hexdigest()}))
    out=tmp_path/'out'; run('--imports',imports,'--output',out)
    snapshot=json.loads(next(out.glob('snapshot.*.json')).read_text(encoding='utf-8')); m=snapshot['observatoryManifest']; assert m['dateRange']['last']=='2026-11-02'; assert any(x['code']=='TEST.IB' for x in m['catalog'])
    entry=next(x for x in m['shards'] if x.get('group')=='itest'); data=json.loads(gzip.decompress((out/(entry['path']+'.gz')).read_bytes())); assert data['observations'][0]['price']==100


def test_existing_valuation_fills_yield(tmp_path):
    manifest=json.loads((ROOT/'data/base/manifest.json').read_text(encoding='utf-8'))
    c=next(x for x in manifest['catalog'] if x.get('code')=='148461.SZ')
    folder=tmp_path/'imports'/'148461.SZ'/'2023-10-07--2023-10-07'; folder.mkdir(parents=True)
    row={'id':'148461.SZ','date':'2023-10-07','kind':'valuation','price':88,'yieldPct':4.2,'source':{'yield_ytm4':{'rawStatus':'valid'}},'rawValues':{'yield_ytm4':4.2}}
    b={'schemaVersion':1,'catalog':c,'start':'2023-10-07','end':'2023-10-07','observations':[row],'quantities':[],'sourceRows':[],'calendar':{},'closedCalendar':{}}
    raw=json.dumps(b).encode(); (folder/'bundle.json').write_bytes(raw); (folder/'receipt.json').write_text(json.dumps({'status':'complete','bundleSha256':hashlib.sha256(raw).hexdigest()}))
    out=tmp_path/'out'; run('--imports',tmp_path/'imports','--output',out)
    m=json.loads(next(out.glob('snapshot.*.json')).read_text(encoding='utf-8'))['observatoryManifest']; e=next(x for x in m['shards'] if x.get('group')==c['shardKey'] and x['year']==2023)
    records=json.loads(gzip.decompress((out/(e['path']+'.gz')).read_bytes()))['observations']; result=next(x for x in records if x['id']==row['id'] and x['date']==row['date'] and x['kind']=='valuation')
    assert result['price']==99.9251 and result['yieldPct']==4.2
    assert result['source']['yield_ytm4']['rawStatus']=='valid' and result['rawValues']['yield_ytm4']==4.2
    old=next(x for x in manifest['shards'] if x.get('group')==c['shardKey'] and x['year']==2023)
    assert not (out/(old['path']+'.gz')).exists()

def test_refuses_unmarked_output(tmp_path):
    out=tmp_path/'out'; out.mkdir(); (out/'important').write_text('keep')
    result=subprocess.run([sys.executable,str(ROOT/'site/build.py'),'--output',str(out)],capture_output=True)
    assert result.returncode != 0 and (out/'important').read_text()=='keep'

def test_database_requires_nonempty_selection(tmp_path):
    result=subprocess.run([sys.executable,str(ROOT/'site/build.py'),'--database',str(tmp_path/'missing.sqlite'),'--published','[]','--output',str(tmp_path/'out')],capture_output=True,text=True)
    assert result.returncode != 0 and 'empty selection' in result.stderr

def test_database_publishes_only_selected_bonds(tmp_path):
    sys.path.insert(0, str(ROOT))
    from workflow.store import sync
    db=tmp_path/'state.sqlite'; sync(db, tmp_path/'empty')
    base=json.loads((ROOT/'data/base/manifest.json').read_text(encoding='utf-8'))
    code=next(c['code'] for c in base['catalog'] if c.get('kind')!='curve')
    out=tmp_path/'out'; run('--database',db,'--published',json.dumps([code]),'--output',out)
    snapshot=json.loads(next(out.glob('snapshot.*.json')).read_text(encoding='utf-8')); m=snapshot['observatoryManifest']
    assert [c['code'] for c in m['catalog'] if c.get('kind')!='curve']==[code]
    assert sum(c.get('kind')=='curve' for c in m['catalog'])==101
    for e in m['shards']:
        data=json.loads(gzip.decompress((out/(e['path']+'.gz')).read_bytes()))
        if e.get('group'):
            assert all(r['id']==code for f in ('observations','quantities') for r in data.get(f,[]))
            assert all(r.get('代码',r.get('id'))==code for r in data.get('sourceRows',[]))
    allowed=set(builder_path for builder_path in ('index.html','_worker.js','_routes.json','_headers','404.html','robots.txt','appendix/legacy.html.gz','.bond-observatory-build'))
    allowed.add(next(out.glob('snapshot.*.json')).name)
    allowed.update(e['path']+'.gz' for e in m['shards'])
    assert {p.relative_to(out).as_posix() for p in out.rglob('*') if p.is_file()}==allowed

    all_codes=[c['code'] for c in base['catalog'] if c.get('kind')!='curve']
    full=tmp_path/'full'; run('--database',db,'--published',json.dumps(all_codes),'--output',full)
    files=list(full.glob('snapshot.*.json')); assert len(files)==1
    match=re.fullmatch(r'snapshot\.([a-f0-9]{64})\.json',files[0].name)
    assert match and hashlib.sha256(files[0].read_bytes()).hexdigest()==match.group(1)
    full_snapshot=json.loads(files[0].read_text(encoding='utf-8'))
    assert full_snapshot['observatoryManifest']==base
    authored=json.loads((ROOT/'site/app/src/data.json').read_text(encoding='utf-8'))
    assert full_snapshot['buildStatus']==authored['buildStatus']=='complete'
    assert (full/'index.html').is_file()
    for e in base['shards']:
        assert (full/(e['path']+'.gz')).read_bytes()==(ROOT/'data/base/pages'/(e['path']+'.gz')).read_bytes()
    result=subprocess.run([sys.executable,str(ROOT/'site/build.py'),'--database',str(db),'--published','["UNKNOWN"]','--output',str(tmp_path/'bad')],capture_output=True,text=True)
    assert result.returncode and 'unknown published code' in result.stderr

def write_bundle(imports,code,start,end,catalog,observations=(),quantities=(),source_rows=()):
    folder=imports/code/f'{start}--{end}'; folder.mkdir(parents=True)
    bundle={'schemaVersion':1,'catalog':catalog,'start':start,'end':end,'observations':list(observations),
            'quantities':list(quantities),'sourceRows':list(source_rows),'calendar':{},'closedCalendar':{}}
    raw=json.dumps(bundle).encode()
    (folder/'bundle.json').write_bytes(raw)
    (folder/'receipt.json').write_text(json.dumps({'status':'complete','bundleSha256':hashlib.sha256(raw).hexdigest()}))

def test_restricted_filters_new_shards(tmp_path):
    # A restricted publish must apply the whitelist to EVERY bond shard that becomes public:
    # base shards, increments into existing shards, new years of existing issuers (no base entry)
    # and brand-new issuers (whole new group). The last two used to bypass the filter because
    # they only enter the manifest shard list at the rewrite loop, after the whitelist pass.
    builder=load_builder()
    manifest=json.loads((ROOT/'data/base/manifest.json').read_text(encoding='utf-8'))
    van=next(x for x in manifest['catalog'] if x.get('code')=='149975.SZ')
    h1=next(x for x in manifest['catalog'] if x.get('code')=='149358.SZ')
    assert van['shardKey']==h1['shardKey']
    imports=tmp_path/'imports'
    # (b) 已有分包的增量：已选券 149975.SZ 写入已存在的 2025 分包 —— 过滤后必须仍在
    write_bundle(imports,'149975.SZ','2025-06-02','2025-06-02',van,
        observations=[{'id':'149975.SZ','date':'2025-06-02','kind':'dailySummary','price':101.5}],
        quantities=[{'id':'149975.SZ','date':'2025-06-02','face':300,'balance':2200}],
        source_rows=[{'id':'149975.SZ','date':'2025-06-02','代码':'149975.SZ','日期':'2025-06-02','来源':'DM'}])
    # (c) 已有主体新年份：未选券 149358.SZ 写入该组尚无基线的 2027 分包
    write_bundle(imports,'149358.SZ','2027-03-02','2027-03-02',h1,
        observations=[{'id':'149358.SZ','date':'2027-03-02','kind':'dailySummary','price':90}],
        quantities=[{'id':'149358.SZ','date':'2027-03-02','face':500,'balance':4800}],
        source_rows=[{'id':'149358.SZ','date':'2027-03-02','代码':'149358.SZ','日期':'2027-03-02','来源':'DM'}])
    # (d) 新主体：NEWTEST.IB 整组新增
    write_bundle(imports,'NEWTEST.IB','2027-03-03','2027-03-03',
        {'id':'NEWTEST.IB','code':'NEWTEST.IB','issuer':'New issuer','issuerId':'newtest','shardKey':'newtest',
         'market':'IB','name':'NewTest','category':'其他','type':'债','issueDate':'2027-01-01','activeFrom':'2027-01-01'},
        observations=[{'id':'NEWTEST.IB','date':'2027-03-03','kind':'dailySummary','price':100}],
        quantities=[{'id':'NEWTEST.IB','date':'2027-03-03','face':700,'balance':7000}],
        source_rows=[{'id':'NEWTEST.IB','date':'2027-03-03','代码':'NEWTEST.IB','日期':'2027-03-03','来源':'DM'}])
    out=tmp_path/'out'; calls=spy_compile(builder)
    builder.build(imports,out,{'149975.SZ'})
    assert len(calls)==1
    snapshot=json.loads(next(out.glob('snapshot.*.json')).read_text(encoding='utf-8'))
    m=snapshot['observatoryManifest']
    assert [c['code'] for c in m['catalog'] if c.get('kind')!='curve']==['149975.SZ']
    for e in m['shards']:
        if not e.get('group'): continue
        data=json.loads(gzip.decompress((out/(e['path']+'.gz')).read_bytes()))
        for field in ('observations','quantities'):
            assert all(r.get('id')=='149975.SZ' for r in data.get(field,[])), (e['path'],field,'未选券记录泄漏')
        assert all(r.get('代码',r.get('id'))=='149975.SZ' for r in data.get('sourceRows',[])), (e['path'],'sourceRows','未选券记录泄漏')
    # 已选券的合成增量仍在（增量不因过滤丢失）
    kept=next(e for e in m['shards'] if e.get('group')==van['shardKey'] and e['year']==2025)
    kept_data=json.loads(gzip.decompress((out/(kept['path']+'.gz')).read_bytes()))
    assert any(r.get('id')=='149975.SZ' and r.get('date')=='2025-06-02' for r in kept_data.get('observations',[]))
    assert any(r.get('id')=='149975.SZ' and r.get('date')=='2025-06-02' for r in kept_data.get('quantities',[]))
    # 新主体/新年份的分包仍然公开（内容被清空而非整个丢弃）
    assert any(e.get('group')=='newtest' for e in m['shards'])
    assert any(e.get('group')==h1['shardKey'] and e['year']==2027 for e in m['shards'])

def test_rejects_reserved_shard_group(tmp_path):
    # A bond issuer group literally named `calendar` collides with the RESERVED calendar shard
    # keys: its bond records merge into the public calendar shard, where neither the shard-shape
    # validation nor the restricted whitelist ever looks. The build must refuse such groups.
    builder=load_builder()
    imports=tmp_path/'imports'
    write_bundle(imports,'NEWCAL.SZ','2025-06-02','2025-06-02',
        {'id':'NEWCAL.SZ','code':'NEWCAL.SZ','issuer':'Reserved issuer','issuerId':'calendar','shardKey':'calendar',
         'market':'SZ','name':'NewCal','category':'其他','type':'债','issueDate':'2025-01-01','activeFrom':'2025-01-01'},
        observations=[{'id':'NEWCAL.SZ','date':'2025-06-02','kind':'dailySummary','price':100}],
        quantities=[{'id':'NEWCAL.SZ','date':'2025-06-02','face':900,'balance':9000}],
        source_rows=[{'id':'NEWCAL.SZ','date':'2025-06-02','代码':'NEWCAL.SZ','日期':'2025-06-02','来源':'DM'}])
    with pytest.raises(ValueError, match='reserved shard key'):
        builder.build(imports,tmp_path/'out',{'149975.SZ'})
    with pytest.raises(ValueError, match='reserved shard key'):
        builder.build(imports,tmp_path/'out2')

def test_source_row_identity_conflict_rejected(tmp_path):
    # 统一标识规则：来源行以 id 识别（历史行可回退「代码」）；两字段同时存在且不一致必须在
    # 构建阶段报错——否则受限过滤按「代码」优先会把 id 属于未选券的行误保留。
    builder=load_builder()
    imports=tmp_path/'imports'
    write_bundle(imports,'NEWCONF.SZ','2025-06-02','2025-06-02',
        {'id':'NEWCONF.SZ','code':'NEWCONF.SZ','issuer':'Conf issuer','issuerId':'confgrp','shardKey':'confgrp',
         'market':'SZ','name':'NewConf','category':'其他','type':'债','issueDate':'2025-01-01','activeFrom':'2025-01-01'},
        observations=[{'id':'NEWCONF.SZ','date':'2025-06-02','kind':'dailySummary','price':100}],
        quantities=[{'id':'NEWCONF.SZ','date':'2025-06-02','face':900,'balance':9000}],
        source_rows=[{'id':'NEWCONF.SZ','date':'2025-06-02','代码':'149975.SZ','日期':'2025-06-02','来源':'DM'}])
    with pytest.raises(ValueError, match='来源行标识冲突'):
        builder.build(imports,tmp_path/'out',{'149975.SZ'})

def test_store_rejects_source_row_identity_conflict(tmp_path):
    sys.path.insert(0, str(ROOT))
    from workflow.store import _validate_bundle
    code='NEWCONF.SZ'; start='2025-06-02'; end='2025-06-02'
    bundle={'schemaVersion':1,
      'catalog':{'id':code,'code':code,'issuer':'Conf issuer','issuerId':'confgrp','shardKey':'confgrp',
        'market':'SZ','name':'NewConf','category':'其他','type':'债','issueDate':'2025-01-01','activeFrom':'2025-01-01'},
      'start':start,'end':end,
      'observations':[{'id':code,'date':start,'kind':'dailySummary','price':100}],'quantities':[],
      'sourceRows':[{'id':code,'date':start,'代码':'149975.SZ','日期':start,'来源':'DM'}],
      'calendar':{},'closedCalendar':{}}
    raw=json.dumps(bundle).encode()
    files={'bundle.json':raw,
      'receipt.json':json.dumps({'status':'complete','bundleSha256':hashlib.sha256(raw).hexdigest(),
        'code':code,'start':start,'end':end,'rawEvidence':{}}).encode()}
    with pytest.raises(ValueError, match='来源行标识冲突'):
        _validate_bundle(files,code,start+'--'+end)
