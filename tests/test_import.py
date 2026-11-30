import json
import tempfile
import unittest
from pathlib import Path

from workflow.import_bond import import_bond, windows
from workflow.normalize import normalize
from workflow.dm_source import dm_windows, exact_bond


TARGET = {'kind': 'bond', 'bondCode': '148438.SZ', 'name': '23珠华01',
          'issuer': '珠海华发集团有限公司', 'bondUniCode': 123, 'comUniCode': 456}
TERMS = {'callableFlag': True, 'firstExerciseDate': '2026-08-25',
         'interestStart': '2023-08-25', 'maturityDate': '2028-08-25'}


class ImportTest(unittest.TestCase):
    def test_exact_bond_name_and_code(self):
        row = dict(TARGET, bondShortName=TARGET['name'], comFullName=TARGET['issuer'])
        self.assertEqual(exact_bond('23珠华01', [row])['bondCode'], '148438.SZ')
        self.assertEqual(exact_bond('148438.sz', [row])['issuer'], TARGET['issuer'])
        with self.assertRaises(ValueError):
            exact_bond('珠华', [row])
        with self.assertRaises(ValueError):
            exact_bond('23珠华01', [row, dict(row, bondCode='148439.SZ', bondUniCode=789)])

    def test_uncovered_intervals_are_inclusive(self):
        self.assertEqual(windows('2025-02-01', '2025-02-08', [('2025-02-03','2025-02-06')]),
                         [('2025-02-01','2025-02-02'), ('2025-02-07','2025-02-08')])

    def test_dm_request_splits_calendar_year_without_overlap(self):
        self.assertEqual(list(dm_windows('2024-12-31','2026-01-02')),
                         [('2024-12-31','2024-12-31'),('2025-01-01','2025-12-31'),('2026-01-01','2026-01-02')])

    def test_commit_after_both_sources_and_skip_existing(self):
        calls = []
        def dm(target, start, end, path):
            calls.append(('dm',start,end))
            path.mkdir(parents=True, exist_ok=True)
            (path/'day.json').write_text('{}', encoding='utf8')
            return []
        def wind(code, start, end, path):
            calls.append(('wind',start,end))
            return {'market':'SZ','terms':TERMS,'tradingDays':[start],'rows':[]}
        def fail(*args):
            raise RuntimeError('DM interrupted')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            args = (TARGET, '2025-02-11', '2025-02-11', root)
            with self.assertRaisesRegex(RuntimeError,'DM interrupted'):
                import_bond(*args, fail, wind)
            self.assertEqual(list((root/'imports').glob('**/bundle.json')), [])
            r = import_bond(*args, dm, wind)
            self.assertEqual(len(r['committed']), 1)
            bundle = root / r['committed'][0] / 'bundle.json'
            self.assertEqual(json.loads(bundle.read_text(encoding='utf8'))['catalog']['id'], '148438.SZ')
            self.assertEqual([call[0] for call in calls], ['wind','dm'])
            self.assertEqual(import_bond(*args, fail, fail)['committed'], [])
            self.assertEqual(len(calls), 2)

    def test_wind_valuation_and_trade_keep_independent_series(self):
        date = '2025-02-11'
        row = {'issueTimeDisplay':date+' 12:00:00','remainingTenor':'1.53Y+2.00Y',
               'netPrice':100.925,'ytm':3.1896,'yte':2.8407}
        wind = [{'date':date,'metric':k,'value':v,'status':s,'source':{}}
                for k,v,s in [('net_price',101.27,'valid_positive'),('yield_ytm4',2.73,'valid_positive'),
                              ('yield_yte3',2.6171,'valid_positive'),('volume_face10000',0,'zero_unconfirmed')]]
        observations, quantities = normalize('148438.SZ', TERMS, [(row,{})], wind)
        self.assertEqual([o['kind'] for o in observations], ['trade','valuation'])
        self.assertEqual(observations[1]['yieldPct'], 2.6171)
        self.assertEqual(len(observations[1]['yields']), 2)
        self.assertEqual(quantities, [])

    def test_no_tenor_does_not_hide_wind_ytm(self):
        wind = [{'date':'2025-02-11','metric':'yield_ytm4','value':3,'status':'valid_positive','source':{}}]
        observations, _ = normalize('148438.SZ', {}, [], wind)
        self.assertEqual(observations[0]['yieldPct'], 3)
        self.assertFalse(observations[0]['spreadEligible'])

    def test_wind_static_list_preserves_perpetual_basis(self):
        wind = [{'date':'2025-02-11','metric':'yield_ytm4','value':3,'status':'valid_positive','source':{}}]
        terms = {'windRaw':[5,'5+N',5,'2099-01-01','2024-01-01']}
        observations, _ = normalize('148438.SZ', terms, [], wind)
        self.assertEqual(observations[0]['rawValues']['yield_ytm4'], 3)
        self.assertNotIn('yieldPct', observations[0])
