"""Production-boundary regressions found during the round 9 review."""
from contextlib import closing
import json
import shutil

import pytest

from backend.app.db.connection import open_connection
from backend.app.paths import resolve_resource_path
from backend.app.providers.base import NormalizedBatch, ProviderHealth
from backend.app.providers.wind_batches import WindBatch, WindBatchRow
from backend.app.providers.wind_mac import parse_batch_snapshot, WindDriverUnavailableError
from backend.app.services import import_engine
from backend.app.services.import_runner import ImportRunner
from workflow.vendor.dm_history_mcp.errors import DmError


@pytest.mark.parametrize('why', ['未上市', '待核基本要素', '无交易日', '区间在发行前'])
def test_skip_is_not_coverage(why):
    item = {'status': 'SKIPPED', 'skip_reason': why, 'checkpoint_json': json.dumps({'plan': {'skip_reason': why}})}
    assert not import_engine.compute_plan_summary({}, [item])['all_covered']
    assert not import_engine.compute_plan_summary({}, [{'status': 'DONE', 'checkpoint_json': '{"written_rows":0}'}])['all_covered']


@pytest.mark.parametrize('header,cell,unused', [
    ('', '=b_dq_volume(A2,B2,10000)::46000', '::__BLANK__'),
    ('WORKBOOK::book::tag\n', '46000', '::__BLANK__'),
    ('WORKBOOK::book::tag\n', '=b_dq_volume(A2,B2,1)::46000', '::__BLANK__'),
    ('WORKBOOK::book::tag\n', '=b_dq_volume(A20,B20,10000)::46000', '::__BLANK__'),
    ('WORKBOOK::book::tag\n', '=b_dq_volume(A2,B2,10000)::46000', '::42'),
])
def test_wind_requires_real_formula_evidence(header, cell, unused):
    row = WindBatchRow('232480007.IB', 'IB', '2026-10-30', ('face_volume',))
    batch = WindBatch(batch_index=1, batch_id='x', rows=(row,), formula_count=1, bond_codes=(row.bond_code,))
    raw = f'{header}BATCH::x\n232480007.IB\t2026-10-30\t{unused}\t{cell}\t::__BLANK__\t::__BLANK__'
    with pytest.raises(WindDriverUnavailableError):
        parse_batch_snapshot(raw, batch, session_tag='tag')


@pytest.mark.parametrize('failure', ['API_UNAVAILABLE', 'PERMISSION_DENIED', 'timeout'])
def test_wind_pipeline_stops_on_global_dm_error_and_keeps_previous_window(tmp_path, failure):
    path = tmp_path / 'review.sqlite'
    shutil.copyfile(resolve_resource_path('golden_observatory.sqlite'), path)
    calls = []

    class Source:
        def fetch(self, query):
            calls.append(query['bondCode'])
            if len(calls) > 1:
                if failure == 'timeout':
                    raise TimeoutError()
                raise DmError(failure)
            return NormalizedBatch(dm_valuations=[{'bond_code': query['bondCode'], 'trade_date': query['start'], 'ytm_pct': 2.0}])

        def close(self):
            pass

    class Wind:
        def supports_batch_session(self): return True
        def check_health(self): return ProviderHealth(available=True, driver='mac_applescript', detail='ok')
        def close(self): pass

    with closing(open_connection(path)) as db:
        bonds = [{'bond_code': code, 'market': 'IB', 'source': 'dm_selection', 'issue_date': '2026-08-14'}
                 for code in ('T901.IB', 'T902.IB')]
        plan = import_engine.create_plan(db, channel_mode='DM_WIND', backfill_wind_gaps=True,
                                         date_start='2026-11-20', date_end='2026-11-23', bonds=bonds)
        pid = plan['plan_id']
        import_engine.start_plan(db, pid)
        runner = ImportRunner(path, provider_factory=lambda *_: Source(), wind_factory=Wind)
        runner.dispatch(pid)
        runner.wait(5)
        state = import_engine.get_plan(db, pid)
        assert calls == ['T901.IB', 'T901.IB']
        assert state['status'] == 'PAUSED_USER'
        assert state['items'][1]['status'] == 'PENDING'
        cp = json.loads(state['items'][0]['checkpoint_json'])
        assert '2026-11-20..2026-11-20' in cp['staging']['dm_windows']


def test_changed_library_must_not_expand_confirmed_dates(tmp_path):
    path = tmp_path / 'widen.sqlite'
    shutil.copyfile(resolve_resource_path('golden_observatory.sqlite'), path)
    with closing(open_connection(path)) as db:
        code = '232480007.IB'
        db.execute("DELETE FROM dm_valuations WHERE bond_code=? AND trade_date='2026-11-25'", (code,))
        db.commit()
        bond = dict(db.execute('SELECT * FROM bonds WHERE bond_code=?', (code,)).fetchone())
        pid = import_engine.create_plan(db, channel_mode='DM_ONLY', backfill_wind_gaps=False,
            date_start='2026-11-24', date_end='2026-11-25', bonds=[bond])['plan_id']
        db.execute("DELETE FROM dm_valuations WHERE bond_code=? AND trade_date='2026-11-24'", (code,))
        db.commit()
        import_engine.start_plan(db, pid)
        runner = ImportRunner(path, provider_factory=lambda *_: object())
        runner.dispatch(pid)
        runner.wait(5)
        assert import_engine.get_plan(db, pid)['status'] == 'PAUSED_USER'
        assert runner.last_error == 'ESTIMATE_STALE'


def test_pagination_review_does_not_expand_requested_dm_days():
    from backend.app.providers.gap_planner import BondGapPlan
    from backend.app.services.import_runner import _check_confirmed_scope
    day = "2026-11-25"
    gap = BondGapPlan(bond_code="T901.IB", market="IB", action_type="FULL",
                      dm_missing_dates=[day], dm_review_dates=[day])
    _check_confirmed_scope({"plan": {"dm_missing_dates": [day], "dm_review_dates": []}}, gap)


def test_matching_only_requests_details_after_confirmation(monkeypatch):
    from backend.app.providers.dm_provider import DMProvider
    hits = []
    class Client:
        def search(self, keyword, **kwargs):
            return {"onshoreBondWithScore": {"results": [{"bondCode": "2680027.IB", "comUniCode": 2,
                "bondUniCode": 12, "bondShortName": "26首发债02", "comFullName": "北京市首都公路发展集团有限公司"}]}}
        def post(self, path, body):
            hits.append(path)
            raise TimeoutError()
        def close(self): pass
    provider = DMProvider()
    monkeypatch.setattr(provider, '_client', Client)
    result = provider.resolve_tokens(['26首发债02'])
    assert result['matched'][0]['input'] == '26首发债02'
    assert hits == []
    selected = provider.enrich_bonds(result['matched'])
    assert len(hits) == 1
    assert selected[0]['fundamentals_status'] == 'pending'
    assert '失败' in selected[0]['fundamentals_reason']


def test_local_missing_dates_use_saved_ids_and_ignore_unverified_ui_dates(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    from backend.app.providers.dm_provider import DMProvider
    path = tmp_path / 'enrich.sqlite'
    shutil.copyfile(resolve_resource_path('golden_observatory.sqlite'), path)
    with closing(open_connection(path)) as db:
        db.execute("INSERT INTO bonds(bond_code,short_name,issuer,market,updated_at,extra_json) VALUES(?,?,?,?,?,?)",
                   ('T901.IB', '示例', '测试主体', 'IB', 't', json.dumps({'com_uni_code': 901, 'bond_uni_code': 902})))
        db.commit()
    class Client:
        def post(self, path, body):
            return {'total': 1, 'pages': 1, 'pageNum': 1, 'list': [
                {'bondCode':'T901.IB', 'comUniCode':901, 'bondUniCode':902, 'comUniName':'测试主体',
                 'interestStartDate':'2026-08-17', 'listDate':'2026-08-19'}]}
        def close(self): pass
    monkeypatch.setattr(DMProvider, '_client', lambda self: Client())
    with TestClient(create_app(db_path=path, local_token='tok')) as client:
        result = client.post('/api/import/enrich', headers={'X-Local-Token':'tok'},
                             json={'bonds':[{'bond_code':'T901.IB','list_date':'2020-01-01'}]})
        assert result.status_code == 200
        assert result.json()['bonds'][0].get('list_date') == '2026-08-19'


def test_existing_bond_restart_uses_independent_wind_start_dates(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app.main import create_app
    from backend.app.providers import wind_provider, wind_mac
    from backend.app.routers import import_routes
    from backend.app.services.selection_token import issue_selection_token
    from wind_snapshot_fixture import script_snapshot

    path = tmp_path / 'existing.sqlite'
    shutil.copyfile(resolve_resource_path('golden_observatory.sqlite'), path)
    with closing(open_connection(path)) as db:
        db.execute("INSERT INTO bonds(bond_code,short_name,issuer,market,updated_at) VALUES('T901.IB','测试','主体','IB','t')")
        db.commit()
    headers = {'X-Local-Token':'tok'}
    token = issue_selection_token(import_routes._SELECTION_SECRET, [{
        'bond_code':'T901.IB', 'market':'IB', 'com_uni_code':1, 'bond_uni_code':2,
        'issue_date':'2026-08-14', 'interest_start':'2026-08-17', 'list_date':'2026-08-19',
    }])
    with TestClient(create_app(db_path=path, local_token='tok')) as client:
        payload = {'bond_codes':['T901.IB'], 'selection_tokens':[token], 'channel_mode':'DM_WIND',
                   'date_start':'2026-08-13','date_end':'2026-08-19', 'backfill_wind_gaps':True}
        est = client.post('/api/import/estimate', headers=headers, json=payload).json()
        payload['estimate_fingerprint'] = est['estimate_fingerprint']
        pid = client.post('/api/import/plans', headers=headers, json=payload).json()['plan_id']
    seen = []
    calls = []
    class Source:
        def fetch(self, query):
            calls.append((query['start'],query['end']))
            return NormalizedBatch(dm_valuations=[{'bond_code':'T901.IB','trade_date':'2026-08-19',
                'clean_price':100,'ytm_pct':2.0,'valuation_source':'DM','imported_at':'t'}])
        def close(self): pass

    def simulate(self, script, *args, **kwargs):
        if 'make new workbook' in script: return 'book'
        if 'close w saving no' in script: return 'CLOSED'
        bid, rows, formulas = args[2:5]
        if bid.endswith('-ctrl'):
            return script_snapshot(args, f'BATCH::{bid}\n232480007.IB\t2026-10-30\t106.9026\t46000\t491751960\t__BLANK__')
        days = [line.split('\t')[1] for line in rows.splitlines()]
        for spec in formulas.splitlines():
            addr = spec.split('::')[0]
            seen.append((days[int(addr[1:])-2],addr[0]))
        return script_snapshot(args, '\n'.join([f'BATCH::{bid}'] + [f'T901.IB\t{d}\t100\t1\t10000\t5' for d in days]))
    monkeypatch.setattr(wind_mac.WindBatchSession, '_run_script', simulate)
    monkeypatch.setattr(wind_provider.WindProvider, 'check_health', lambda _: ProviderHealth(available=True,driver='mac_applescript'))
    app = create_app(db_path=path, local_token='tok')
    app.state.import_runner._provider_factory = lambda *_: Source()
    app.state.import_runner._wind_factory = lambda: wind_provider.WindProvider(driver='mac_applescript',script_runner=lambda *_: pytest.fail('legacy'))
    with TestClient(app) as client:
        client.post(f'/api/import/plans/{pid}/start', headers=headers)
        assert app.state.import_runner.wait_for_exit(5)
        result = client.get(f'/api/import/plans/{pid}', headers=headers).json()
        assert calls == [('2026-08-19','2026-08-19')]
        assert seen == [('2026-08-17','F'),('2026-08-18','F')] + [('2026-08-19', col) for col in 'CDEF']
        assert result['summary']['written_bonds'] == 1
