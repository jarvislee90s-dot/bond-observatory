import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import {
  chinaTodayIso,
  computeLifeCycleRange,
  defaultChinaOneYearRange,
  defaultChinaThreeMonthsRange,
  defaultRecentThreeMonthsWindow,
  shiftChinaMonths,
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

test('month shifts clamp month-end dates and defaultChinaThreeMonthsRange uses 3 months', () => {
  assert.equal(shiftChinaMonths('2026-05-31', -3), '2026-02-28');
  assert.equal(shiftChinaMonths('2026-03-31', -1), '2026-02-28');
  assert.equal(shiftChinaMonths('2024-05-31', -3), '2024-02-29');
  assert.equal(shiftChinaMonths('2026-02-15', -6), '2025-08-15');
  assert.deepEqual(defaultChinaThreeMonthsRange(new Date('2026-12-18T10:00:00+08:00')), {
    start: '2026-09-18',
    end: '2026-12-18',
  });
});

test('T3: defaultRecentThreeMonthsWindow clamps to bounds.first and handles empty bounds', () => {
  assert.deepEqual(defaultRecentThreeMonthsWindow({ first: '2024-01-01', last: '2026-12-18' }), {
    start: '2026-09-18',
    end: '2026-12-18',
  });
  assert.deepEqual(defaultRecentThreeMonthsWindow({ first: '2026-11-01', last: '2026-12-18' }), {
    start: '2026-11-01',
    end: '2026-12-18',
  });
  assert.deepEqual(defaultRecentThreeMonthsWindow(null), { start: '', end: '' });
});

test('DashboardContent remount and ObservationRange reset keep 3-month default window', () => {
  const dashboardSource = readFileSync(
    new URL('../src/content/dashboard/DashboardContent.jsx', import.meta.url),
    'utf8',
  );
  assert.doesNotMatch(dashboardSource, /!metaRef\.current\?\.curveFamilies/);
  assert.doesNotMatch(dashboardSource, /dataRevision\s*===\s*0/);
  assert.match(dashboardSource, /setShared\(previous\s*=>\s*\(previous\.start\s*&&\s*previous\.end\)/);

  const rangeSource = readFileSync(
    new URL('../src/content/shared/observatory/ObservationRange.jsx', import.meta.url),
    'utf8',
  );
  assert.match(rangeSource, /import\s*\{[^}]*defaultRecentThreeMonthsWindow[^}]*\}\s*from\s*'\.\.\/\.\.\/\.\.\/pages\/import\/dateRange\.js'/);
  const resetBlockMatch = rangeSource.match(/\{onReset\s*&&\s*<button[\s\S]*?恢复初始对照<\/button>\}/);
  assert.ok(resetBlockMatch, 'Expected 恢复初始对照 reset button block in ObservationRange.jsx');
  assert.match(resetBlockMatch[0], /defaultRecentThreeMonthsWindow\(bounds\)/);
  assert.doesNotMatch(resetBlockMatch[0], /setDraft\(\{\s*start\s*:\s*bounds\.first\s*,\s*end\s*:\s*bounds\.last\s*\}\)/);
});
