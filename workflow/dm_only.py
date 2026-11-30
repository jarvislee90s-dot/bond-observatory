"""Collect DM trades and ChinaBond valuations into resumable staging bundles."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import tempfile

from .dm_source import DMSource, dm_windows, normalize_name
from .import_bond import catalog_item, decorate, dates, evidence_hashes, known_catalog, write
from .normalize import admitted, normalize, number, perpetual
from .store import _validate_bundle
from .vendor.dm_history_mcp.valuation import collect_valuation

ROOT = Path(__file__).resolve().parents[1]
STAGING = ROOT / '.work' / 'nov11-dm-imports'


def valuations(code, terms, rows, prefix, digest, issues=None):
    days = defaultdict(list)
    for index, row in enumerate(rows, 1):
        days[row['valuationDate']].append((row, {'file':prefix, 'sha256':digest, 'row':index}))
    output = []
    for day, entries in sorted(days.items()):
        def values(row):
            return tuple(number(row.get(key)) for key in
                         ('valuationYield', 'valuationNetPrice', 'remainingTenorYear'))

        def record_issue(field):
            if issues is not None:
                issues.append({'code':code, 'date':day, 'field':field})

        yields = []
        for kind, basis in ((1, 'YTM'), (2, 'YTE')):
            if basis == 'YTM' and perpetual(terms):
                continue
            matches = [(row, ref) for row, ref in entries if row.get('valuationType') == kind]
            if len({values(row) for row, _ in matches}) > 1:
                # A recommended record can duplicate the opposite exercise basis verbatim.
                opposite = {values(row) for row, _ in entries if row.get('valuationType') == 3 - kind}
                non_mirrored = [(row,ref) for row,ref in matches
                                if not (row.get('reliabilityType')==1 and values(row) in opposite)]
                if len({values(row) for row, _ in non_mirrored}) != 1:
                    record_issue(basis)
                    continue
                matches = non_mirrored
            if matches:
                row, ref = matches[0]
                value = number(row.get('valuationYield'))
                if value is not None:
                    item = admitted(value, basis, day, terms, [ref], number(row.get('remainingTenorYear')))
                    if item: yields.append(item)
        prices = [(row, ref) for row, ref in entries
                  if (number(row.get('valuationNetPrice')) or 0) > 0]
        recommended = [(row, ref) for row, ref in prices if row.get('reliabilityType') == 1]
        candidates = recommended or prices
        chosen = candidates[0] if len({values(row)[1] for row, _ in candidates}) == 1 else None
        if candidates and not chosen:
            record_issue('净价')
        price = number(chosen[0]['valuationNetPrice']) if chosen else None
        if price is None and not yields:
            continue
        item = {'id':code, 'date':day, 'kind':'valuation', 'basis':'DM 中债独立估值',
                'price':price, 'yields':yields, 'source':chosen[1] if chosen else None}
        if yields:
            preferred = next((y for y in yields if y['yieldBasis']=='YTE'), yields[0])
            item.update(preferred)
        output.append(item)
    return output


def collect_one(code, start, end, stage=STAGING, *, interest_start=None, single_window=False, source=None,
                verified_issuers=(), valuation_page_size=30, trade_page_size=200):
    dates(start, end)
    stage = Path(stage).resolve()
    final = stage / code / f'{start}--{end}'
    if final.exists():
        files = {path.relative_to(final).as_posix():path.read_bytes()
                 for path in final.rglob('*') if path.is_file()}
        _validate_bundle(files,code,f'{start}--{end}')
        return {'code':code, 'skipped':True}
    if source is None:
        source = DMSource()
    target = source.resolve(code)
    catalog = known_catalog(ROOT/'data')
    existing = next((item for item in catalog if item.get('id') == code), None)
    if existing and normalize_name(existing.get('issuer')) != normalize_name(target['issuer']) and (
        frozenset(map(normalize_name,(existing.get('issuer'),target['issuer']))) not in verified_issuers
    ):
        raise ValueError(f'发行主体不一致：{code}')
    item = dict(existing) if existing else catalog_item(target, {}, catalog)
    # A staging receipt may only cite files inside its own query interval.
    item.pop('sourceRefs', None)
    if not existing:
        item['coverage'] = 'DM 中债估值与成交'
    final.parent.mkdir(parents=True, exist_ok=True)
    first_day = max(start, interest_start) if interest_start else start
    tmp, saved_valuation = None, None
    for pending in final.parent.glob('.pending-*'):
        path = pending/'evidence/valuation/dm_cnbd.json'
        if not path.is_file():
            continue
        candidate = json.loads(path.read_bytes())
        query_start = candidate.get('queryStart', candidate.get('start'))
        if (candidate.get('code'), candidate.get('start'), candidate.get('end'), candidate.get('source')) != (code,start,end,'中债'):
            continue
        if query_start not in (start, first_day) or not all(
            (pending/'evidence/dm'/f'{lo}--{hi}.json').is_file()
            for lo,hi in ([(query_start,end)] if single_window and query_start<=end else dm_windows(query_start,end))
        ):
            continue
        tmp, saved_valuation, first_day = pending, candidate, query_start
        break
    if tmp is None:
        tmp = Path(tempfile.mkdtemp(prefix='.pending-', dir=final.parent))
    try:
        raw = tmp/'evidence'
        dm = raw/'dm'
        dm.mkdir(parents=True, exist_ok=True)
        trades = []
        if first_day <= end:
            options = {'single_window': True} if single_window else {}
            if trade_page_size != 200:
                options['page_size']=trade_page_size
            trades = source.collect(target, first_day, end, dm, **options)
        vdir=raw/'valuation'
        vdir.mkdir(exist_ok=True)
        vpath=vdir/'dm_cnbd.json'
        if saved_valuation is None:
            val_options={'page_size':valuation_page_size} if valuation_page_size!=30 else {}
            valuation_rows, pages = source._run(lambda client:collect_valuation(
                client, target, first_day, end, '中债', '全部', **val_options), code=code) if first_day <= end else ([], 0)
            write(vpath, {'code':code,'start':start,'queryStart':first_day,'end':end,'source':'中债',
                          'valuation_type':'全部','page_count':pages,'rows':valuation_rows})
        else:
            valuation_rows = saved_valuation['rows']
            if any(str(row['bondUniCode'])!=str(target['bondUniCode']) or
                   not first_day<=row['valuationDate']<=end for row in valuation_rows):
                raise ValueError('DM 估值检查点身份或日期不符')
        prefix=f'data/imports/{code}/{start}--{end}/evidence'
        trade_hashes=evidence_hashes(dm)
        trade_rows=[(row,decorate(ref,prefix+'/dm',trade_hashes)) for row,ref in trades]
        trade_observations,_=normalize(code,item,trade_rows,[])
        valuation_digest=hashlib.sha256(vpath.read_bytes()).hexdigest()
        valuation_issues=[]
        value_observations=valuations(code,item,valuation_rows,prefix+'/valuation/dm_cnbd.json',valuation_digest,valuation_issues)
        observations=trade_observations+value_observations
        # Only positively observed market dates are included; missing dates remain unknown.
        observed=sorted({row['date'] for row in observations})
        write(tmp/'bundle.json',{'schemaVersion':1,'catalog':item,'start':start,'end':end,
              'observations':observations,'quantities':[],'sourceRows':[],
              'calendar':{code.rsplit('.',1)[1]:observed},'closedCalendar':{}})
        bundle_hash=hashlib.sha256((tmp/'bundle.json').read_bytes()).hexdigest()
        receipt={'status':'complete','code':code,'start':start,'end':end,'bundleSha256':bundle_hash,
                 'rawEvidence':evidence_hashes(raw),'dmRecords':len(trades),'valuationRecords':len(valuation_rows),
                 'observations':dict(Counter(row['kind'] for row in observations)),
                 'valuationIssues':valuation_issues,
                 'calendarCoverage':'observed_only','quantityDays':0,'source':'DM'}
        write(tmp/'receipt.json',receipt)
        os.rename(tmp,final)
        return receipt
    except BaseException:
        # Keep incomplete evidence for diagnosis. A retry creates a separate staging directory.
        raise


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('code')
    parser.add_argument('--start',required=True)
    parser.add_argument('--end',required=True)
    args=parser.parse_args()
    print(json.dumps(collect_one(args.code,args.start,args.end),ensure_ascii=False))


if __name__=='__main__':
    main()
