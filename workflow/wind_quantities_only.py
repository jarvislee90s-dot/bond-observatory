"""Collect Wind daily liquidity and outstanding balances without valuation fields."""
import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

from .vendor.wind_excel_fetch.excel import excel_date_serial
from .wind_source import WindSession, classify, needs_text, trading_days
from .import_bond import dates, known_catalog, write
from .store import _validate_bundle

ROOT=Path(__file__).resolve().parents[1]
STAGING=ROOT/'.work/nov11-wind-quantities'
FIELDS={'volume_face10000':('b_dq_volume',10000),'avg_price1':('b_dq_avgprice',1),
        'historical_outstanding':('b_info_outstandingbalance',None)}
CONTROLS=[('232680045.IB','2026-10-30','volume_face10000',332000),
          ('232680045.IB','2026-10-30','avg_price1',100.122),
          ('148438.SZ','2025-02-11','historical_outstanding',15.0)]


def fetch(session, requests):
    backend=session.backend
    sheet=backend.wb.Worksheets(1)
    sheet.UsedRange.Clear()
    n=len(requests)
    if not n:
        return []
    sheet.Range(f'A2:A{n+1}').NumberFormat='@'
    sheet.Range(f'A2:B{n+1}').Value2=tuple((code,excel_date_serial(date.fromisoformat(day))) for code,day,_ in requests)
    formulas=[]
    for i,(_,_,metric) in enumerate(requests,2):
        function,arg=FIELDS[metric]
        formulas.append((f'={function}(A{i},B{i}'+(f',{arg}' if arg is not None else '')+')',))
    area=sheet.Range(f'C2:C{n+1}')
    area.Formula=tuple(formulas)
    area.Calculate()
    deadline=time.monotonic()+180
    previous=None
    stable=None
    while time.monotonic()<deadline:
        backend.pythoncom.PumpWaitingMessages()
        try:
            values=area.Value2
            state=backend.app.CalculationState
        except Exception as exc:
            if getattr(exc,'hresult',None)!=-2147418111: raise
            time.sleep(.2)
            continue
        if n==1 and not isinstance(values,tuple): values=((values,),)
        snapshot=repr(values)
        waiting=any(any(token in str(row[0]).lower() for token in ('fetching','加载','计算中')) for row in values)
        if not waiting and snapshot==previous and state==0:
            stable=stable or time.monotonic()
            if time.monotonic()-stable>=3: break
        else:
            stable=None
        previous=snapshot
        time.sleep(.1)
    else:
        raise RuntimeError('Wind formulas did not complete')
    output=[]
    for i,(code,day,metric) in enumerate(requests):
        value=values[i][0]
        display=str(sheet.Cells(i+2,3).Text) if needs_text(value) else ''
        status=classify(value,display,metric,False)
        if status not in ('valid_positive','zero_unconfirmed','empty'):
            raise RuntimeError(f'Wind field returned {status}: {code} {day} {metric}')
        output.append(dict(code=code,date=day,metric=metric,value=value,display=display,status=status))
    return output


def control(session):
    rows=fetch(session,[(code,day,field) for code,day,field,_ in CONTROLS])
    for row,(_,_,_,expected) in zip(rows,CONTROLS):
        if row['status']!='valid_positive' or abs(row['value']-expected)>max(.01,abs(expected)*1e-8):
            raise RuntimeError(f'Wind control failed: {row["code"]} {row["metric"]}')
    return rows


def collect_one(session,code,start,end,*,stage=STAGING,catalog_item=None):
    dates(start,end)
    market=code.rsplit('.',1)[-1]
    if market not in ('IB','SH','SZ'): raise ValueError('unsupported market')
    final=Path(stage)/code/f'{start}--{end}'
    if final.exists():
        files={p.relative_to(final).as_posix():p.read_bytes() for p in final.rglob('*') if p.is_file()}
        _validate_bundle(files,code,f'{start}--{end}')
        return {'code':code,'skipped':True}
    item=catalog_item
    if item is None:
        item=next((item for item in known_catalog(ROOT/'data') if item['id']==code),None)
    if item is None:
        candidates=[]
        for source_dir in ('nov11-local-imports','nov11-dm-imports'):
            candidates.extend(sorted((ROOT/'.work'/source_dir/code).glob('*/bundle.json')))
        if not candidates: raise ValueError(f'missing verified catalog for {code}')
        folder=candidates[0].parent
        files={p.relative_to(folder).as_posix():p.read_bytes() for p in folder.rglob('*') if p.is_file()}
        item=_validate_bundle(files,code,folder.name)['catalog']
    days=trading_days(market,start,end)
    fields=list(FIELDS) if market=='IB' else ['historical_outstanding']
    before=control(session)
    carry=item.get('interestStart')
    requests=[(code,day,field) for day in days if not carry or day>=carry for field in fields]
    rows=[]
    for index in range(0,len(requests),1200):
        rows.extend(fetch(session,requests[index:index+1200]))
    after=control(session)
    return save_batch(final,item,start,end,days,fields,rows,before,after)


def save_batch(final,item,start,end,days,fields,rows,before,after,reused=None):
    item = {key:value for key,value in item.items() if key!='sourceRefs'}
    code=item['id']
    market=code.rsplit('.',1)[-1]
    final.parent.mkdir(parents=True,exist_ok=True)
    tmp=Path(tempfile.mkdtemp(prefix='.pending-',dir=final.parent))
    evidence=tmp/'evidence/wind'
    evidence.mkdir(parents=True)
    source=evidence/'quantities.json'
    write(source,{'code':code,'start':start,'end':end,'fields':fields,'before':before,'rows':rows,
                  'after':after, **({'reusedSnapshotCells':reused} if reused else {})})
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    prefix=f'data/imports/{code}/{start}--{end}/evidence/wind/quantities.json'
    grouped=defaultdict(dict)
    for index,row in enumerate(rows,1):
        if row['status']!='valid_positive': continue
        grouped[row['date']][row['metric']] = (row['value'],{'file':prefix,'sha256':digest,'row':index,'字段':row['metric'],'值':row['value']})
    observations=[]
    quantities=[]
    for day,cells in sorted(grouped.items()):
        if 'avg_price1' in cells:
            value,ref=cells['avg_price1']
            observations.append({'id':code,'date':day,'kind':'dailySummary','basis':'Wind 日成交均价','price':value,'source':ref})
        item_day={'id':code,'date':day,'market':market,'sourceRefs':[]}
        for key,field,scale in [('volume_face10000','face',1),('historical_outstanding','balance',10000)]:
            if key in cells:
                value,ref=cells[key]
                item_day[field]=value*scale
                item_day['sourceRefs'].append(ref)
        if item_day['sourceRefs']: quantities.append(item_day)
    lo,hi=date.fromisoformat(start),date.fromisoformat(end)
    closed=sorted({(lo+timedelta(days=i)).isoformat() for i in range((hi-lo).days+1)}-set(days))
    write(tmp/'bundle.json',{'schemaVersion':1,'catalog':item,'start':start,'end':end,'observations':observations,
                            'quantities':quantities,'sourceRows':[],'calendar':{market:days},'closedCalendar':{market:closed}})
    bundle_hash=hashlib.sha256((tmp/'bundle.json').read_bytes()).hexdigest()
    receipt={'status':'complete','code':code,'start':start,'end':end,'bundleSha256':bundle_hash,
             'rawEvidence':{'wind/quantities.json':digest},'windFieldStatus':dict(Counter(row['status'] for row in rows)),
             'observations':dict(Counter(row['kind'] for row in observations)),'quantityDays':len(quantities),'source':'Wind liquidity'}
    write(tmp/'receipt.json',receipt)
    os.rename(tmp,final)
    return receipt


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('code')
    parser.add_argument('--start',required=True)
    parser.add_argument('--end',required=True)
    args=parser.parse_args()
    with WindSession() as session:
        print(json.dumps(collect_one(session,args.code,args.start,args.end),ensure_ascii=False))


if __name__=='__main__':main()
