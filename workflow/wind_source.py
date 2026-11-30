import hashlib
import json
import os
import sys
import tempfile
from contextlib import nullcontext
from datetime import date
from pathlib import Path

CALENDAR_SHA256 = 'f9f9dd944ee4c31f5e5074f2a19b2137f5f69961910a688db44894a9992cd5d3'
CALENDAR = Path(__file__).parent / 'resources/calendar.json'
OPTIONS = {'IB': 'NIB', 'SH': 'SSE', 'SZ': 'SZSE'}

def frozen_market(market):
    raw = CALENDAR.read_bytes()
    if hashlib.sha256(raw).hexdigest() != CALENDAR_SHA256:
        raise ValueError('frozen calendar hash mismatch')
    data = json.loads(raw.decode('utf-8-sig'))
    return next(m['dates'] for m in data['markets'] if m['marketScope'] == market)

def request_calendar(w, market, start, end):
    response = w.tdays(start, end, 'TradingCalendar=' + OPTIONS[market])
    if response.ErrorCode != 0 or not response.Data or len(response.Data)!=1:
        raise RuntimeError('WindPy calendar request failed')
    days = [d.date().isoformat() if hasattr(d, 'date') else d.isoformat() for d in response.Data[0]]
    if days != sorted(set(days)) or any(not start <= d <= end for d in days):
        raise RuntimeError('invalid WindPy calendar response')
    return days

def trading_days(market, start, end):
    if market not in OPTIONS: raise ValueError('unsupported market')
    try: lo, hi = date.fromisoformat(start), date.fromisoformat(end)
    except (TypeError, ValueError) as exc: raise ValueError('dates must be canonical ISO') from exc
    if lo.isoformat() != start or hi.isoformat() != end or lo > hi: raise ValueError('dates must be canonical ISO and ordered')
    frozen = frozen_market(market)
    if start >= '2019-01-01' and end <= '2026-10-31':
        return [d for d in frozen if start <= d <= end]
    install = Path(os.environ.get('WINDPY_DIR',r'D:/Program Files (x86)/Wind/x64')).resolve()
    use_local_install = (install/'WindPy.py').is_file()
    try:
        dll_path = os.add_dll_directory(str(install)) if os.name=='nt' and use_local_install else nullcontext()
        sandbox = tempfile.TemporaryDirectory(prefix='bond-windpy-') if use_local_install else nullcontext()
        with dll_path, sandbox as temp:
            paths = []
            if temp:
                # The installed WindPy reads WindPy.pth from the first site-packages entry.
                stub = Path(temp)/'site-packages'
                stub.mkdir()
                (stub/'WindPy.pth').write_text(str(install)+'\n',encoding='utf-8')
                paths = [str(stub),str(install)]
                sys.path[:0] = paths
            try:
                from WindPy import w
                if w.start().ErrorCode != 0:
                    raise RuntimeError('WindPy start failed')
                control = request_calendar(w,market,'2026-01-02','2026-01-05')
                if control != [d for d in frozen if '2026-01-02'<=d<='2026-01-05']:
                    raise RuntimeError('WindPy market calendar control failed')
                return request_calendar(w,market,start,end)
            finally:
                for path in paths:
                    sys.path.remove(path)
    except ImportError as exc: raise RuntimeError('outside frozen calendar; trusted WindPy calendar required') from exc

import math, time
from datetime import datetime
from .vendor.wind_excel_fetch.excel import ExcelBackend, excel_date_serial
METRICS = [('net_price','b_anal_net_cnbd',1),('yield_ytm4','b_anal_yield_cnbd',4),('yield_yte3','b_anal_yield_cnbd',3),('volume_face10000','b_dq_volume',10000),('amount1','b_dq_amount',1),('avg_price1','b_dq_avgprice',1),('historical_outstanding','b_info_outstandingbalance',None)]

EXCEL_ERRORS = {0x800a07d0, 0x800a07d7, 0x800a07df, 0x800a07e2, 0x800a07e7, 0x800a07ec, 0x800a07f4, 0x800a07fa, 2146826281, 2146826288, 2146826259, 2146826252, 2146826273, 2146826246, 2146826255}
REGISTRY_SHA = 'a8bf50f307435e37466ff789a718184241b3f352076901fd7ec879dd57d5d01e'
REGISTRY_NAMES = ['net_price','yield_ytm','yield_yte','volume_face','amount','avg_price','historical_outstanding']

def needs_text(v):
    return v is None or isinstance(v, bool) or not isinstance(v,(int,float)) or v < 0 or (isinstance(v,int) and (v & 0xffffffff) in EXCEL_ERRORS)

def classify(value, display, metric, timeout):
    if display.startswith('#') and not set(display) == {'#'}: return 'excel_error'
    if isinstance(value, int) and not isinstance(value, bool) and (value & 0xffffffff) in EXCEL_ERRORS: return 'excel_error'
    if any(x in str(value).lower() or x in display.lower() for x in ('fetching','加载','计算中')): return 'waiting_timeout' if timeout else 'waiting'
    if timeout: return 'timeout'
    if value is None: return 'empty'
    if isinstance(value, bool) or not isinstance(value, (int,float)) or not math.isfinite(value): return 'unexpected_type'
    if value == 0: return 'zero_unconfirmed'
    if value < 0: return 'negative_unconfirmed'
    return 'valid_positive'

class WindSession:
    def __enter__(self):
        self.backend = ExcelBackend('.', ['232680045.IB'], timeout=30, retries=0, stable_seconds=3)
        return self
    def __exit__(self, *args): self.backend.close()
    def fetch_sparse(self, requests, timeout=240, *, scope=None):
        """Request exactly one registered valuation field per row."""
        if any(r['date'] not in trading_days(r['code'].rsplit('.', 1)[-1], r['date'], r['date']) for r in requests): raise ValueError('request is not a trading day')
        fields={name:(fun,arg) for name,fun,arg in METRICS[:3]}
        if not requests or any(r['metric'] not in fields for r in requests): raise ValueError('invalid sparse requests')
        b=self.backend; sheet=b.wb.Worksheets(1); sheet.UsedRange.Clear(); n=len(requests)
        sheet.Range(f'A2:A{n+1}').NumberFormat='@'
        sheet.Range(f'A2:B{n+1}').Value2=tuple((r['code'],excel_date_serial(date.fromisoformat(r['date']))) for r in requests)
        formulas=tuple((f'={fields[r["metric"]][0]}(A{i},B{i},{fields[r["metric"]][1]})',) for i,r in enumerate(requests,2))
        rng=sheet.Range(f'C2:C{n+1}'); rng.Formula=formulas; rng.Calculate()
        start=time.monotonic(); prev=None; stable=None; vals=None; timed_out=True
        while time.monotonic()-start < timeout:
            b.pythoncom.PumpWaitingMessages()
            try: vals=rng.Value2; state=b.app.CalculationState
            except Exception as exc:
                if getattr(exc,'hresult',None)!=-2147418111: raise
                time.sleep(.2); continue
            if n==1 and not isinstance(vals,tuple): vals=((vals,),)
            snapshot=repr(vals); waiting=any(any(x in str(row[0]).lower() for x in ('fetching','加载','计算中')) for row in vals)
            if not waiting and snapshot==prev and state==0:
                stable=stable or time.monotonic()
                if time.monotonic()-stable>=3: timed_out=False; break
            else: stable=None
            prev=snapshot; time.sleep(.1)
        if vals is None: vals=tuple((None,) for _ in requests)
        rows=[]
        for i,r in enumerate(requests):
            v=vals[i][0]; display=str(sheet.Cells(i+2,3).Text) if needs_text(v) else ''
            rows.append(dict(r,value=v,value2_type=type(v).__name__,display=display,status=classify(v,display,r['metric'],timed_out)))
        return {'elapsed_seconds':round(time.monotonic()-start,3),'timeout':timed_out,'complete':not timed_out,'rows':rows}

    def fetch(self, requests, timeout=90, *, control=False, scope=None):
        if not control:
            if not requests or len({code.rsplit('.', 1)[-1] for code, _ in requests}) != 1: raise ValueError('invalid request markets')
            allowed = set(trading_days(requests[0][0].rsplit('.', 1)[-1], min(d for _, d in requests), max(d for _, d in requests)))
            if any(day not in allowed for _, day in requests): raise ValueError('request is not a trading day')
        b=self.backend; sheet=b.wb.Worksheets(1); sheet.UsedRange.Clear(); n=len(requests)
        sheet.Range(f'A2:A{n+1}').NumberFormat='@'
        sheet.Range(f'A2:B{n+1}').Value2=tuple((code,excel_date_serial(date.fromisoformat(day))) for code,day in requests)
        formulas=tuple(tuple(f'={fun}(A{i},B{i}'+(f',{arg}' if arg is not None else '')+')' for _,fun,arg in METRICS) for i in range(2,n+2))
        rng=sheet.Range(f'C2:I{n+1}'); rng.Formula=formulas; rng.Calculate()
        start=time.monotonic(); prev=None; stable=None; vals=tuple(tuple(None for _ in METRICS) for _ in requests); timed_out=True
        while time.monotonic()-start < timeout:
            b.pythoncom.PumpWaitingMessages()
            try:
                vals=rng.Value2
                calculation_state=b.app.CalculationState
            except Exception as exc:
                if getattr(exc, 'hresult', None) != -2147418111: raise
                time.sleep(.2)
                continue
            snapshot=repr(vals); waiting=any(any(x in str(v).lower() for x in ('fetching','加载','计算中')) for row in vals for v in row)
            if not waiting and snapshot==prev and calculation_state==0:
                stable=stable or time.monotonic()
                if time.monotonic()-stable>=3: timed_out=False; break
            else: stable=None
            prev=snapshot; time.sleep(.1)
        rows=[]
        for i,(code,day) in enumerate(requests):
            for j,(metric,fun,arg) in enumerate(METRICS):
                v=vals[i][j]; display=str(sheet.Cells(i+2,j+3).Text) if needs_text(v) else ''
                rows.append(dict(code=code,date=day,metric=metric,value=v,value2_type=type(v).__name__,display=display,status=classify(v,display,metric,timed_out)))
        return {'elapsed_seconds':round(time.monotonic()-start,3),'timeout':timed_out,'complete':not timed_out,'rows':rows}

def wind_term(values, name):
    import re
    from datetime import date
    result = {'referenceDate': None, 'firstExerciseDate': None, 'maturityDate': None,
              'fRaw': None, 'interestStart': None, 'callableFlag': None, 'referenceBasis': None}
    if len(values) != 5:
        return result
    issue, structure, first, maturity, carry = values
    try:
        carry = date.fromisoformat(str(carry)[:10])
        maturity = date.fromisoformat(str(maturity)[:10])
    except (ValueError, TypeError):
        return result
    result['interestStart'] = carry.isoformat()
    perpetual = any(x in (name or '') for x in ('永续', '无固定期限')) or str(structure).strip().endswith('+N')
    valid_issue = isinstance(issue, (int, float)) and not isinstance(issue, bool) and 0 < issue <= 100
    def anniversary(years):
        if not isinstance(years, (int, float)) or years != int(years) or years <= 0 or years > 100:
            return None
        try: return carry.replace(year=carry.year + int(years))
        except ValueError: return carry.replace(year=carry.year + int(years), day=28)
    expected = anniversary(issue) if valid_issue else None
    consistent = (expected is not None and abs((maturity - expected).days) <= 2) or (valid_issue and min(abs((maturity-carry).days - issue*365), abs((maturity-carry).days - issue*365.25)) <= 2)
    if not perpetual and consistent:
        result['maturityDate'] = maturity.isoformat()
    if not perpetual and consistent and isinstance(structure, (int,float)) and not isinstance(structure,bool) and structure == 0 and isinstance(first,(int,float)) and not isinstance(first,bool) and first == 0:
        result.update(referenceDate=maturity.isoformat(), callableFlag=False, referenceBasis='wind_no_option_template')
        return result
    text = str(structure).strip()
    parts = text.split('+')
    if len(parts) < 2 or not all(re.fullmatch(r'\d+', x) for x in parts[:-1]):
        return result
    if parts[-1] == 'N':
        if len(parts) != 2 or not valid_issue or int(parts[0]) > issue: return result
    elif not re.fullmatch(r'\d+', parts[-1]):
        return result
    else:
        if not consistent or not valid_issue or sum(map(int, parts)) != issue: return result
    if not isinstance(first,(int,float)) or isinstance(first,bool) or int(parts[0]) != first:
        return result
    exercise = anniversary(first)
    if exercise is None: return result
    result.update(firstExerciseDate=exercise.isoformat(), referenceDate=exercise.isoformat(),
                  callableFlag=True, referenceBasis='wind_carry_plus_first_years')
    return result



STATIC_FIELDS = ['b_info_term','b_info_eobspecialinstrutions','b_info_execmaturityembedded','b_info_maturitydate','b_info_carrydate']
STATIC_CONTROLS = ['232480007.IB', '102682614.IB']
STATIC_EXPECTED = [[15.0, '10+5', 10.0, '2039-02-05', '2024-02-05'], [3.0, 0.0, 0.0, '2029-07-16', '2026-07-16']]
CONTROLS = [('232680045.IB', '2026-11-02'), ('232680045.IB', '2026-10-30')]
CONTROL_EXPECTED = {('2026-11-02','net_price'):99.7143, ('2026-10-30','volume_face10000'):332000, ('2026-10-30','amount1'):3324050400, ('2026-10-30','avg_price1'):100.122}

def _static(self, code):
    b = self.backend
    sheet = b.wb.Worksheets(1)
    codes = STATIC_CONTROLS + [code]
    sheet.UsedRange.Clear()
    sheet.Range('A2:A4').NumberFormat = '@'
    sheet.Range('A2:A4').Value2 = tuple((c,) for c in codes)
    rng = sheet.Range('B2:F4')
    rng.Formula = tuple(tuple(f'={field}(A{i})' for field in STATIC_FIELDS) for i in range(2, 5))
    rng.Calculate()
    deadline = time.monotonic() + 120
    prev = stable = None
    while time.monotonic() < deadline:
        b.pythoncom.PumpWaitingMessages()
        values = rng.Value2
        snap = repr(values)
        if snap == prev and b.app.CalculationState == 0 and not any(any(k in str(x).lower() for k in ('fetching','加载','计算中')) for row in values for x in row):
            stable = stable or time.monotonic()
            if time.monotonic() - stable >= 3: break
        else: stable = None
        prev = snap
        time.sleep(.15)
    else: raise RuntimeError('static Wind query timed out')
    displays = [[str(sheet.Cells(i,j).Text) for j in range(2,7)] for i in range(2,5)]
    values = [list(row) for row in values]
    return {'fields':STATIC_FIELDS, 'codes':codes, 'matrix':values, 'display':displays, 'values':values[2], 'controlPassed':values[:2] == STATIC_EXPECTED}
WindSession.static = _static

def _control_ok(result):
    found = {(r['date'],r['metric']):r for r in result['rows'] if (r['date'],r['metric']) in CONTROL_EXPECTED}
    return result['complete'] and set(found) == set(CONTROL_EXPECTED) and all(r['status'] == 'valid_positive' and abs(r['value'] - CONTROL_EXPECTED[k]) <= max(.01, abs(CONTROL_EXPECTED[k])*1e-8) for k,r in found.items())

def _write_json(path, value):
    raw = (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False, default=str) + '\n').encode('utf8')
    temp = path.with_suffix('.tmp')
    temp.write_bytes(raw)
    temp.replace(path)
    return hashlib.sha256(raw).hexdigest()

def collect_wind(code, start, end, evidence_dir):
    import re
    if not isinstance(code, str) or not re.fullmatch(r'[A-Za-z0-9]+\.(IB|SH|SZ)', code): raise ValueError('invalid Wind code')
    market = code.rsplit('.', 1)[1]
    days = trading_days(market, start, end)
    evidence = Path(evidence_dir)
    evidence.mkdir(parents=True, exist_ok=True)
    identity = {'code':code, 'start':start, 'end':end, 'days':days, 'metrics':METRICS}
    identity = json.loads(json.dumps(identity))
    manifest = evidence / 'wind-manifest.json'
    if manifest.exists():
        old = json.loads(manifest.read_text(encoding='utf8'))
        if old != identity: raise ValueError('Wind checkpoint identity mismatch')
    else: _write_json(manifest, identity)
    chunks = [days[i:i+50] for i in range(0, len(days), 50)]
    def read_checked(path, expected):
        obj = json.loads(path.read_text(encoding='utf8'))
        if obj.get('identity') != expected or not obj.get('complete'): raise ValueError('invalid Wind checkpoint')
        return obj
    static_path = evidence / 'wind-static.json'
    pending = not static_path.exists() or any(not (evidence / f'wind-chunk-{i:04}.json').exists() for i in range(len(chunks)))
    if pending:
        with WindSession() as session:
            if not static_path.exists():
                static = session.static(code)
                payload = {'identity':code, 'complete':bool(static.get('controlPassed')), 'result':static}
                _write_json(static_path if payload['complete'] else evidence / 'wind-static-failed.json', payload)
                if not payload['complete']: raise RuntimeError('Wind static control failed')
            for i, dates in enumerate(chunks):
                path = evidence / f'wind-chunk-{i:04}.json'
                if path.exists():
                    read_checked(path, dates)
                    continue
                before = session.fetch(CONTROLS, control=True)
                if not _control_ok(before):
                    _write_json(evidence / f'wind-chunk-{i:04}-failed.json', {'before':before})
                    raise RuntimeError('Wind pre-control failed')
                result = session.fetch([(code,d) for d in dates], timeout=180)
                after = session.fetch(CONTROLS, control=True)
                expected = [(code,d,m) for d in dates for m,_,_ in METRICS]
                actual = [(r['code'],r['date'],r['metric']) for r in result['rows']]
                complete = result['complete'] and _control_ok(after) and actual == expected
                payload = {'identity':dates, 'complete':complete, 'before':before, 'result':result, 'after':after}
                _write_json(path if complete else evidence / f'wind-chunk-{i:04}-failed.json', payload)
                if not complete: raise RuntimeError('Wind batch incomplete or post-control failed')
    static = read_checked(static_path, code)['result']
    if not static.get('controlPassed') or static.get('matrix', [])[:2] != STATIC_EXPECTED or static.get('fields') != STATIC_FIELDS or static.get('codes') != STATIC_CONTROLS + [code] or static.get('matrix', [None, None, None])[2] != static.get('values'):
        raise ValueError('invalid Wind static checkpoint')
    terms = wind_term(static['values'], '')
    terms['windRaw'] = static['values']
    terms['source'] = {'file':static_path.name, 'sha256':hashlib.sha256(static_path.read_bytes()).hexdigest(), 'row':3}
    rows = []
    for i, dates in enumerate(chunks):
        path = evidence / f'wind-chunk-{i:04}.json'
        payload = read_checked(path, dates)
        batch = payload['result']['rows']
        if [(r['code'],r['date'],r['metric']) for r in batch] != [(code,d,m) for d in dates for m,_,_ in METRICS] or not _control_ok(payload['before']) or not _control_ok(payload['after']): raise ValueError('invalid Wind checkpoint contents')
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        rows.extend(dict(r, source={'file':path.name, 'sha256':digest, 'row':j+1}) for j,r in enumerate(batch))
    return {'terms':terms, 'market':market, 'tradingDays':days, 'rows':rows}
