from datetime import date

import pytest

from workflow.workbook_batch import request_rows, write_workbook
from workflow.workbook_output import exchange_rollups


def test_bilingual_request_accepts_only_code_and_preserves_leading_zero(tmp_path):
    path = tmp_path/'request.xlsx'
    write_workbook(path, {'请求清单': [
        {'code': '081900421.IB'},
        {'code': '148610.sz', 'start_date': date(2024, 2, 27), 'end_date': '2026.10.31'},
    ]})
    assert request_rows(path) == [
        ('081900421.IB', '2019-06-01', '2026-11-11'),
        ('148610.SZ', '2024-02-27', '2026-10-31'),
    ]


def test_duplicate_code_is_rejected(tmp_path):
    path = tmp_path/'request.xlsx'
    write_workbook(path, {'请求清单': [{'code':'081900421.IB'}, {'code':'081900421.IB'}]})
    with pytest.raises(ValueError, match='重复'):
        request_rows(path)


def test_exchange_channels_are_reconciled_separately():
    raw = [
        {'priceSourceDisplay':'上交所', 'volume':'100', 'amount':'10'},
        {'priceSourceDisplay':'上固收', 'volume':'300', 'amount':'29.7'},
        {'priceSourceDisplay':'上交所', 'volume':'100', 'amount':'900'},
    ]
    points = [
        {'date':'2026-11-10', 'price':100, 'source':{'row':1}},
        {'date':'2026-11-10', 'price':99, 'source':{'row':2}},
        {'date':'2026-11-11', 'price':100, 'source':{'row':3}},
    ]
    daily, rejected, prices, quantities = exchange_rollups('115654.SH', raw, points, 'sample')
    assert [(r['source'], r['face_10k']) for r in daily] == [('DM · 上交所', 10), ('DM · 上固收', 30)]
    assert rejected == [['2026-11-11', '上交所']]
    assert prices[0]['price'] == 100
    assert quantities[0]['face'] == 10
    assert quantities[0]['amount'] == 100000
    assert len(quantities[0]['dailyChannels']) == 2
