import gzip, hashlib, json, sqlite3
from collections import Counter
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'data' / 'base'
def _hash(data): return hashlib.sha256(data).hexdigest()
def _json(data): return json.dumps(data, ensure_ascii=False, separators=(',', ':'))

def _manifest():
    raw=(BASE/'manifest.json').read_bytes(); m=json.loads(raw)
    for e in m['shards']:
        p=PurePosixPath(e['path'])
        if p.is_absolute() or '..' in p.parts or p.parts[0]!='data': raise ValueError('invalid shard path')
        content=gzip.decompress((BASE/'pages'/(str(p)+'.gz')).read_bytes())
        if _hash(content)!=e['sha256']: raise ValueError('base shard hash mismatch')
    return raw,m

def verify_base(db_path):
    path=Path(db_path)
    if not path.is_file(): raise ValueError('database missing')
    raw,_=_manifest()
    with sqlite3.connect(path) as db:
        try:
            row=db.execute("SELECT value FROM metadata WHERE key='base_sha256'").fetchone()
            if not row or row[0]!=_hash(raw) or db.execute('PRAGMA quick_check').fetchone()[0]!='ok': raise ValueError('base identity mismatch')
            counts=json.loads(db.execute("SELECT value FROM metadata WHERE key='base_counts'").fetchone()[0])
            for kind,count in counts.items():
                if db.execute('SELECT count(*) FROM observations WHERE origin=? AND kind=?',('base',kind)).fetchone()[0]!=count: raise ValueError('baseline row count mismatch')
        except sqlite3.DatabaseError as exc: raise ValueError('invalid database') from exc
    return True

def _validate_bundle(files, code, interval):
    try:
        raw=files['bundle.json']; receipt=json.loads(files['receipt.json']); b=json.loads(raw); c=b['catalog']
        if receipt.get('status')!='complete' or receipt.get('bundleSha256')!=_hash(raw) or receipt.get('code')!=code or receipt.get('start')!=b['start'] or receipt.get('end')!=b['end'] or b['schemaVersion']!=1 or c['id']!=code or c['code']!=code or interval!=b['start']+'--'+b['end'] or b['start']>b['end']: raise ValueError('invalid bundle or receipt')
        evidence={k[9:]:_hash(v) for k,v in files.items() if k.startswith('evidence/')}
        if evidence!=receipt['rawEvidence']: raise ValueError('evidence hash mismatch')
        prefix=f'data/imports/{code}/{interval}/evidence/'
        def refs(value):
            if isinstance(value,dict):
                if value.get('file'):
                    name=value['file']
                    if not name.startswith(prefix) or evidence.get(name[len(prefix):])!=value.get('sha256'): raise ValueError('source reference mismatch')
                for v in value.values(): refs(v)
            elif isinstance(value,list):
                for v in value: refs(v)
        refs(b)
        for field in ('observations','quantities','sourceRows'):
            for r in b[field]:
                if field=='sourceRows' and r.get('id') and r.get('代码') and r['id']!=r['代码']: raise ValueError(f'来源行标识冲突: id={r["id"]} 代码={r["代码"]}')
                if r.get('id')!=code or not b['start']<=r.get('date','')<=b['end']: raise ValueError('invalid import row')
        for field in ('calendar','closedCalendar'):
            for dates in b[field].values():
                if any(not b['start']<=d<=b['end'] for d in dates): raise ValueError('invalid calendar')
        return b
    except (KeyError,TypeError,json.JSONDecodeError) as exc: raise ValueError('invalid bundle') from exc

def _fill(target, incoming):
    for key,value in incoming.items():
        if key not in target or target[key] is None or target[key]==[] or target[key]=={}:
            if value is not None and value!=[] and value!={}: target[key]=value
        elif key=='sourceRefs' and isinstance(target[key],list) and isinstance(value,list): target[key].extend(v for v in value if v not in target[key])
        elif isinstance(target[key],dict) and isinstance(value,dict): _fill(target[key],value)


def dm_trade_key(row):
    """Match provider records across complete pulls while preserving multiplicity."""
    if row.get('kind') != 'trade' or not row.get('basis','').startswith('DM'):
        return None
    source=row.get('source') or {}
    stamp,channel=source.get('时点'),source.get('源')
    if not stamp or not channel:
        return None
    price=source.get('原净价')
    if price is None:
        price=row.get('price')
    if price is not None:
        quote=('price',price)
    else:
        quote=('yield',source.get('来源YTM'),source.get('来源YTE'))
    return row['id'],row['date'],stamp,channel,quote


def baseline_trade_counts(rows):
    return Counter(key for row in rows if (key:=dm_trade_key(row)) is not None)


def already_recorded_dm(row, counts):
    key=dm_trade_key(row)
    if key is not None and counts[key]>0:
        counts[key]-=1
        return True
    return False

def sync(db_path, imports_dir):
    db_path,imports_dir=Path(db_path),Path(imports_dir); db_path.parent.mkdir(parents=True,exist_ok=True)
    manifest_raw,manifest=_manifest()
    bundle_paths=set(imports_dir.glob('*/*/bundle.json')); receipt_paths=set(imports_dir.glob('*/*/receipt.json'))
    if {p.parent for p in bundle_paths}!={p.parent for p in receipt_paths}: raise ValueError('missing bundle or receipt')
    with sqlite3.connect(db_path) as db:
        db.executescript('''CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS catalog(id TEXT PRIMARY KEY,code TEXT,kind TEXT,payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS observations(code TEXT,date TEXT,kind TEXT,payload TEXT NOT NULL,origin TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS quantities(code TEXT,date TEXT,payload TEXT NOT NULL,origin TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS source_rows(payload TEXT NOT NULL,origin TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS imports(path TEXT PRIMARY KEY,content BLOB NOT NULL,sha256 TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS observations_key ON observations(code,date,kind,origin);
CREATE INDEX IF NOT EXISTS quantities_key ON quantities(code,date,origin);''')
        db.execute('BEGIN IMMEDIATE')
        base=db.execute("SELECT value FROM metadata WHERE key='base_sha256'").fetchone()
        if base and base[0]!=_hash(manifest_raw): raise ValueError('base identity mismatch')
        if not base:
            db.executemany('INSERT INTO catalog VALUES (?,?,?,?)',((c['id'],c.get('code'),c.get('kind'),_json(c)) for c in manifest['catalog']))
            for e in manifest['shards']:
                d=json.loads(gzip.decompress((BASE/'pages'/(e['path']+'.gz')).read_bytes()))
                db.executemany('INSERT INTO observations VALUES (?,?,?,?,?)',((r.get('id'),r.get('date'),r.get('kind'),_json(r),'base') for r in d.get('observations',[])))
                db.executemany('INSERT INTO quantities VALUES (?,?,?,?)',((r.get('id'),r.get('date'),_json(r),'base') for r in d.get('quantities',[])))
                db.executemany('INSERT INTO source_rows VALUES (?,?)',((_json(r),'base') for r in d.get('sourceRows',[])))
            db.execute('CREATE INDEX IF NOT EXISTS observation_lookup ON observations(code,date,kind)'); db.execute('CREATE INDEX IF NOT EXISTS quantity_lookup ON quantities(code,date)')
            counts=dict(db.execute("SELECT kind,count(*) FROM observations WHERE origin='base' GROUP BY kind"))
            db.executemany('INSERT INTO metadata VALUES (?,?)',[('base_sha256',_hash(manifest_raw)),('base_counts',_json(counts))])
        committed=[]
        for key, in db.execute("SELECT key FROM metadata WHERE key LIKE 'import/%'"):
            _,old_code,old_interval=key.split('/',2); lo,hi=old_interval.split('--',1); committed.append((old_code,lo,hi,old_interval))
        for f in sorted(bundle_paths):
            code=f.parent.parent.name; interval=f.parent.name
            files={p.relative_to(f.parent).as_posix():p.read_bytes() for p in f.parent.rglob('*') if p.is_file()}
            b=_validate_bundle(files,code,interval)
            if any(code==oc and interval!=oi and b['start']<=hi and lo<=b['end'] for oc,lo,hi,oi in committed): raise ValueError('overlapping imports')
            prefix=f'{code}/{interval}'; origin='import/'+prefix
            old=db.execute('SELECT value FROM metadata WHERE key=?',(origin,)).fetchone()
            if old:
                existing={path[len(prefix)+1:]:(data,sha) for path,data,sha in db.execute('SELECT path,content,sha256 FROM imports WHERE path LIKE ?', (prefix+'/%',))}
                if set(existing)!=set(files) or any(existing[k][1]!=_hash(v) or _hash(existing[k][0])!=existing[k][1] for k,v in files.items()): raise ValueError('committed import changed')
                continue
            existing=db.execute('SELECT payload FROM catalog WHERE id=?',(code,)).fetchone()
            if existing and json.loads(existing[0]).get('issuer')!=b['catalog'].get('issuer'): raise ValueError('catalog issuer mismatch')
            if not existing: db.execute('INSERT INTO catalog VALUES (?,?,?,?)',(code,code,None,_json(b['catalog'])))
            elif b.get('tradeMerge')=='provider_count':
                terms=json.loads(existing[0])
                _fill(terms,b['catalog'])
                db.execute('UPDATE catalog SET payload=? WHERE id=?',(_json(terms),code))
            for name,data in files.items(): db.execute('INSERT INTO imports VALUES (?,?,?)',(prefix+'/'+name,data,_hash(data)))
            trade_counts=None
            if b.get('tradeMerge')=='provider_count':
                trade_counts=baseline_trade_counts(json.loads(payload) for payload, in db.execute(
                    "SELECT payload FROM observations WHERE code=? AND date BETWEEN ? AND ? AND kind='trade' AND origin='base'",
                    (code,b['start'],b['end'])))
            for field in ('observations','quantities','sourceRows'):
                table={'observations':'observations','quantities':'quantities','sourceRows':'source_rows'}[field]
                for row in b[field]:
                    if row.get('status')=='no_return': continue
                    if field=='sourceRows': db.execute('INSERT INTO source_rows VALUES (?,?)',(_json(row),origin)); continue
                    if field=='observations' and row.get('kind')=='trade' and trade_counts is not None and dm_trade_key(row) is not None:
                        if not already_recorded_dm(row,trade_counts):
                            db.execute('INSERT INTO observations VALUES (?,?,?,?,?)',(code,row['date'],'trade',_json(row),origin))
                        continue
                    query='SELECT rowid,payload FROM '+table+' WHERE code=? AND date=? AND origin=\'base\''; args=[code,row['date']]
                    if field=='observations': query+=' AND kind=?'; args.append(row.get('kind'))
                    base_row=db.execute(query+' LIMIT 1',args).fetchone()
                    if base_row:
                        if field=='quantities' or row.get('kind')=='valuation':
                            merged=json.loads(base_row[1]); _fill(merged,row); db.execute('UPDATE '+table+' SET payload=? WHERE rowid=?',(_json(merged),base_row[0]))
                    elif field=='observations': db.execute('INSERT INTO observations VALUES (?,?,?,?,?)',(code,row['date'],row.get('kind'),_json(row),origin))
                    else: db.execute('INSERT INTO quantities VALUES (?,?,?,?)',(code,row['date'],_json(row),origin))
            db.execute('INSERT INTO metadata VALUES (?,?)',(origin,_hash(files['bundle.json'])))
            committed.append((code,b['start'],b['end'],interval))
        return {'catalog':db.execute("SELECT count(*) FROM catalog WHERE kind IS NULL OR kind!='curve'").fetchone()[0], 'curves':db.execute("SELECT count(*) FROM catalog WHERE kind='curve'").fetchone()[0], 'trades':db.execute("SELECT count(*) FROM observations WHERE kind='trade' AND origin='base'").fetchone()[0], 'imports':db.execute("SELECT count(*) FROM metadata WHERE key LIKE 'import/%'").fetchone()[0]}

def materialize_imports(db_path,destination):
    verify_base(db_path); dest=Path(destination)
    with sqlite3.connect(db_path) as db: rows=db.execute('SELECT path,content,sha256 FROM imports').fetchall()
    groups={}
    for name,data,sha in rows:
        p=PurePosixPath(name)
        if p.is_absolute() or '..' in p.parts or len(p.parts)<3 or _hash(data)!=sha: raise ValueError('corrupt import asset')
        groups.setdefault((p.parts[0],p.parts[1]),{})['/'.join(p.parts[2:])]=data
    for (code,interval),files in groups.items(): _validate_bundle(files,code,interval)
    for name,data,_ in rows:
        path=dest/name; path.parent.mkdir(parents=True,exist_ok=True)
        if path.exists() and path.read_bytes()!=data: raise ValueError('destination conflict')
        path.write_bytes(data)
    return len(groups)
