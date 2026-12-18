import test from 'node:test';
import assert from 'node:assert/strict';
import {
  BOND_SHEETS, PUBLIC_SHEETS, TABLE_COLUMNS, applicability, columnsFor, describeValue,
  formatNumber, headerText, isDateFiltered, resolveColumns, unionFields, validateRangeDraft,
} from '../src/content/shared/workbook/workbookModel.js';

test('six fixed bond worksheets and three public tables are exposed in order', () => {
  assert.deepEqual(BOND_SHEETS.map(sheet => sheet.key), [
    'bonds', 'dm_valuations', 'dm_trades', 'wind_interbank_daily', 'dm_exchange_daily', 'historical_outstanding',
  ]);
  assert.deepEqual(PUBLIC_SHEETS.map(sheet => sheet.key), ['market_calendar', 'curve_registry', 'benchmark_curves']);
  for (const sheet of [...BOND_SHEETS, ...PUBLIC_SHEETS]) assert.ok(TABLE_COLUMNS[sheet.table]?.length, sheet.table);
});

test('market applicability marks venue tables instead of faking empty rows', () => {
  assert.equal(applicability('wind_interbank_daily', 'IB').applicable, true);
  assert.equal(applicability('wind_interbank_daily', 'SH').applicable, false);
  assert.match(applicability('wind_interbank_daily', 'SH').reason, /银行间/);
  assert.equal(applicability('dm_exchange_daily', 'SZ').applicable, true);
  assert.equal(applicability('dm_exchange_daily', 'IB').applicable, false);
  assert.match(applicability('dm_exchange_daily', 'IB').reason, /交易所/);
  // The generic tables apply everywhere, and an unknown market never blocks a load.
  for (const table of ['bonds', 'dm_valuations', 'dm_trades', 'historical_outstanding']) {
    assert.equal(applicability(table, 'IB').applicable, true, table);
    assert.equal(applicability(table, 'SH').applicable, true, table);
  }
  // An unknown market is never assumed applicable: silently querying a venue table would
  // present an empty result as real data.
  assert.equal(applicability('wind_interbank_daily', '').applicable, false);
  assert.equal(applicability('wind_interbank_daily', '', {marketKnown: false}).unknownMarket, true);
  assert.match(applicability('dm_exchange_daily', '', {marketKnown: false}).reason, /市场信息尚未读取/);
  // Generic tables never depend on the market at all.
  assert.equal(applicability('dm_valuations', '', {marketKnown: false}).applicable, true);
});

test('date filtering is off for bond essentials and curve registry only', () => {
  assert.equal(isDateFiltered('bonds'), false);
  assert.equal(isDateFiltered('curve_registry'), false);
  for (const table of ['dm_valuations', 'dm_trades', 'wind_interbank_daily', 'dm_exchange_daily', 'historical_outstanding', 'market_calendar', 'benchmark_curves']) {
    assert.equal(isDateFiltered(table), true, table);
  }
});

test('headers carry units and switch to raw field names on demand', () => {
  const cleanPrice = columnsFor('dm_valuations').find(column => column.field === 'clean_price');
  assert.equal(headerText(cleanPrice, false), '净价');
  assert.equal(headerText(cleanPrice, true), 'clean_price');
  const yieldColumn = columnsFor('dm_valuations').find(column => column.field === 'ytm_pct');
  assert.equal(headerText(yieldColumn, false), '到期收益率(%)');
});

test('empty values render an em dash while real zeros render zero', () => {
  assert.equal(describeValue(null).text, '—');
  assert.equal(describeValue(undefined).text, '—');
  assert.equal(describeValue('').text, '—');
  assert.equal(describeValue(0).text, '0');
  assert.equal(describeValue(0, {kind: 'number'}).text, '0');
  assert.equal(describeValue(1549, {kind: 'number'}).text, '1,549');
  assert.equal(describeValue(99.714288, {kind: 'number'}).text, '99.7143');
  assert.equal(describeValue(99.714288, {kind: 'number'}, {fullPrecision: true}).text, '99.714288');
});

test('Wind status and approximate outstanding keep their own labels', () => {
  assert.deepEqual(describeValue('NO_TRADE', {kind: 'wind-status'}), {text: 'NO_TRADE（已查无成交）', tone: 'neutral'});
  assert.deepEqual(describeValue('OK', {kind: 'wind-status'}), {text: 'OK', tone: 'ok'});
  assert.deepEqual(describeValue(1, {kind: 'approx'}), {text: 'DM 近似', tone: 'warn'});
  assert.deepEqual(describeValue(0, {kind: 'approx'}), {text: '精确', tone: 'ok'});
  assert.equal(describeValue(1, {kind: 'boolean'}).text, '是');
  assert.equal(describeValue(0, {kind: 'boolean'}).text, '否');
});

test('resolveColumns keeps curated order and appends unknown fields', () => {
  const rows = [{trade_date: '2026-11-02', clean_price: 99.7, surprise_field: 'x'}];
  const columns = resolveColumns('dm_valuations', rows);
  assert.equal(columns[0].field, 'trade_date');
  assert.equal(columns.at(-1).field, 'surprise_field');
  // The curated list is identical for an empty page, so headers never depend on data.
  assert.deepEqual(resolveColumns('dm_valuations', []), columnsFor('dm_valuations'));
  assert.deepEqual(unionFields([{a: 1}, {b: 2, a: 3}]), ['a', 'b']);
  assert.equal(formatNumber(Number.NaN), null);
});

test('range validation rejects invalid, reversed and out-of-bounds drafts', () => {
  const bounds = {first: '2025-01-01', last: '2027-12-31'};
  assert.deepEqual(validateRangeDraft({start: '2026-01-04', end: '2026-01-06'}, bounds), {ok: true, start: '2026-01-04', end: '2026-01-06'});
  // Compact input is parsed, but the applied value is always ISO.
  assert.deepEqual(validateRangeDraft({start: '20260104', end: '20260106'}, bounds), {ok: true, start: '2026-01-04', end: '2026-01-06'});
  assert.equal(validateRangeDraft({start: '2026-01-06', end: '2026-01-04'}, bounds).ok, false);
  assert.match(validateRangeDraft({start: '2026-01-06', end: '2026-01-04'}, bounds).error, /开始日期须早于或等于结束日期/);
  assert.equal(validateRangeDraft({start: '2026-02-30', end: '2026-03-01'}, bounds).ok, false);
  assert.equal(validateRangeDraft({start: '', end: '2026-03-01'}, bounds).ok, false);
  assert.match(validateRangeDraft({start: '2024-12-31', end: '2026-03-01'}, bounds).error, /可选日期为 2025-01-01 至 2027-12-31/);
});
