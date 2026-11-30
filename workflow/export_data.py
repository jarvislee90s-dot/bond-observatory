import argparse, csv, datetime, hashlib, json, os, sqlite3, tempfile
from pathlib import Path
from workflow import store

HEADERS=['record_type','code','date','price','yield_pct','yield_basis','tenor_years','ytm_pct','yte_pct','volume','amount','balance','market','basis','status','source_refs','source','raw_values','origin','original_record']
TYPES=[('trade','逐笔成交'),('valuation','估值'),('dailySummary','每日成交'),('quantity','存量')]

def _encode(value):
    return '' if value is None else json.dumps(value,ensure_ascii=False,separators=(',',':'))

def _flatten(kind, code, date, payload, origin):
    obj=json.loads(payload); yields=obj.get('yields') or []
    def y(basis):
        return next((item.get('yieldPct') for item in yields if item.get('yieldBasis')==basis and item.get('yieldPct') is not None),None)
    return [kind,code,date,obj.get('price'),obj.get('yieldPct'),obj.get('yieldBasis'),obj.get('tenorYears',obj.get('tenor')),y('YTM'),y('YTE'),obj.get('volume'),obj.get('amount'),obj.get('balance'),obj.get('market'),obj.get('basis'),obj.get('status'),_encode(obj.get('sourceRefs')),_encode(obj.get('source')),_encode(obj.get('rawValues')),origin,payload]

def export(db_path, output, code=None, start=None, end=None):
    for value in (start,end):
        if value: datetime.date.fromisoformat(value)
    if start and end and start>end: raise ValueError('start after end')
    db_path=Path(db_path).resolve(); out=Path(output).resolve()
    if out.suffix.lower() not in ('.csv','.xlsx'): raise ValueError('output must be CSV or Excel')
    if out==db_path or out.is_relative_to((store.ROOT/'data').resolve()): raise ValueError('output cannot replace data files')
    store.verify_base(db_path); out.parent.mkdir(parents=True,exist_ok=True)
    filters=[]; args=[]
    for field,val,op in [('code',code,'='),('date',start,'>='),('date',end,'<=')]:
        if val: filters.append(f'{field} {op} ?'); args.append(val)
    where=(' AND '+' AND '.join(filters)) if filters else ''
    counts={kind:0 for kind,_ in TYPES}
    def records(db, kind):
        if kind=='quantity':
            query='SELECT code,date,payload,origin FROM quantities WHERE 1=1'+where+' ORDER BY code,date'; params=args
        else:
            query='SELECT code,date,payload,origin FROM observations WHERE kind=?'+where+' ORDER BY code,date'; params=[kind,*args]
        for code_,date,payload,origin in db.execute(query,params): yield _flatten(kind,code_,date,payload,origin)
    fd,temp=tempfile.mkstemp(prefix='.export-',suffix=out.suffix,dir=out.parent); os.close(fd); tmp=Path(temp)
    try:
        with sqlite3.connect(db_path) as db:
            if out.suffix.lower()=='.csv':
                with tmp.open('w',encoding='utf-8-sig',newline='') as f:
                    w=csv.writer(f); w.writerow(HEADERS)
                    for kind,_ in TYPES:
                        for row in records(db,kind): w.writerow(row); counts[kind]+=1
            else:
                from openpyxl import Workbook
                from openpyxl.cell import WriteOnlyCell
                wb=Workbook(write_only=True)
                for kind,title in TYPES:
                    ws=wb.create_sheet(title); ws.freeze_panes='C2'; ws.append(HEADERS)
                    for row in records(db,kind):
                        if counts[kind]>=1048575: raise ValueError(f'{title} 超过 Excel 行数上限，请使用 CSV')
                        cells=[]
                        for value in row:
                            if isinstance(value,str) and len(value)>32767: raise ValueError('记录超过 Excel 单元格长度上限，请使用 CSV')
                            cell=WriteOnlyCell(ws,value=value)
                            if isinstance(value,str): cell.data_type='s'
                            cells.append(cell)
                        ws.append(cells); counts[kind]+=1
                wb.save(tmp)
        h=hashlib.sha256()
        with tmp.open('rb') as f:
            for chunk in iter(lambda:f.read(1024*1024),b''): h.update(chunk)
        receipt={'file':out.name,'sha256':h.hexdigest(),'rows':sum(counts.values()),'rowsByType':counts,'code':code,'start':start,'end':end,'baseSha256':store._hash((store.BASE/'manifest.json').read_bytes())}
        os.replace(tmp,out)
        receipt_path=out.with_suffix(out.suffix+'.receipt.json')
        fd,receipt_tmp=tempfile.mkstemp(prefix='.receipt-',suffix='.json',dir=out.parent)
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as f: json.dump(receipt,f,ensure_ascii=False,indent=2)
            os.replace(receipt_tmp,receipt_path)
        finally:
            if os.path.exists(receipt_tmp): os.unlink(receipt_tmp)
        return receipt
    finally:
        if tmp.exists(): tmp.unlink()

def main():
    p=argparse.ArgumentParser(); p.add_argument('--db',type=Path,default=store.ROOT/'data/store/observatory.sqlite'); p.add_argument('--code'); p.add_argument('--start'); p.add_argument('--end'); p.add_argument('--format',choices=['csv','xlsx'],default='xlsx'); p.add_argument('--output',type=Path); a=p.parse_args()
    out=a.output or store.ROOT/'output'/'按需导出'/('observations-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'.'+a.format)
    print(json.dumps(export(a.db,out,a.code,a.start,a.end),ensure_ascii=False))
if __name__=='__main__': main()

