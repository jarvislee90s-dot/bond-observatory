"""Convert one bond's source evidence to the observatory data contract."""
from collections import defaultdict
from datetime import date
import math
import re


def number(value):
    if isinstance(value, bool):
        return None
    try:
        value = float(str(value).strip().removesuffix('%'))
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value != 0 else None


def platform_tenors(raw):
    pieces = str(raw or '').replace(' ', '').upper().split('+')
    def years(piece):
        match = re.fullmatch(r'(\d+(?:\.\d+)?)([DMY])', piece)
        return float(match[1]) / {'D':365.25,'M':12,'Y':1}[match[2]] if match else None
    if len(pieces) == 1:
        return years(pieces[0]), None
    if len(pieces) == 2:
        first, second = map(years, pieces)
        return (first + second if first is not None and second is not None else None), first
    return None, None


def deadline_at(terms, day, basis):
    field = 'firstExerciseDate' if basis == 'YTE' else 'maturityDate'
    active = [entry for entry in terms.get('historicalTerms', [])
              if entry.get('validFrom') and entry['validFrom'] <= day
              and entry.get('knownAt') and entry['knownAt'] <= day
              and (not entry.get('validTo') or day <= entry['validTo'])]
    active.sort(key=lambda entry:(entry['validFrom'],entry['knownAt']))
    term = active[-1] if active else {}
    if basis == 'YTE' and (terms.get('callableFlag') is False or term.get('noFurtherOptions')):
        return None
    due = term.get('nextExerciseDate' if basis == 'YTE' else field) or term.get(field) or terms.get(field)
    return due if due and due >= day else None


def admitted(value, basis, day, terms, sources, observed_tenor=None):
    if value is None:
        return None
    deadline = deadline_at(terms, day, basis)
    if basis == 'YTE' and observed_tenor is None and not deadline:
        return None
    tenor = observed_tenor
    if tenor is None and deadline:
        tenor = (date.fromisoformat(deadline) - date.fromisoformat(day)).days / 365.25
    return {'yieldPct':value, 'yieldBasis':basis, 'tenor':tenor, 'tenorYears':tenor,
            'tenorSource':('DM 同日平台期限' if observed_tenor is not None else '期限推算' if tenor is not None else None),
            'spreadEligible':tenor is not None, 'status':'source_observed', 'sourceRefs':sources}


def perpetual(terms):
    raw = terms.get('windRaw')
    if isinstance(raw, dict):
        structure = raw.get('structure')
    elif isinstance(raw, list) and len(raw) > 1:
        structure = raw[1]
    else:
        structure = terms.get('structure')
    return terms.get('perpetual') is True or str(structure).strip().upper().endswith('+N')


def exited(terms, day):
    return ((terms.get('activeFrom') or terms.get('interestStart') or '') > day
            or bool(terms.get('exitDate') and day >= terms['exitDate'])
            or bool(terms.get('exitBy') and day > terms['exitBy']))


def normalize(code, terms, dm_rows, wind_rows):
    observations, quantities = [], []
    market = code.rsplit('.',1)[1]
    for row, ref in dm_rows:
        day = row['issueTimeDisplay'][:10]
        if exited(terms, day):
            continue
        source = {**ref, '时点':row['issueTimeDisplay'], '源':row.get('priceSourceDisplay'),
                  '来源YTM':number(row.get('ytm')), '来源YTE':number(row.get('yte')),
                  '平台期限':row.get('remainingTenor')}
        price = number(row.get('netPrice'))
        ttm, tte = platform_tenors(row.get('remainingTenor'))
        yte = (admitted(source['来源YTE'], 'YTE', day, terms, [source], tte)
               if terms.get('callableFlag') is not False else None)
        ytm = None if perpetual(terms) else admitted(source['来源YTM'], 'YTM', day, terms, [source], ttm)
        observations.append({'id':code, 'date':day, 'kind':'trade', 'basis':'DM 来源记录 · 净价',
                             'price':price if price is not None and price > 0 else None,
                             'source':source, **(yte or ytm or {})})

    days = defaultdict(dict)
    for row in wind_rows:
        if row['metric'] in days[row['date']]:
            raise ValueError('重复 Wind 日期与字段')
        days[row['date']][row['metric']] = row
    for day, cells in sorted(days.items()):
        if exited(terms, day):
            continue
        sources = {key:{**row['source'],'字段':key,'值':row.get('value'),'rawStatus':row['status']}
                   for key,row in cells.items()}
        valid = {key:number(row.get('value')) for key,row in cells.items() if row['status']=='valid_positive'}
        valid = {key:value for key,value in valid.items() if value is not None and value > 0}
        valuation = [key for key in ('net_price','yield_ytm4','yield_yte3') if key in cells]
        if valuation:
            yields = [admitted(valid[key], basis, day, terms, [sources[key]])
                      for key,basis in (('yield_ytm4','YTM'),('yield_yte3','YTE'))
                      if key in valid and (basis != 'YTM' or not perpetual(terms))]
            yields = [value for value in yields if value]
            observations.append({'id':code,'date':day,'kind':'valuation','basis':'Wind 独立估值',
                                 'price':valid.get('net_price'),'yields':yields,
                                 'source':{key:sources[key] for key in valuation},
                                 'rawValues':{key:cells[key].get('value') for key in valuation},
                                 **(yields[-1] if yields else {})})
        if 'avg_price1' in valid:
            observations.append({'id':code,'date':day,'kind':'dailySummary','basis':'Wind 日成交均价',
                                 'price':valid['avg_price1'],'source':sources['avg_price1']})
        q = {'id':code,'date':day,'market':market,'sourceRefs':[]}
        for key,field,scale in (('volume_face10000','face',1),('amount1','amount',1),
                                ('historical_outstanding','balance',10000)):
            if key in valid:
                q[field] = valid[key] * scale
                q['sourceRefs'].append(sources[key])
        if q['sourceRefs']:
            quantities.append(q)
    return observations, quantities
