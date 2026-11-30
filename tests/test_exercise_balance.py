import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from workflow.exercise_balance import attach_exercise_balance


class ExerciseBalanceTest(unittest.TestCase):
    def test_market_window_retains_raw_status_and_never_uses_last_balance_as_deadline(self):
        code = '149358.SZ'
        opens = set('2026-01-' + day for day in ('23', '26', '27', '28', '29', '30'))
        closes = {'2026-01-24', '2026-01-25'}
        lo, hi = '2026-01-22', '2026-01-30'
        bond = {'id': code, 'firstExerciseDate': lo, 'observationWindow': [lo, hi],
                'confirmedZeroBalanceDates': ['2026-01-27']}
        quantities = [
            {'date': '2026-01-23', 'balance': 11, 'sourceRefs': [{'字段': 'historical_outstanding'}]},
            {'date': '2026-01-30', 'balance': 6, 'sourceRefs': [{'字段': 'historical_outstanding'}]},
            {'date': '2026-02-01', 'balance': 6, 'sourceRefs': [{'字段': 'historical_outstanding'}]},
            {'date': '2026-01-29', 'balance': 100, 'sourceRefs': []},
        ]
        with TemporaryDirectory() as temp:
            imports = Path(temp)
            folder = imports / code / (lo + '--' + hi)
            raw_file = folder / 'evidence/wind/quantities.json'
            raw_file.parent.mkdir(parents=True)
            raw = json.dumps(dict(code=code, start=lo, end=hi, rows=[
                dict(code=code, date='2026-01-26', metric='historical_outstanding', status='zero_unconfirmed'),
                dict(code=code, date='2026-01-28', metric='historical_outstanding', status='empty'),
            ])).encode()
            raw_file.write_bytes(raw)
            (folder / 'receipt.json').write_text(json.dumps(dict(code=code, start=lo, end=hi, status='complete',
                rawEvidence={'wind/quantities.json': hashlib.sha256(raw).hexdigest()})), encoding='utf-8')
            attach_exercise_balance(bond, quantities, opens, closes, imports)
            result = bond['postExerciseBalance']
            self.assertEqual([status for _, status in result['days']],
                             ['positive', 'zero_unconfirmed', 'zero_confirmed', 'no_return', 'unknown'])
            self.assertEqual(result['firstPositiveDate'], '2026-01-23')
            self.assertEqual(result['lastPositiveDate'], '2026-01-30')
            self.assertNotIn('exitDate', bond)
            self.assertEqual(bond['termPortions']['portions'][0]['deadline'], '2027-01-22')
            attach_exercise_balance(bond, quantities, opens, {'2026-01-24'}, imports)
            self.assertEqual(bond['postExerciseBalance']['days'], [['2026-01-23', 'positive']])
