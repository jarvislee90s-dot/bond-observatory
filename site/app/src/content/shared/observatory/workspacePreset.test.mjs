import assert from 'node:assert/strict';
import test from 'node:test';
import { createSharedState } from './workspaceState.js';
import {
  EXPORT_FORMAT,
  SECTION_LABELS,
  buildWorkspacePayload,
  filterWorkspaces,
  parseWorkspaceImport,
  resolveLandingRoute,
  sanitizeWorkspaceSnapshot,
  wrapWorkspaceExport,
} from './workspacePreset.js';

test('exports constants with expected values', () => {
  assert.equal(EXPORT_FORMAT, 'bond_observatory_workspace');
  assert.deepEqual(SECTION_LABELS, {
    config: '公共配置',
    market: '行情比较',
    chips: '筹码分布',
  });
});

test('resolveLandingRoute keeps valid route and falls back market > chips > config', () => {
  assert.equal(resolveLandingRoute('chips', ['config', 'market', 'chips']), 'chips');
  assert.equal(resolveLandingRoute('market', ['config', 'market']), 'market');
  assert.equal(resolveLandingRoute('chips', ['config', 'market']), 'market');
  assert.equal(resolveLandingRoute('market', ['config', 'chips']), 'chips');
  assert.equal(resolveLandingRoute('market', ['config']), 'config');
  assert.equal(resolveLandingRoute('unknown', []), 'config');
});

test('buildWorkspacePayload builds full payload with summary counts', () => {
  const payload = buildWorkspacePayload({
    name: '  测试工作台  ',
    sections: ['market', 'chips', 'market', 'invalid'],
    landingRoute: 'chips',
    config: {
      ids: ['012680492.IB', '232480106.IB', 'curve:CDB10Y'],
      hidden: new Set(['232480106.IB']),
      start: '2024-01-01',
      end: '2024-12-31',
    },
    market: {
      legendDefinitions: [{ id: 'g1', name: '银行间' }, { id: 'g2', name: '交易所' }],
      compare: { a: '012680492.IB', selected: ['232480106.IB'], left: '012680492.IB', right: '232480106.IB' },
    },
    chips: {
      selected: '012680492.IB',
      groups: [{ id: 'cg1', name: '组1', ids: ['012680492.IB'] }],
    },
  });

  assert.equal(payload.name, '测试工作台');
  assert.equal(payload.note, '');
  assert.deepEqual(payload.sections, ['config', 'market', 'chips']);
  assert.equal(payload.landingRoute, 'chips');
  assert.deepEqual(payload.snapshot.config.hidden, ['232480106.IB']);
  assert.deepEqual(payload.snapshot.config.ids, ['012680492.IB', '232480106.IB', 'curve:CDB10Y']);
  assert.ok(payload.snapshot.market);
  assert.ok(payload.snapshot.chips);
  assert.deepEqual(payload.summary, {
    bondCount: 2,
    curveCount: 1,
    bondCodesPreview: ['012680492.IB', '232480106.IB'],
    dateRange: { start: '2024-01-01', end: '2024-12-31' },
    chipGroupCount: 1,
    legendGroupCount: 2,
  });
});

test('buildWorkspacePayload omits unselected market/chips and zeroes their counts', () => {
  const payload = buildWorkspacePayload({
    name: '仅配置',
    note: '只存篮子',
    sections: ['config'],
    landingRoute: 'market',
    config: {
      ids: ['012680492.IB', 'curve:CDB5Y'],
      hidden: ['curve:CDB5Y'],
      start: '2025-01-01',
      end: '2025-06-30',
    },
    market: { legendDefinitions: [{ id: 'g1', name: '银行间' }] },
    chips: { groups: [{ id: 'cg1', ids: ['012680492.IB'] }] },
  });

  assert.deepEqual(payload.sections, ['config']);
  assert.equal(payload.landingRoute, 'config');
  assert.equal('market' in payload.snapshot, false);
  assert.equal('chips' in payload.snapshot, false);
  assert.equal(payload.summary.bondCount, 1);
  assert.equal(payload.summary.curveCount, 1);
  assert.equal(payload.summary.chipGroupCount, 0);
  assert.equal(payload.summary.legendGroupCount, 0);
});

test('sanitizeWorkspaceSnapshot cascades deleted bond and curve without mutating input', () => {
  const input = {
    config: {
      ids: ['012680492.IB', '232480106.IB', 'curve:CDB10Y', 'curve:OLD'],
      hidden: ['012680492.IB', '232480106.IB', 'curve:OLD'],
      start: '2024-01-01',
      end: '2024-12-31',
    },
    market: {
      legendDefinitions: [
        { id: 'rule-only', name: '银行间', venue: '银行间' },
        { id: 'only-deleted', name: '已删券组', ids: ['012680492.IB'] },
        { id: 'mixed', name: '混合组', members: ['012680492.IB', '232480106.IB'] },
        { id: 'bond-ids', name: '债券组', bondIds: ['012680492.IB', '232480106.IB'] },
      ],
      compare: {
        a: '012680492.IB',
        selected: ['012680492.IB', '232480106.IB'],
        left: '012680492.IB',
        right: '232480106.IB',
      },
    },
    chips: {
      selected: '012680492.IB',
      groups: [
        { id: 'g1', name: '分组A', ids: ['012680492.IB', '232480106.IB'] },
        { id: 'g2', name: '分组B', ids: ['012680492.IB'] },
      ],
    },
  };
  const originalJson = JSON.stringify(input);

  const { snapshot, missingBondIds, missingCurveIds } = sanitizeWorkspaceSnapshot(
    input,
    new Set(['232480106.IB']),
    ['curve:CDB10Y'],
  );

  assert.equal(JSON.stringify(input), originalJson);
  assert.deepEqual(missingBondIds, ['012680492.IB']);
  assert.deepEqual(missingCurveIds, ['curve:OLD']);
  assert.deepEqual(snapshot.config.ids, ['232480106.IB', 'curve:CDB10Y']);
  assert.deepEqual(snapshot.config.hidden, ['232480106.IB']);
  assert.deepEqual(snapshot.market.legendDefinitions, [
    { id: 'rule-only', name: '银行间', venue: '银行间' },
    { id: 'mixed', name: '混合组', members: ['232480106.IB'] },
    { id: 'bond-ids', name: '债券组', bondIds: ['232480106.IB'] },
  ]);
  assert.deepEqual(snapshot.market.compare, {
    a: '',
    selected: ['232480106.IB'],
    left: '',
    right: '232480106.IB',
  });
  assert.equal(snapshot.chips.selected, '');
  assert.deepEqual(snapshot.chips.groups, [
    { id: 'g1', name: '分组A', ids: ['232480106.IB'] },
    { id: 'g2', name: '分组B', ids: [] },
  ]);
});

test('sanitizeWorkspaceSnapshot handles composite compare.left/right keys', () => {
  const input = {
    config: {
      ids: ['102381742.IB', '232480106.IB', '012680492.IB'],
      hidden: [],
      start: '2024-01-01',
      end: '2024-12-31',
    },
    market: {
      compare: {
        a: '102381742.IB',
        selected: ['232480106.IB'],
        left: '102381742.IB|valuation',
        right: '012680492.IB|trade',
      },
    },
  };

  const result = sanitizeWorkspaceSnapshot(
    input,
    ['102381742.IB', '232480106.IB'],
    [],
  );

  assert.deepEqual(result.missingBondIds, ['012680492.IB']);
  assert.equal(result.snapshot.market.compare.left, '102381742.IB|valuation');
  assert.equal(result.snapshot.market.compare.right, '');

  const bareResult = sanitizeWorkspaceSnapshot(
    {
      config: { ids: ['232480106.IB'], hidden: [], start: '2024-01-01', end: '2024-12-31' },
      market: { compare: { left: '232480106.IB', right: '012680492.IB' } },
    },
    ['232480106.IB'],
    [],
  );
  assert.equal(bareResult.snapshot.market.compare.left, '232480106.IB');
  assert.equal(bareResult.snapshot.market.compare.right, '');
  assert.deepEqual(bareResult.missingBondIds, ['012680492.IB']);
});

test('sanitizeWorkspaceSnapshot handles all bonds missing without throwing', () => {
  const input = {
    config: {
      ids: ['012680492.IB', '232480106.IB'],
      hidden: ['012680492.IB'],
      start: '2024-01-01',
      end: '2024-12-31',
    },
    market: {
      compare: { a: '012680492.IB', selected: ['232480106.IB'], left: '012680492.IB', right: '232480106.IB' },
    },
    chips: {
      selected: '232480106.IB',
      groups: [{ id: 'g1', ids: ['012680492.IB', '232480106.IB'] }],
    },
  };

  const result = sanitizeWorkspaceSnapshot(input, [], []);
  assert.deepEqual(result.missingBondIds, ['012680492.IB', '232480106.IB']);
  assert.deepEqual(result.missingCurveIds, []);
  assert.deepEqual(result.snapshot.config.ids, []);
  assert.deepEqual(result.snapshot.config.hidden, []);
  assert.deepEqual(result.snapshot.market.compare, { a: '', selected: [], left: '', right: '' });
  assert.equal(result.snapshot.chips.selected, '');
  assert.deepEqual(result.snapshot.chips.groups[0].ids, []);
});

test('filterWorkspaces matches name, note, bondCodesPreview and fallback config.ids case-insensitively', () => {
  const items = [
    { id: '1', name: '银行间久期', note: '重点观察', summary: { bondCodesPreview: ['012680492.IB'] } },
    { id: '2', name: '交易所波段', note: 'SH 活跃券', snapshot: { config: { ids: ['149975.SZ'] } } },
  ];

  assert.equal(filterWorkspaces(items, '').length, 2);
  assert.equal(filterWorkspaces(items, '   ').length, 2);
  assert.deepEqual(filterWorkspaces(items, '久期').map(i => i.id), ['1']);
  assert.deepEqual(filterWorkspaces(items, 'sh 活跃').map(i => i.id), ['2']);
  assert.deepEqual(filterWorkspaces(items, '012680492.ib').map(i => i.id), ['1']);
  assert.deepEqual(filterWorkspaces(items, '149975.sz').map(i => i.id), ['2']);
  assert.deepEqual(filterWorkspaces(items, 'nope'), []);
});

test('wrapWorkspaceExport and parseWorkspaceImport round-trip and validate errors', () => {
  const workspace = {
    id: 'ws-1',
    createdAt: '2026-01-01T00:00:00Z',
    updatedAt: '2026-01-02T00:00:00Z',
    ...buildWorkspacePayload({
      name: '导出测试',
      note: '备注',
      sections: ['config', 'market'],
      landingRoute: 'market',
      config: { ids: ['232480106.IB'], hidden: [], start: '2024-01-01', end: '2024-06-30' },
      market: { legendDefinitions: [] },
    }),
  };

  const wrapped = wrapWorkspaceExport(workspace);
  assert.equal(wrapped.format, EXPORT_FORMAT);
  assert.equal(wrapped.version, 1);
  assert.ok(typeof wrapped.exportedAt === 'string' && wrapped.exportedAt.length > 0);
  assert.equal('id' in wrapped.workspace, false);
  assert.equal('createdAt' in wrapped.workspace, false);
  assert.equal('updatedAt' in wrapped.workspace, false);

  const parsedFromObj = parseWorkspaceImport(wrapped);
  assert.equal(parsedFromObj.name, '导出测试');
  assert.deepEqual(parsedFromObj.snapshot.config.ids, ['232480106.IB']);

  const parsedFromStr = parseWorkspaceImport(JSON.stringify(wrapped));
  assert.equal(parsedFromStr.name, '导出测试');

  assert.throws(() => parseWorkspaceImport('{bad json'), /JSON/);
  assert.throws(() => parseWorkspaceImport({ ...wrapped, format: 'other' }), /格式/);
  assert.throws(() => parseWorkspaceImport({ ...wrapped, version: 2 }), /版本/);
  assert.throws(() => parseWorkspaceImport({ ...wrapped, workspace: { ...wrapped.workspace, name: '   ' } }), /名称/);
  assert.throws(() => parseWorkspaceImport({ ...wrapped, workspace: { ...wrapped.workspace, snapshot: {} } }), /config/);
});

test('createSharedState preserves hidden ids as a Set', () => {
  const state = createSharedState({ ids: ['A', 'B'], hidden: ['A'] });
  assert.deepEqual(state.ids, ['A', 'B']);
  assert.equal(state.hidden instanceof Set, true);
  assert.equal(state.hidden.has('A'), true);
  assert.equal(state.hidden.has('B'), false);
});
