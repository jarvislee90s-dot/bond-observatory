from collections import Counter
from datetime import date
import gzip
import hashlib
import json
import sys

from openpyxl import Workbook

from workflow.coverage_audit import audit, classify, day_ranges, observation_windows, reconcile_rows
from workflow import workbook_output


def test_coverage_states_allow_no_result_and_preserve_early_values():
    assert classify(False, True, True, True, 'none') == '市场不适用'
    assert classify(True, False, True, False, None) == '已核期外'
    assert classify(True, True, False, False, None) == '休市'
    assert classify(True, True, None, False, None) == '日历待核'
    assert classify(True, True, True, False, None) == '未查'
    assert classify(True, True, True, True, None) == '已返回'
    assert classify(True, True, True, False, 'none') == '已查无返回'
    assert classify(True, True, True, False, 'zero') == '零待核'
    assert classify(True, True, True, True, 'unreconciled') == '源间未能对账'
    assert classify(True, True, True, False, 'failed') == '查询失败'


def test_short_window_and_missing_published_rows():
    start, end = '2020-01-01', '2023-12-31'
    assert list(day_ranges(start, end))[-1] == date.fromisoformat(end)
    expect = Counter({('DM逐笔成交', '2023-12-31', 'record'): 2})
    actual = Counter({('DM逐笔成交', '2023-12-31', 'record'): 1})
    assert list(reconcile_rows(expect, actual)) == [
        ('DM逐笔成交', '2023-12-31', 1),
    ]


def fixture_bundle(code):
    start, end = '2023-12-28', '2023-12-31'
    market = code.split('.')[-1]
    catalog = {'id': code, 'code': code, 'interestStart': '2020-01-01',
               'exitDate': '2023-12-29', 'exitGrade': 'official_redemption_result'}
    target = {'kind': 'bond', 'bondCode': code, 'comUniCode': 1, 'bondUniCode': 2}
    trade = {**target, 'issueTimeDisplay': start, 'priceSourceDisplay': '深交所',
             'netPrice': 100, 'volume': '--', 'amount': '--'}
    raw_trades = [trade] if market == 'SZ' else []
    fields = ['historical_outstanding']
    if market == 'IB':
        fields += ['volume_face10000', 'avg_price1']
    bundle = {'schemaVersion': 1, 'start': start, 'end': end, 'catalog': catalog,
              'observations': [{'id': code, 'date': start, 'kind': 'trade', 'price': 100}] if raw_trades else [],
              'quantities': [{'id': code, 'date': start, 'balance': 10000}],
              'sourceRows': [], 'calendar': {market: [start]},
              'closedCalendar': {market: ['2023-12-29', '2023-12-30', '2023-12-31']}}
    evidence = {
        f'dm/{start}--{end}.json': {
            'target': target, 'records': raw_trades,
            'pages': [{'request': {'comUniCode': 1, 'bondUniCode': 2, 'startDate': start, 'endDate': end},
                       'response': {'list': raw_trades, 'hasNextPage': False,
                                    'startPageId': '1', 'endPageId': '2'}}]},
        'valuation/dm_cnbd.json': {'code': code, 'start': start, 'end': end, 'source': '中债', 'rows': []},
        'wind/quantities.json': {'code': code, 'start': start, 'end': end, 'fields': fields, 'rows': [
            {'code': code, 'date': start, 'metric': field,
             'status': 'valid_positive' if field == 'historical_outstanding' else 'zero_unconfirmed'}
            for field in fields]},
    }
    files = {'evidence/'+k: json.dumps(v).encode() for k, v in evidence.items()}
    files['bundle.json'] = json.dumps(bundle).encode()
    files['receipt.json'] = json.dumps({
        'status': 'complete', 'code': code, 'start': start, 'end': end,
        'bundleSha256': hashlib.sha256(files['bundle.json']).hexdigest(),
        'rawEvidence': {k: hashlib.sha256(files['evidence/'+k]).hexdigest() for k in evidence},
    }).encode()
    return (code, start, end), (code, f'{start}--{end}', files), catalog


def test_raw_source_evidence_and_unreconciled_exchange(tmp_path):
    ib, ib_bundle, _ = fixture_bundle('123.IB')
    sz, sz_bundle, _ = fixture_bundle('123.SZ')
    report, gaps = audit([ib, sz], tmp_path, prepared=[ib_bundle, sz_bundle])
    assert report['status'] == '通过'
    statuses = {(r['code'], r['table'], r['status']) for r in gaps}
    assert (ib[0], 'DM独立估值', '已查无返回') in statuses
    assert (ib[0], 'Wind银行间日量价', '零待核') in statuses
    assert (sz[0], 'DM交易所日量价', '源间未能对账') in statuses
    assert report['summary']['DM独立估值']['休市'] == 2
    assert report['summary']['DM独立估值']['已核期外'] == 4
    broken = dict(ib_bundle[2])
    broken['evidence/wind/quantities.json'] = b'{}'
    report, _ = audit([ib], tmp_path, prepared=[(*ib_bundle[:2], broken)])
    assert report['status'] == '待处理'
    assert report['issues'][0]['status'] == '证据无效'


def test_published_data_loss_and_bad_shard_are_reported(tmp_path):
    request, bundle, catalog = fixture_bundle('123.IB')
    path = tmp_path/'data'/'bond-daily.json.gz'
    path.parent.mkdir()
    raw = b'{"version":"v","observations":[],"quantities":[]}'
    path.write_bytes(gzip.compress(raw))
    (tmp_path/'snapshot.test.json').touch()
    entry = {'path': 'data/bond-daily.json', 'sha256': hashlib.sha256(raw).hexdigest(), 'bond': request[0]}
    manifest = {'catalog': [catalog], 'shards': [entry], 'version': 'v'}
    result, _ = audit([request], tmp_path, prepared=[bundle], pages=tmp_path, manifest=manifest)
    assert result['status'] == '待处理'
    assert any(i['status']=='打包缺失' and i['table']=='Wind历史存量' for i in result['issues'])
    path.unlink()
    result, _ = audit([request], tmp_path, prepared=[bundle], pages=tmp_path, manifest=manifest)
    assert any(i['status']=='分包无效' and i['path']==entry['path'] for i in result['issues'])


def test_catalog_needs_per_bond_windows(tmp_path):
    path = tmp_path/'catalog.xlsx'
    manifest = {'catalog': [{'id': '123.IB'}, {'id': '456.SH'}]}
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = '债券目录'
    sheet.append(['债券代码', *[None]*10, '开始日期', '结束日期'])
    sheet.append(['code', *[None]*10, 'observation_start', 'observation_end'])
    sheet.append(['123.IB', *[None]*10, '2020-01-01', '2023-12-31'])
    sheet.append(['456.SH'])
    workbook.save(path)
    assert observation_windows(path, manifest) == ([('123.IB', '2020-01-01', '2023-12-31')], ['456.SH'])
    sheet.delete_cols(12, 2)
    workbook.save(path)
    assert observation_windows(path, manifest) == ([], ['123.IB', '456.SH'])


def test_batch_refuses_build_with_missing_query_evidence(tmp_path, monkeypatch):
    request, (_, interval, files), _ = fixture_bundle('123.IB')
    files = dict(files)
    files.pop('evidence/valuation/dm_cnbd.json')
    receipt = json.loads(files['receipt.json'])
    del receipt['rawEvidence']['valuation/dm_cnbd.json']
    files['receipt.json'] = json.dumps(receipt).encode()
    monkeypatch.setattr(sys, 'argv', ['workbook_output', 'build', '--batch', str(tmp_path)])
    monkeypatch.setattr(workbook_output, 'ROOT', tmp_path)
    monkeypatch.setattr(workbook_output, 'request_rows', lambda _: [request])
    monkeypatch.setattr(workbook_output, 'prepare', lambda *_: (
        {}, [(request[0], interval, files)], {'ready': 1, 'requested': 1, 'curves': [], 'items': []}))
    monkeypatch.setattr(workbook_output, 'write_workbook', lambda *_: None)

    def unexpected_build(*_):
        raise AssertionError('Missing evidence reached build')

    monkeypatch.setattr(workbook_output, 'build_candidate', unexpected_build)
    assert workbook_output.main() == 1
    report = json.loads((tmp_path/'覆盖验收.json').read_bytes())
    assert report['summary']['DM独立估值']['未查'] == 1
    assert report['status'] == '待处理'
