from pathlib import Path
from openpyxl import Workbook
import pytest
from workflow.batch_import import validate, NEW_HEADERS, TRACK_HEADERS

def book(path, headers, rows):
    w=Workbook(); s=w.active; s.append(headers)
    for row in rows: s.append(row)
    w.save(path)

def test_empty_new_and_selection(tmp_path):
    a=tmp_path/'a.xlsx'; b=tmp_path/'b.xlsx'
    book(a,NEW_HEADERS,[]); book(b,TRACK_HEADERS,[('发行人','简称','123.IB','是'),('发行人','简称','456.SH','否')])
    assert validate(a,b)==([],['123.IB'])

def test_invalid_tracking_fails_before_import(tmp_path):
    a=tmp_path/'a.xlsx'; b=tmp_path/'b.xlsx'
    book(a,NEW_HEADERS,[('发行人','简称','123.IB','2020-01-01','2020-01-02')]); book(b,TRACK_HEADERS,[('发行人','简称','123.IB','maybe')])
    with pytest.raises(ValueError): validate(a,b)

def test_partial_failure_still_syncs(tmp_path, monkeypatch):
    import json
    import workflow.batch_import as batch
    import workflow.wind_source as wind
    a=tmp_path/'a.xlsx'; b=tmp_path/'b.xlsx'
    book(a,NEW_HEADERS,[('发行人','简称','123.IB','2020-01-01','2020-01-02')]); book(b,TRACK_HEADERS,[('发行人','简称','123.IB','是')])
    (tmp_path/'config.toml').write_text('new_list="a.xlsx"\ntracking_list="b.xlsx"\n',encoding='utf8')
    monkeypatch.setattr(batch,'ROOT',tmp_path)
    monkeypatch.setattr(batch,'known_catalog',lambda _: [])
    class Source:
        def __init__(self, root): pass
        def resolve(self, code): raise ValueError('lookup failed')
    monkeypatch.setattr(batch,'DMSource',Source)
    calls=[]
    monkeypatch.setattr(batch.store,'sync',lambda *args: calls.append(args) or {'imports': 0})
    monkeypatch.setattr(batch.subprocess,'run',lambda *a,**k: pytest.fail('must not build'))
    assert batch.run(tmp_path/'config.toml') == 1
    assert len(calls)==1
    report=json.loads(next((tmp_path/'.work/历史批次').glob('*.json')).read_text(encoding='utf8'))
    assert report['items'][0]['status']=='failed' and report['sync']=={'imports':0}

def test_new_identity_must_match_tracking(tmp_path):
    a=tmp_path/'a.xlsx'; b=tmp_path/'b.xlsx'
    book(a,NEW_HEADERS,[('甲','简称','123.IB','2020-01-01','2020-01-02')])
    book(b,TRACK_HEADERS,[('乙','简称','123.IB','是')])
    with pytest.raises(ValueError, match='发行主体和简称一致'): validate(a,b)

def test_validation_failure_never_builds(tmp_path, monkeypatch):
    import json
    import workflow.batch_import as batch
    a=tmp_path/'a.xlsx'; b=tmp_path/'b.xlsx'
    book(a,NEW_HEADERS,[]); book(b,TRACK_HEADERS,[('甲','简称','123.IB','错误')])
    (tmp_path/'config.toml').write_text('new_list="a.xlsx"\ntracking_list="b.xlsx"\n',encoding='utf8')
    monkeypatch.setattr(batch,'ROOT',tmp_path)
    monkeypatch.setattr(batch.subprocess,'run',lambda *a,**k: pytest.fail('must not build'))
    assert batch.run(tmp_path/'config.toml') == 1
    report=json.loads(next((tmp_path/'.work/历史批次').glob('*.json')).read_text(encoding='utf8'))
    assert report['stage']=='validation'
