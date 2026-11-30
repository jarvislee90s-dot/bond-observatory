"""Convert a filled CSV into validated Observatory import bundles without vendor access."""

import argparse
import csv
from datetime import date, datetime
import hashlib
import json
import math
from pathlib import Path
import re
import tempfile

from . import store

CSV_HEADERS = ('record_type,code,date,trade_time,source,source_record_id,price,ytm_pct,yte_pct,'
               'ytm_years,yte_years,face_10k,amount_yuan,balance_10k,balance_source,name,issuer,'
               'interest_start,issue_years,issue_structure,first_exercise_date,maturity_date').split(',')


def iso(value):
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
        raise ValueError(f'日期须为 YYYY-MM-DD: {value}')
    return date.fromisoformat(value).isoformat()


def number(row, key, minimum=None, positive=False):
    if not row[key]:
        return None
    value = float(row[key])
    if not math.isfinite(value) or (minimum is not None and value < minimum) or (positive and value <= 0):
        raise ValueError(f'{key} 数值无效')
    return value


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def observations(row, ref, market):
    kind = row['record_type']
    code, day = row['code'], iso(row['date'])
    price = number(row, 'price', positive=True)
    base = {'id': code, 'date': day}
    if kind == 'daily':
        if row['source'] not in ('DM', 'Wind'):
            raise ValueError('日度量价 source 须为 DM 或 Wind')
        face = number(row, 'face_10k', 0)
        if price is not None and (face is None or face <= 0):
            raise ValueError('有日均价时须提供同源的正成交面额')
        dm = row['source'] == 'DM'
        fields = {'face': (face, 'dm_daily_face' if dm else 'volume_face10000'),
                  'amount': (number(row, 'amount_yuan', 0), 'amount1'),
                  'balance': (number(row, 'balance_10k', 0), 'historical_outstanding')}
        values = {key: val for key, (val, _) in fields.items() if val is not None}
        if not values:
            raise ValueError('日度记录至少需填写一个量能字段')
        if 'balance' in values and not row['balance_source']:
            raise ValueError('填写历史存量时须填写 balance_source')
        quantity = {**base, 'market': market, **values, 'sourceRefs': [
            dict(ref, 字段=field, 值=value, 源=row['balance_source'] if key=='balance' else row['source'])
            for key,(value,field) in fields.items() if value is not None]}
        average = None if price is None else {**base, 'kind': 'dailySummary', 'price': price,
                   'basis': row['source']+' 日成交均价',
                   'source': dict(ref, 字段='dm_daily_avg_price' if dm else 'avg_price1', 值=price)}
        return average, quantity

    raw_yields = {basis: number(row, stem+'_pct') for basis, stem in (('YTM','ytm'),('YTE','yte'))}
    yields = []
    for basis, stem in (('YTM','ytm'),('YTE','yte')):
        value = raw_yields[basis]
        tenor = number(row, stem+'_years', 0)
        if value is not None:
            yields.append({'yieldPct': value, 'yieldBasis': basis, 'tenor': tenor, 'tenorYears': tenor,
                           'tenorSource': '手工输入期限' if tenor is not None else None,
                           'spreadEligible': tenor is not None, 'sourceRefs': [ref]})
    if price is None and not yields:
        raise ValueError('逐笔或估值至少需填写价格或收益率')
    if kind == 'trade':
        if not row['trade_time'] or datetime.strptime(day+' '+row['trade_time'], '%Y-%m-%d %H:%M:%S').strftime('%H:%M:%S') != row['trade_time']:
            raise ValueError('逐笔成交时间须为 HH:MM:SS')
        ref = dict(ref, 时点=day+' '+row['trade_time'], 源=row['source'], 来源YTM=raw_yields['YTM'], 来源YTE=raw_yields['YTE'])
        for key, value in (('face', number(row,'face_10k',0)),('amount',number(row,'amount_yuan',0))):
            if value is not None:
                base[key]=value
        basis = 'DM 来源记录 · 净价' if row['source']=='DM' else row['source']+' · 净价'
    else:
        basis = 'DM 中债独立估值' if row['source']=='DM' else row['source']+' 独立估值'
    return {**base,'kind':kind,'basis':basis,'price':price,'yields':yields,'source':ref,**(yields[-1] if yields else {})}, None


def prepare(csv_path):
    catalog = {row['id']:row for row in json.loads((store.BASE/'manifest.json').read_bytes())['catalog']}
    groups = {}
    with csv_path.open(encoding='utf-8-sig', newline='') as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != CSV_HEADERS:
            raise ValueError('表头须与行情导入模板.csv一致')
        for i, raw in enumerate(reader, 2):
            if not any(raw.values()): continue
            if None in raw or any(value is None for value in raw.values()): raise ValueError(f'第 {i} 行列数不符')
            row = {key:value.strip() for key,value in raw.items()}
            code = row['code']
            if not re.fullmatch(r'[A-Z0-9]+\.(IB|SH|SZ)',code) or row['record_type'] not in ('bond','trade','valuation','daily') or not row['source']:
                raise ValueError(f'第 {i} 行代码、类型或来源无效')
            groups.setdefault(code,[]).append({'row':i,'values':row})
    if not groups: raise ValueError('CSV 中没有待导入的记录')
    for code, entries in groups.items():
        market = code.split('.')[-1]
        static = [entry['values'] for entry in entries if entry['values']['record_type']=='bond']
        data = [entry for entry in entries if entry['values']['record_type']!='bond']
        if len(static)>1 or not data: raise ValueError(f'{code} 债券资料重复或没有行情')
        item = catalog.get(code)
        if not item:
            if not static or not static[0]['name'] or not static[0]['issuer']:
                raise ValueError(f'{code} 是新增券，请填写 bond 行的简称和主体全称')
            row = static[0]
            issuer_key = 'i'+hashlib.sha256(row['issuer'].encode()).hexdigest()[:12]
            carry = iso(row['interest_start']) if row['interest_start'] else None
            item = {'id':code,'code':code,'name':row['name'],'issuer':row['issuer'],'issuerId':issuer_key,'shardKey':issuer_key,
                    'market':market,'category':'其他','type':'待核','interestStart':carry,'activeFrom':carry,
                    'issueYear':int(carry[:4]) if carry else None,
                    'windRaw':{'issueYears':number(row,'issue_years',positive=True),'structure':row['issue_structure'] or None}}
            for field,key in (('firstExerciseDate','first_exercise_date'),('maturityDate','maturity_date')):
                if row[key]: item[field]=iso(row[key])
        elif static:
            for key in ('issuer','name'):
                if static[0][key] and static[0][key]!=item[key]: raise ValueError(f'{code} 与现有目录 {key} 不一致')
        dates=[iso(entry['values']['date']) for entry in data]
        start,end=min(dates),max(dates)
        interval=f'{start}--{end}'
        evidence = encode({'csv':csv_path.name,'rows':entries})
        digest = store._hash(evidence)
        bundle={'schemaVersion':1,'catalog':item,'start':start,'end':end,'observations':[], 'quantities':[], 'sourceRows':[], 'calendar':{},'closedCalendar':{}}
        seen=set()
        for entry in data:
            row=entry['values']; kind=row['record_type']
            key=(kind,row['date']) if kind!='trade' else (kind,row['source'],row['source_record_id']) if row['source_record_id'] else None
            if key in seen: raise ValueError(f'{code} 第 {entry["row"]} 行重复记录')
            if key: seen.add(key)
            ref={'file':f'data/imports/{code}/{interval}/evidence/csv-rows.json','sha256':digest,'row':entry['row'],'源':row['source']}
            if row['source_record_id']: ref['record_id']=row['source_record_id']
            try: point, quantity=observations(row,ref,market)
            except ValueError as exc: raise ValueError(f'{code} 第 {entry["row"]} 行：{exc}') from exc
            if point: bundle['observations'].append(point)
            if quantity: bundle['quantities'].append(quantity)
        raw=encode(bundle)
        receipt={'status':'complete','code':code,'start':start,'end':end,'bundleSha256':store._hash(raw),'rawEvidence':{'csv-rows.json':digest}}
        files={'bundle.json':raw,'receipt.json':encode(receipt),'evidence/csv-rows.json':evidence}
        store._validate_bundle(files,code,interval)
        yield code,interval,files


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv',type=Path)
    parser.add_argument('--output',type=Path,required=True,help='新建的导入包目录')
    args=parser.parse_args()
    destination=args.output.resolve()
    if destination.exists(): parser.error('输出目录须为新目录')
    batches=list(prepare(args.csv))
    destination.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='manual-import-',dir=destination.parent) as temp:
        stage=Path(temp)/'ready'
        for code,interval,files in batches:
            for name,raw in files.items():
                file=stage/code/interval/name
                file.parent.mkdir(parents=True,exist_ok=True)
                file.write_bytes(raw)
        stage.rename(destination)
    print(f'{len(batches)} 只债券已通过校验：{destination}')


if __name__=='__main__':
    main()
