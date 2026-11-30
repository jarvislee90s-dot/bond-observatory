from openpyxl import Workbook, load_workbook
import pytest
from workflow.curve_source import read_curve_workbook, upgrade_curve_workbook

def test_legacy_and_verified_nodes(tmp_path):
    path = tmp_path / 'old.xlsx'; Workbook().save(path)
    assert read_curve_workbook(path, '2026-11-11') == ([], [], [])
    upgraded = tmp_path / 'upgrade.xlsx'; upgrade_curve_workbook(path, upgraded)
    book = load_workbook(upgraded)
    book['曲线登记'].append(['家族', 'Wind', 'REAL', True, '审核记录'])
    book['基准曲线'].append(['家族', '2026-11-10', 1, 2.1, 'Wind', 'REAL', '原始回包'])
    book.save(upgraded)
    registry, nodes, receipt = read_curve_workbook(upgraded, '2026-11-11')
    assert nodes == [dict(family='家族', date='2026-11-10', tenor=1, value=2.1, source='Wind', provider_code='REAL', evidence='原始回包')]
    assert receipt[0]['actual_end'] == '2026-11-10'
    assert receipt[0]['target_date'] == '2026-11-11'

def test_unverified_rejected(tmp_path):
    path = tmp_path / 'source.xlsx'; Workbook().save(path)
    upgraded = tmp_path / 'upgrade.xlsx'; upgrade_curve_workbook(path, upgraded)
    book = load_workbook(upgraded)
    book['曲线登记'].append(['家族', 'Wind', None, True, None]); book.save(upgraded)
    with pytest.raises(ValueError, match='证据'):
        read_curve_workbook(upgraded, '2026-11-11')
from workflow.export_published_tables import SCHEMAS

def test_export_schemas_preserve_curve_identity():
    assert [key for key, _ in SCHEMAS['曲线登记']] == ['family', 'source', 'provider_code', 'enabled', 'evidence']
    assert [key for key, _ in SCHEMAS['基准曲线']][-2:] == ['provider_code', 'evidence']

def test_upgrade_keeps_legacy_nodes_but_does_not_import_them(tmp_path):
    path = tmp_path / 'old.xlsx'; book = Workbook(); sheet = book.active; sheet.title = '基准曲线'
    sheet.append(['曲线家族','日期','节点期限（年）','节点收益率（%）','来源'])
    sheet.append(['family','date','tenor','value','source'])
    sheet.append(['旧家族','2026-10-30',1,2.0,'旧源']); book.save(path)
    upgraded = tmp_path / 'upgrade.xlsx'; upgrade_curve_workbook(path, upgraded)
    assert read_curve_workbook(upgraded, '2026-11-11') == ([], [], [])
    assert load_workbook(upgraded)['基准曲线'].cell(3, 4).value == 2.0

def test_curve_arguments_are_paired_and_forwarded(tmp_path):
    from workflow.workbook_output import curve_build_arguments
    import pytest
    with pytest.raises(ValueError, match='同时'):
        curve_build_arguments(tmp_path/'curves.xlsx', None)
    assert curve_build_arguments(None, None) == []
    assert curve_build_arguments(tmp_path/'curves.xlsx', '2026-11-11') == [
        '--curve-workbook', str(tmp_path/'curves.xlsx'), '--curve-target', '2026-11-11']

def test_curve_receipt_reports_target_tenor_gaps(tmp_path):
    path = tmp_path/'old.xlsx'; Workbook().save(path)
    upgraded = tmp_path/'upgraded.xlsx'; upgrade_curve_workbook(path, upgraded)
    book = load_workbook(upgraded)
    book['曲线登记'].append(['家族','Wind','REAL',True,'证据'])
    sheet = book['基准曲线']
    sheet.append(['家族','2026-11-10',1,2.1,'Wind','REAL','证据'])
    sheet.append(['家族','2026-11-10',3,2.2,'Wind','REAL','证据'])
    sheet.append(['家族','2026-11-11',1,2.1,'Wind','REAL','证据'])
    book.save(upgraded)
    receipt = read_curve_workbook(upgraded, '2026-11-11')[2][0]
    assert receipt['missing_tenors'] == [3]
    assert receipt['missing_tenor_count'] == 1

def test_receipt_uses_merged_historical_nodes():
    from workflow.workbook_output import audit_curve_coverage
    receipt = [dict(family='家族', target_date='2026-11-11')]
    nodes = [dict(family='家族', date='2026-11-10', tenor=1), dict(family='家族',date='2026-11-10',tenor=3), dict(family='家族',date='2026-11-11',tenor=1)]
    audit_curve_coverage(receipt, nodes)
    assert receipt[0]['actual_end'] == '2026-11-11'
    assert receipt[0]['missing_tenors'] == [3]

def test_official_control_compares_every_known_standard_node():
    from workflow.curve_chinabond import check_control
    old = [{'tenor':0.08,'value':1.1},{'tenor':1,'value':2.0}]
    assert check_control(old, [[0.083333,1.1],[1.0,2.0]]) == []
    assert check_control(old, [[0.083333,1.1],[1.0,2.1]]) == [1]

def test_refresh_dates_use_earliest_family_coverage():
    from workflow.curve_chinabond import refresh_dates
    assert refresh_dates({'a':'2026-10-30','b':'2026-11-03'}, '2026-11-11') == ('2026-10-31', '2026-10-30')

def test_family_cannot_map_to_multiple_provider_identities(tmp_path):
    path=tmp_path/'old.xlsx'; Workbook().save(path)
    upgraded=tmp_path/'upgraded.xlsx'; upgrade_curve_workbook(path,upgraded)
    book=load_workbook(upgraded); s=book['曲线登记']
    s.append(['家族','中债官网','ID1',True,'证据']); s.append(['家族','Wind','ID2',True,'证据']); book.save(upgraded)
    with pytest.raises(ValueError,match='家族'):
        read_curve_workbook(upgraded,'2026-11-11')
