"""Run the desktop backend against deterministic DM and Excel process boundaries."""
from datetime import date, timedelta
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend.app.db.bootstrap import bootstrap_cold_start
from backend.app.providers import dm_provider, issuer_pool, wind_mac, wind_provider
from backend.sidecar_entry import main
from workflow.vendor.dm_history_mcp import collector, valuation

DATA = Path(os.environ['BOND_OBS_DATA_DIR']).resolve()
if not DATA.is_relative_to(ROOT / '.tmp') or not DATA.name.startswith('round9-') or any(DATA.iterdir()):
    raise RuntimeError('Round 9 requires a fresh, isolated .tmp/round9-* directory')
if os.getenv('BOND_OBS_OFFLINE_SOURCE'):
    raise RuntimeError('Do not bypass the production runner')

CODES = ['246472.SH', '246518.SH', '246519.SH', '2680027.IB', '258055.IB']
NAMES = ['26沪盛K2', '26京保05', '26京保06', '26首发债02', '模拟第五券']
DAYS = [date(2026, 11, 10) + timedelta(days=i) for i in range(39)]


def event(kind, **fields):
    with (DATA / 'events.jsonl').open('a') as out:
        print(json.dumps({'kind': kind, **fields}), file=out)


def identity(index):
    return dict(bondCode=CODES[index], bondShortName=NAMES[index], bondFullName=NAMES[index],
                comUniCode=800+index, bondUniCode=900+index, comFullName=f'模拟主体{index}')


class ExternalDM:
    session = {'brokerPermissionSet': []}

    def search(self, keyword, page_size=20):
        hits = [identity(i) for i, code in enumerate(CODES) if keyword == code and
                (i != 4 or (DATA / 'allow-fifth').exists())]
        return {'onshoreBondWithScore': {'results': hits}}

    def post(self, path, body):
        if path == issuer_pool.DETAIL_PATH:
            index = body['comUniCode'] - 800
            row = identity(index)
            early = index >= 3
            row.update(comUniName=row['comFullName'], issueStartDate='2026-08-14' if early else '2026-12-14',
                       interestStartDate='2026-08-17' if early else '2026-12-15',
                       listDate='2026-08-19' if early else '2026-12-21', maturityDate='2031-08-17',
                       remainingTenor='4.0Y', issueScale=5)
            return dict(list=[row], pageNum=1, total=1, pages=1, hasNextPage=False)
        code = CODES[body['bondUniCode'] - 900]
        event('history', code=code)
        if path == collector.PATH:
            return dict(list=[], hasNextPage=False, hasPreviousPage=False, resetPaging=False)
        assert path == valuation.PATH
        rows = [dict(id=d.isoformat(), valuationDate=d.isoformat(), bondUniCode=body['bondUniCode'],
                     valuationType=1, valuationDataSourceType=1, valuationNetPrice=100, valuationYield=2.0,
                     remainingTenorYear=4.0) for d in DAYS if d.weekday()<5 and body['startDate']<=d.isoformat()<=body['endDate']]
        return dict(list=rows, pageNum=1, pageSize=body['pageSize'], pages=1, total=len(rows), hasNextPage=False)

    def close(self):
        pass


def excel(argv, **kwargs):
    assert argv[:2] == ['osascript', '-e']
    script, args = argv[2], argv[4:]
    if script == wind_mac._WORKBOOK_OPEN_SCRIPT:
        event('open', tag=args[0])
        text = 'TestBook'
    elif script == wind_mac._WORKBOOK_CLOSE_SCRIPT:
        event('close', tag=args[1])
        text = 'CLOSED'
    else:
        if script != wind_mac._WORKBOOK_BATCH_SCRIPT:
            event('unexpected-script')
            raise AssertionError('legacy Excel call')
        book, tag, bid, rows, specs = args[:5]
        control = bid.endswith('-ctrl')
        event('control' if control else 'batch', tag=tag, book=book, rows=rows, formulas=specs)
        formulas = dict(line.split('::') for line in specs.splitlines())
        output = [f'WORKBOOK::{book}::{tag}', f'BATCH::{bid}']
        for n, row in enumerate(rows.splitlines(), 2):
            day = date.fromisoformat(row.split('\t')[1]).day
            values = (106.9026,46000,491751960,0) if control else (100,day,day*10000,5)
            cells = [f'{formulas[col+str(n)]}::{value}' if col+str(n) in formulas else '::__BLANK__'
                     for col,value in zip('CDEF',values)]
            output.append('\t'.join([row,*cells]))
        text = '\n'.join(output)
    return subprocess.CompletedProcess(argv, 0, stdout=text, stderr='')


if __name__ == '__main__':
    db_path = bootstrap_cold_start(DATA)
    with sqlite3.connect(db_path) as db:
        db.executemany('INSERT OR REPLACE INTO market_calendar(market,trade_date,is_open) VALUES (?,?,?)',
                       [(market,d.isoformat(),int(d.weekday()<5)) for market in ('IB','SH') for d in DAYS])
    dm_provider.DMProvider._client = lambda self, force=False: ExternalDM()
    wind_provider._excel_installation = lambda: (True, 'isolated', ['fixture'])
    wind_provider._wind_addin_present = lambda: True
    subprocess.run = excel
    raise SystemExit(main())
