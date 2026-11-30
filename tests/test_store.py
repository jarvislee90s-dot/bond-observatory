import gzip, hashlib, json, sqlite3
import pytest
from workflow import store

def digest(x): return hashlib.sha256(x).hexdigest()
def setup(tmp_path, monkeypatch):
    base=tmp_path/'base'; pages=base/'pages'; (pages/'data').mkdir(parents=True)
    shard={'version':'v','observations':[{'id':'A','date':'2024-01-01','kind':'valuation','price':1}], 'quantities':[], 'sourceRows':[]}
    raw=json.dumps(shard).encode(); (pages/'data/a.json.gz').write_bytes(gzip.compress(raw))
    manifest={'catalog':[{'id':'A','code':'A','issuer':'I'},{'id':'curve-1','code':'1Y','kind':'curve'},{'id':'curve-2','code':'1Y','kind':'curve'}], 'shards':[{'path':'data/a.json','sha256':digest(raw)}]}
    (base/'manifest.json').write_text(json.dumps(manifest),encoding='utf-8'); monkeypatch.setattr(store,'BASE',base)
    return tmp_path/'db.sqlite',tmp_path/'imports'

def bundle(imports):
    folder=imports/'A'/'2024-01-01--2024-01-02'; (folder/'evidence').mkdir(parents=True)
    evidence=b'raw'; (folder/'evidence/source').write_bytes(evidence)
    b={'schemaVersion':1,'catalog':{'id':'A','code':'A','issuer':'I'},'start':'2024-01-01','end':'2024-01-02','observations':[{'id':'A','date':'2024-01-01','kind':'valuation','price':2,'yield':3,'source':{'file':'data/imports/A/2024-01-01--2024-01-02/evidence/source','sha256':digest(evidence)}}], 'quantities':[], 'sourceRows':[], 'calendar':{},'closedCalendar':{}}
    raw=json.dumps(b).encode(); (folder/'bundle.json').write_bytes(raw)
    receipt={'status':'complete','code':'A','start':b['start'],'end':b['end'],'bundleSha256':digest(raw),'rawEvidence':{'source':digest(evidence)}}
    (folder/'receipt.json').write_text(json.dumps(receipt),encoding='utf-8'); return folder

def test_verify_rejects_missing_database(tmp_path):
    with pytest.raises(ValueError): store.verify_base(tmp_path/'missing.sqlite')

def test_repeat_import_and_materialize(tmp_path, monkeypatch):
    db,imports=setup(tmp_path,monkeypatch); folder=bundle(imports)
    first=store.sync(db,imports); assert first['catalog']==1 and first['curves']==2
    assert store.sync(db,imports)==first
    with sqlite3.connect(db) as conn:
        rows=conn.execute('select payload from observations').fetchall()
    assert len(rows)==1 and json.loads(rows[0][0])['price']==1 and json.loads(rows[0][0])['yield']==3
    store.materialize_imports(db,tmp_path/'out')
    assert (tmp_path/'out/A'/folder.name/'evidence/source').read_bytes()==b'raw'

def test_rejects_bad_receipt_and_source_atomically(tmp_path,monkeypatch):
    db,imports=setup(tmp_path,monkeypatch); folder=bundle(imports)
    (folder/'evidence/source').write_bytes(b'changed')
    with pytest.raises(ValueError): store.sync(db,imports)
    (folder/'evidence/source').write_bytes(b'raw')
    receipt=json.loads((folder/'receipt.json').read_bytes()); receipt['code']='B'; (folder/'receipt.json').write_text(json.dumps(receipt))
    with pytest.raises(ValueError): store.sync(db,imports)

def test_export_includes_valuation_and_quantity(tmp_path,monkeypatch):
    from workflow.export_data import export
    db,imports=setup(tmp_path,monkeypatch); store.sync(db,imports)
    with sqlite3.connect(db) as conn: conn.execute('insert into quantities values (?,?,?,?)',('A','2024-01-01',json.dumps({'id':'A','date':'2024-01-01','balance':8,'sourceRefs':['raw']}),'base'))
    out=tmp_path/'report.csv'; receipt=export(db,out,code='A')
    assert receipt['rows']==2 and 'quantity' in out.read_text(encoding='utf-8-sig') and 'raw' in out.read_text(encoding='utf-8-sig')
    assert out.with_suffix('.csv.receipt.json').exists()

def test_rejects_overlap_with_previously_committed_import(tmp_path,monkeypatch):
    db,imports=setup(tmp_path,monkeypatch); folder=bundle(imports); store.sync(db,imports)
    import shutil
    shutil.rmtree(imports)
    other=imports/'A'/'2024-01-02--2024-01-03'; other.mkdir(parents=True)
    b=json.loads((folder/'bundle.json').read_bytes()) if folder.exists() else {'schemaVersion':1,'catalog':{'id':'A','code':'A','issuer':'I'},'start':'2024-01-02','end':'2024-01-03','observations':[],'quantities':[],'sourceRows':[],'calendar':{},'closedCalendar':{}}
    raw=json.dumps(b).encode(); (other/'bundle.json').write_bytes(raw)
    (other/'receipt.json').write_text(json.dumps({'status':'complete','code':'A','start':b['start'],'end':b['end'],'bundleSha256':digest(raw),'rawEvidence':{}}))
    with pytest.raises(ValueError): store.sync(db,imports)

def test_canonical_baseline_counts():
    db=store.ROOT/'data/store/observatory.sqlite'
    if not db.exists(): pytest.skip('canonical baseline database not staged')
    manifest=json.loads((store.BASE/'manifest.json').read_bytes())
    baseline={c['code'] for c in manifest['catalog'] if c.get('kind')!='curve'}
    assert len(baseline)==435
    with sqlite3.connect(db) as conn:
        committed={json.loads(raw)['catalog']['code'] for raw, in conn.execute(
            "select content from imports where path like '%/bundle.json'")}
        actual={code for code, in conn.execute("select code from catalog where kind is null or kind!='curve'")}
        assert actual==baseline | committed
        assert conn.execute("select count(*) from catalog where kind='curve'").fetchone()[0]==101
        assert conn.execute("select count(*) from observations where kind='trade' and origin='base'").fetchone()[0]==694858


def test_dm_reconciliation_keeps_provider_multiplicity_and_channel():
    old={'id':'A','date':'2024-01-02','kind':'trade','basis':'DM 来源记录 · 净价','price':100.5,
         'source':{'时点':'2024-01-02 10:01:00','源':'中诚'}}
    counts=store.baseline_trade_counts([old,old])
    new={**old,'source':{**old['source'],'file':'new-evidence.json'}}
    assert store.already_recorded_dm(new,counts)
    assert store.already_recorded_dm(new,counts)
    assert not store.already_recorded_dm(new,counts)
    counts=store.baseline_trade_counts([old])
    assert not store.already_recorded_dm({**new,'source':{**new['source'],'源':'平安'}},counts)

def test_excel_has_separate_flat_tables(tmp_path,monkeypatch):
    from workflow.export_data import export
    from openpyxl import load_workbook
    db,imports=setup(tmp_path,monkeypatch); store.sync(db,imports)
    output=tmp_path/'data.xlsx'; export(db,output,code='A')
    book=load_workbook(output,read_only=True)
    assert book.sheetnames==['逐笔成交','估值','每日成交','存量']
    rows=list(book['估值'].values)
    assert 'price' in rows[0] and 'source_refs' in rows[0] and rows[1][rows[0].index('price')]==1
    assert output.with_suffix('.xlsx.receipt.json').exists()

def test_export_cannot_overwrite_database(tmp_path,monkeypatch):
    from workflow.export_data import export
    db,imports=setup(tmp_path,monkeypatch); store.sync(db,imports)
    with pytest.raises(ValueError): export(db,db)
