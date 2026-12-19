import test from 'node:test';
import assert from 'node:assert/strict';
import {
  NICE_STEPS,
  chooseNiceBinWidth,
  buildNicePriceAxis,
  formatPriceTick,
  chipBins,
  computeChipStats,
  computeFocusedPriceBounds,
  bucketChipAge,
} from '../src/content/shared/observatory/chipsModel.js';

test('chooseNiceBinWidth selects a step from NICE_STEPS and respects manual override', () => {
  const step = chooseNiceBinWidth(99.1, 102.8);
  assert.ok(NICE_STEPS.includes(step));
  assert.equal(step, 0.25);

  assert.equal(chooseNiceBinWidth(100, 100), 0.5);
  assert.equal(chooseNiceBinWidth(99.1, 102.8, 0.1), 0.1);
});

test('buildNicePriceAxis aligns bounds to clean grid without floating-point noise', () => {
  const axis = buildNicePriceAxis(99.12, 101.86, 0.5);
  assert.equal(axis.axisMin, 99);
  assert.equal(axis.axisMax, 102);
  assert.equal(axis.ticks[0], 99);
  assert.equal(axis.ticks.at(-1), 102);
  assert.equal(formatPriceTick(99.5, 0.5), '99.5');
  assert.equal(formatPriceTick(100, 1), '100.0');
  assert.equal(formatPriceTick(99.25, 0.25), '99.25');

  // Single-price edge case expands around the price.
  const single = buildNicePriceAxis(100, 100, 0.5);
  assert.ok(single.axisMin < 100 && single.axisMax > 100);
});

test('computeChipStats computes VWAP, peak bin, 90% range, and profit share accurately', () => {
  const rows = [
    { id: 'A', date: '2026-12-01', price: 99.0, face: 1000 },
    { id: 'A', date: '2026-12-02', price: 100.0, face: 3000 },
    { id: 'A', date: '2026-12-03', price: 101.0, face: 1000 },
  ];
  const bins = chipBins(rows, 0.5, '2026-12-03');
  const stats = computeChipStats(rows, bins, 100.0);

  assert.equal(stats.totalFaceWan, 5000);
  assert.equal(stats.vwap, 100.0);
  assert.equal(stats.peakBin.low, 100);
  assert.equal(stats.peakBin.high, 100.5);
  assert.equal(stats.peakBin.sharePct, 60);
  assert.ok(stats.range90[0] >= 99.0 && stats.range90[1] <= 101.0);
  assert.equal(stats.profitSharePct, 80);

  // Missing reference price yields null profitSharePct.
  const noRef = computeChipStats(rows, bins, null);
  assert.equal(noRef.profitSharePct, null);
});

test('computeFocusedPriceBounds trims extreme outliers without hiding them in full mode', () => {
  const rows = [
    { id: 'A', date: '2026-12-01', price: 75.0, face: 10 },
    { id: 'A', date: '2026-12-02', price: 100.0, face: 5000 },
    { id: 'A', date: '2026-12-03', price: 100.5, face: 5000 },
    { id: 'A', date: '2026-12-04', price: 120.0, face: 10 },
  ];
  const focused = computeFocusedPriceBounds(rows);
  assert.ok(focused.min >= 99.5 && focused.max <= 101.0);
});

test('bucketChipAge partitions into short/medium/long summing to 100%', () => {
  const rows = [
    { id: 'A', date: '2026-12-18', face: 200 }, // 0 days -> short
    { id: 'A', date: '2026-12-13', face: 300 }, // 5 days -> short
    { id: 'A', date: '2026-12-08', face: 500 }, // 10 days -> medium
    { id: 'A', date: '2026-11-10', face: 1000 }, // 38 days -> long
  ];
  const age = bucketChipAge(rows, '2026-12-18');
  assert.equal(age.shortFace, 500);
  assert.equal(age.mediumFace, 500);
  assert.equal(age.longFace, 1000);
  assert.equal(age.shortPct + age.mediumPct + age.longPct, 100);
  assert.equal(age.shortPct, 25);
  assert.equal(age.mediumPct, 25);
  assert.equal(age.longPct, 50);
});
