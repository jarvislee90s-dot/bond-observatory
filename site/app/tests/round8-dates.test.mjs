import test from 'node:test';
import assert from 'node:assert/strict';
import {
  chinaTodayIso,
  computeLifeCycleRange,
  defaultChinaOneYearRange,
  shiftChinaYears,
} from '../src/pages/import/dateRange.js';

test('B06: China 00:30 CST uses Beijing date rather than previous UTC day', () => {
  // 2026-12-18 00:30:00+08:00 == 2026-12-17 16:30:00Z
  const beijingMidnight30 = new Date('2026-12-17T16:30:00Z');
  assert.equal(chinaTodayIso(beijingMidnight30), '2026-12-18');
  assert.deepEqual(defaultChinaOneYearRange(beijingMidnight30), {
    start: '2025-12-18',
    end: '2026-12-18',
  });
});

test('B06: cross-year and leap-day shifts stay exact', () => {
  const jan1 = new Date('2026-01-01T00:15:00+08:00');
  assert.deepEqual(defaultChinaOneYearRange(jan1), {
    start: '2025-01-01',
    end: '2026-01-01',
  });
  assert.equal(shiftChinaYears('2024-02-29', -1), '2023-02-28');
  assert.equal(shiftChinaYears('2024-02-29', 4), '2028-02-29');
});

test('B07: life-cycle range keeps 10-year-old bond without 7-year truncation', () => {
  const now = new Date('2026-12-18T10:00:00+08:00');
  const range = computeLifeCycleRange([
    { bond_code: '160001.IB', issue_date: '2016-05-03', maturity_date: '2036-05-03' },
    { bond_code: '260001.IB', issue_date: '2026-08-14', maturity_date: '2029-08-14' },
  ], now);
  assert.deepEqual(range, { start: '2016-05-03', end: '2026-12-18' });
});
