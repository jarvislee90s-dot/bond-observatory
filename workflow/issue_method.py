import json, time
from pathlib import Path
from datetime import datetime
CONTROLS = {'148610.SZ':'公募','254697.SH':'私募'}
def normalize_issue_method(v):
    return v.strip() if isinstance(v,str) and v.strip() in ('公募','私募') else None
def load_issue_methods(path):
    data=json.loads(Path(path).read_text(encoding='utf-8-sig'))
    return {r['code']:r['standard'] for r in data['records'] if r.get('standard') in ('公募','私募')}
def collect_issue_methods(session,codes,previous=None):
    previous=previous or {}; codes=list(dict.fromkeys(codes)); all_codes=list(CONTROLS)+codes
    b=session.backend; sh=b.wb.Worksheets(1); sh.UsedRange.Clear(); last=len(all_codes)+1
    sh.Range(f'A2:A{last}').NumberFormat='@'; sh.Range(f'A2:A{last}').Value2=tuple((c,) for c in all_codes)
    area=sh.Range(f'B2:B{last}'); area.Formula=tuple((f'=b_issue_issuemethod(A{i})',) for i in range(2,last+1)); area.Calculate()
    deadline=time.monotonic()+180; old=stable=None
    while time.monotonic()<deadline:
        b.pythoncom.PumpWaitingMessages()
        try: values=area.Value2; state=b.app.CalculationState
        except Exception as exc:
            if getattr(exc,'hresult',None)!=-2147418111: raise
            time.sleep(.2); continue
        snapshot=repr(values)
        if snapshot==old and state==0 and not any(x in snapshot.lower() for x in ('fetching','加载','计算中')):
            stable=stable or time.monotonic()
            if time.monotonic()-stable>=3: break
        else: stable=None
        old=snapshot; time.sleep(.2)
    else: raise RuntimeError('Wind 发行方式取数超时')
    if [normalize_issue_method(row[0]) for row in values[:2]] != list(CONTROLS.values()): raise RuntimeError('Wind 发行方式正控失败')
    timestamp=datetime.now().astimezone().isoformat(); records=[]
    for code,row in zip(codes,values[2:],strict=True):
        raw=row[0]; standard=normalize_issue_method(raw); reused=not standard and previous.get(code) in ('公募','私募')
        if reused: standard=previous[code]
        records.append(dict(code=code,raw=raw,standard=standard,timestamp=timestamp,reuse_basis='已核历史值' if reused else None,unmatched_reason='Wind 返回未识别或缺失' if not normalize_issue_method(raw) else None))
    return dict(field='b_issue_issuemethod',controls=CONTROLS,timestamp=timestamp,records=records)
