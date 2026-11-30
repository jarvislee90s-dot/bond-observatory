import pytest
from workflow.wind_source import trading_days

def test_frozen_calendar_excludes_weekend():
    assert trading_days('SZ', '2025-02-07', '2025-02-10') == ['2025-02-07', '2025-02-10']

def test_rejects_noncanonical_date():
    with pytest.raises(ValueError):
        trading_days('SZ', '2025-2-7', '2025-02-10')

def test_collect_checkpoints_and_preserves_zeros(tmp_path, monkeypatch):
    from workflow import wind_source as w
    class Fake:
        calls = 0
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def static(self, code): return {'values': [3, 0, 0, '2028-01-01', '2025-01-01'], 'controlPassed': True, 'fields': w.STATIC_FIELDS, 'codes': w.STATIC_CONTROLS + [code], 'matrix': w.STATIC_EXPECTED + [[3, 0, 0, '2028-01-01', '2025-01-01']]}
        def fetch(self, requests, **kwargs):
            Fake.calls += 1
            if kwargs.get('control'):
                return {'complete': True, 'timeout': False, 'rows': [dict(date=d, metric=m, value=v, status='valid_positive') for d,m,v in [('2026-11-02','net_price',99.7143),('2026-10-30','volume_face10000',332000),('2026-10-30','amount1',3324050400),('2026-10-30','avg_price1',100.122)]]}
            return {'complete': True, 'timeout': False, 'rows': [dict(code=c, date=d, metric=m, value=0, status='zero_unconfirmed') for c,d in requests for m,_,_ in w.METRICS]}
    monkeypatch.setattr(w, 'WindSession', Fake)
    result = w.collect_wind('148438.SZ', '2025-02-11', '2025-02-12', tmp_path)
    assert len(result['rows']) == 14 and result['rows'][0]['status'] == 'zero_unconfirmed'
    assert result['terms']['referenceDate'] == '2028-01-01'
    assert (tmp_path / result['rows'][0]['source']['file']).exists()
    calls = Fake.calls
    assert w.collect_wind('148438.SZ', '2025-02-11', '2025-02-12', tmp_path) == result
    assert Fake.calls == calls

def test_rejects_changed_checkpoint(tmp_path, monkeypatch):
    import json
    from workflow import wind_source as w
    class Fake:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def static(self, code): return {'values': [3, 0, 0, '2028-01-01', '2025-01-01'], 'controlPassed': True, 'fields': w.STATIC_FIELDS, 'codes': w.STATIC_CONTROLS + [code], 'matrix': w.STATIC_EXPECTED + [[3, 0, 0, '2028-01-01', '2025-01-01']]}
        def fetch(self, requests, **kwargs):
            if kwargs.get('control'):
                return {'complete': True, 'rows': [dict(date=d, metric=m, value=v, status='valid_positive') for (d,m),v in w.CONTROL_EXPECTED.items()]}
            return {'complete': True, 'rows': [dict(code=c,date=d,metric=m,value=1,status='valid_positive') for c,d in requests for m,_,_ in w.METRICS]}
    monkeypatch.setattr(w, 'WindSession', Fake)
    w.collect_wind('148438.SZ','2025-02-11','2025-02-11',tmp_path)
    path = tmp_path / 'wind-chunk-0000.json'
    data = json.loads(path.read_text(encoding='utf8'))
    data['result']['rows'][0]['date'] = '2025-02-12'
    path.write_text(json.dumps(data),encoding='utf8')
    with pytest.raises(ValueError): w.collect_wind('148438.SZ','2025-02-11','2025-02-11',tmp_path)
