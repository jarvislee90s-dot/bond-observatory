import gzip
import json

import pytest

from workflow import export_published_tables as tables
from workflow.incremental_release import build_incremental, encode


def test_incremental_candidate_keeps_formal_windows_and_matches_workbook(tmp_path, monkeypatch):
    base = tmp_path/'formal/pages'
    (base/'data').mkdir(parents=True)
    catalog = [
        {'id':'100001.IB','code':'100001.IB','name':'常规券','issuer':'主体','observationWindow':['2020-01-01','2026-11-23']},
        {'id':'100002.IB','code':'100002.IB','name':'历史券','issuer':'主体','observationWindow':['2020-01-01','2023-12-31']},
    ]
    manifest = {'layout':'bond-history-v1','version':'v1','catalog':catalog,'families':['样例曲线'],
                'dateRange':{'first':'2020-01-01','last':'2026-11-23'},'shards':[],
                'curveCoverage':{'样例曲线':'2026-11-23'}}

    def shard(name,payload,**extra):
        raw = encode({'version':'v1',**payload})
        (base/f'data/{name}.json.gz').write_bytes(gzip.compress(raw))
        manifest['shards'].append({'path':f'data/{name}.json','sha256':tables.digest(raw),**extra})

    shard('calendar',{'calendar':{'IB':['2026-11-23']},'closedCalendar':{}},kind='calendar')
    shard('curve',{'curveNodes':[{'family':'样例曲线','date':'2026-11-23','tenor':1,'value':2}]},family='样例曲线')
    shard('old-daily',{'observations':[],'quantities':[],'tradeDays':[]},kind='bondDaily',bond='100002.IB')
    old_snapshot = encode({'observatoryManifest':manifest})
    old_hash = tables.digest(old_snapshot)
    (base/f'snapshot.{old_hash}.json').write_bytes(old_snapshot)
    (base/'index.html').write_text(f'<meta name="data-app-snapshot-sha256" content="{old_hash}">'
                                    f'<meta name="bond-observatory-snapshot" content="snapshot.{old_hash}.json">UI')
    base_book = tmp_path/'formal/全量数据_20261123.xlsx'
    tables.export(base,base_book,workbook=True)
    candidates = tmp_path/'candidates'
    candidate = candidates/'候选_测试'
    candidate.mkdir(parents=True)
    pages = candidate/'pages'
    bundle = {'catalog':catalog[0].copy(),'start':'2026-11-24','end':'2026-11-26',
              'calendar':{'IB':['2026-11-24','2026-11-25','2026-11-26']},'closedCalendar':{},
              'observations':[],'quantities':[{'id':'100001.IB','date':'2026-11-26','balance':1000}],'sourceRows':[]}
    new_hash = build_incremental(pages,[bundle],tmp_path/'imports',base=base,workbook=base_book)
    updated = tables.load_manifest(pages)
    assert updated['catalog'][0]['observationWindow']==['2020-01-01','2026-11-26']
    assert updated['catalog'][1]['observationWindow']==['2020-01-01','2023-12-31']
    assert updated['curveCoverage']==manifest['curveCoverage']
    assert (pages/'data/old-daily.json.gz').read_bytes()==(base/'data/old-daily.json.gz').read_bytes()
    assert (base/f'snapshot.{old_hash}.json').read_bytes()==old_snapshot
    assert (pages/'index.html').read_text().endswith('UI')
    book = candidate/'全量数据_20261126.xlsx'
    tables.export(pages,book,workbook=True)
    (candidate/'覆盖验收.json').write_text(json.dumps({'status':'通过','snapshot':new_hash},ensure_ascii=False),encoding='utf-8')
    (candidates/'current-candidate.json').write_text(json.dumps({'release':candidate.name,'snapshot':new_hash}))
    monkeypatch.setattr(tables,'CANDIDATES',candidates)
    assert tables.candidate_release()==candidate
    with book.open('ab') as stream:
        stream.write(b'invalid')
    with pytest.raises(ValueError,match='校验不符'):
        tables.candidate_release()
