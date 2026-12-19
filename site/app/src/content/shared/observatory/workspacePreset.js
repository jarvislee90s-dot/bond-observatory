import { ROUTES } from './workspaceState.js';

export const EXPORT_FORMAT = 'bond_observatory_workspace';

export const SECTION_LABELS = {
  config: '公共配置',
  market: '行情比较',
  chips: '筹码分布',
};

const VALID_SECTIONS = new Set(ROUTES);
const CURVE_PREFIX = 'curve:';
const LANDING_PRIORITY = ['market', 'chips', 'config'];
const LEGEND_MEMBER_KEYS = ['ids', 'members', 'bondIds'];

function isCurveId(id) {
  return typeof id === 'string' && id.startsWith(CURVE_PREFIX);
}

function toArray(value) {
  if (!value) return [];
  if (value instanceof Set) return [...value];
  return Array.isArray(value) ? [...value] : [];
}

function toSet(value) {
  if (value instanceof Set) return value;
  return new Set(Array.isArray(value) ? value : []);
}

function normalizeSections(sections) {
  const result = [];
  const seen = new Set();
  for (const s of ['config', ...toArray(sections)]) {
    if (VALID_SECTIONS.has(s) && !seen.has(s)) {
      seen.add(s);
      result.push(s);
    }
  }
  return result;
}

export function resolveLandingRoute(landingRoute, sections = []) {
  const valid = new Set(toArray(sections).filter(s => VALID_SECTIONS.has(s)));
  if (valid.has(landingRoute)) return landingRoute;
  for (const candidate of LANDING_PRIORITY) {
    if (valid.has(candidate)) return candidate;
  }
  return 'config';
}

export function buildWorkspacePayload({
  name,
  note = '',
  sections = ['config'],
  landingRoute,
  config = {},
  market,
  chips,
  bondNameMap,
} = {}) {
  const normalizedName = String(name ?? '').trim();
  const normalizedNote = typeof note === 'string' ? note : String(note ?? '');
  const normalizedSections = normalizeSections(sections);
  const resolvedLandingRoute = resolveLandingRoute(landingRoute, normalizedSections);

  const ids = toArray(config?.ids);
  const hidden = toArray(config?.hidden);
  const start = config?.start ?? '';
  const end = config?.end ?? '';

  const snapshot = {
    config: { ids, hidden, start, end },
  };
  const includeMarket = normalizedSections.includes('market');
  const includeChips = normalizedSections.includes('chips');
  if (includeMarket) snapshot.market = market ?? {};
  if (includeChips) snapshot.chips = chips ?? {};

  const bondIds = [];
  let curveCount = 0;
  for (const id of ids) {
    if (isCurveId(id)) {
      curveCount += 1;
    } else {
      bondIds.push(id);
    }
  }

  const bondCodesPreview = bondIds.slice(0, 20).map(id => {
    const label = bondNameMap instanceof Map ? bondNameMap.get(id) : bondNameMap?.[id];
    return label ? `${id} ${label}` : id;
  });

  const summary = {
    bondCount: bondIds.length,
    curveCount,
    bondCodesPreview,
    dateRange: { start, end },
    chipGroupCount: includeChips ? (chips?.groups?.length ?? 0) : 0,
    legendGroupCount: includeMarket ? (market?.legendDefinitions?.length ?? 0) : 0,
  };

  return {
    name: normalizedName,
    note: normalizedNote,
    sections: normalizedSections,
    landingRoute: resolvedLandingRoute,
    summary,
    snapshot,
  };
}

export function sanitizeWorkspaceSnapshot(snapshot = {}, availableBondIds = [], availableCurveIds = []) {
  const bondSet = toSet(availableBondIds);
  const curveSet = toSet(availableCurveIds);
  const missingBondSet = new Set();
  const missingCurveSet = new Set();

  const isValidId = id => {
    if (typeof id !== 'string' || !id) return false;
    if (isCurveId(id)) {
      if (curveSet.has(id)) return true;
      missingCurveSet.add(id);
      return false;
    }
    if (bondSet.has(id)) return true;
    missingBondSet.add(id);
    return false;
  };

  const rawConfig = snapshot?.config ?? {};
  const nextConfig = {
    ...rawConfig,
    ids: toArray(rawConfig.ids).filter(isValidId),
    hidden: toArray(rawConfig.hidden).filter(isValidId),
  };

  const nextSnapshot = { ...snapshot, config: nextConfig };

  if (snapshot?.market && typeof snapshot.market === 'object') {
    const nextMarket = { ...snapshot.market };

    if (Array.isArray(snapshot.market.legendDefinitions)) {
      nextMarket.legendDefinitions = snapshot.market.legendDefinitions.reduce((acc, def) => {
        if (!def || typeof def !== 'object') return acc;
        const nextDef = { ...def };
        let hadMemberList = false;
        let hadAnyMember = false;
        let remainingAny = false;

        for (const key of LEGEND_MEMBER_KEYS) {
          if (Array.isArray(def[key])) {
            hadMemberList = true;
            if (def[key].length > 0) hadAnyMember = true;
            const filtered = def[key].filter(item => {
              const id = typeof item === 'string' ? item : item?.id;
              return isValidId(id);
            });
            if (filtered.length > 0) remainingAny = true;
            nextDef[key] = filtered;
          }
        }

        if (!hadMemberList || !hadAnyMember || remainingAny) {
          acc.push(nextDef);
        }
        return acc;
      }, []);
    }

    if (snapshot.market.compare && typeof snapshot.market.compare === 'object') {
      const c = snapshot.market.compare;
      const nextCompare = { ...c };
      const checkCompareEndpoint = raw => {
        if (typeof raw !== 'string' || !raw) return '';
        const bondId = raw.split('|')[0];
        return bondId && isValidId(bondId) ? raw : '';
      };
      if ('a' in c) nextCompare.a = c.a && isValidId(c.a) ? c.a : '';
      if ('left' in c) nextCompare.left = checkCompareEndpoint(c.left);
      if ('right' in c) nextCompare.right = checkCompareEndpoint(c.right);
      if (Array.isArray(c.selected)) nextCompare.selected = c.selected.filter(isValidId);
      nextMarket.compare = nextCompare;
    }

    nextSnapshot.market = nextMarket;
  }

  if (snapshot?.chips && typeof snapshot.chips === 'object') {
    const nextChips = { ...snapshot.chips };
    if ('selected' in snapshot.chips) {
      nextChips.selected =
        snapshot.chips.selected && isValidId(snapshot.chips.selected)
          ? snapshot.chips.selected
          : '';
    }
    if (Array.isArray(snapshot.chips.groups)) {
      nextChips.groups = snapshot.chips.groups.map(group => {
        if (!group || typeof group !== 'object') return group;
        return Array.isArray(group.ids)
          ? { ...group, ids: group.ids.filter(isValidId) }
          : { ...group };
      });
    }
    nextSnapshot.chips = nextChips;
  }

  return {
    snapshot: nextSnapshot,
    missingBondIds: [...missingBondSet],
    missingCurveIds: [...missingCurveSet],
  };
}

export function filterWorkspaces(items, query) {
  const list = Array.isArray(items) ? items : [];
  const q = String(query ?? '').trim().toLowerCase();
  if (!q) return list;

  return list.filter(item => {
    if (!item || typeof item !== 'object') return false;
    if (String(item.name ?? '').toLowerCase().includes(q)) return true;
    if (String(item.note ?? '').toLowerCase().includes(q)) return true;
    const preview = Array.isArray(item.summary?.bondCodesPreview)
      ? item.summary.bondCodesPreview
      : [];
    if (preview.some(code => String(code ?? '').toLowerCase().includes(q))) return true;
    const fallbackIds = Array.isArray(item.snapshot?.config?.ids)
      ? item.snapshot.config.ids
      : [];
    return fallbackIds.some(id => String(id ?? '').toLowerCase().includes(q));
  });
}

export function wrapWorkspaceExport(workspace = {}) {
  const { name, note, sections, landingRoute, summary, snapshot } = workspace;
  return {
    format: EXPORT_FORMAT,
    version: 1,
    exportedAt: new Date().toISOString(),
    workspace: {
      name,
      note,
      sections,
      landingRoute,
      summary,
      snapshot,
    },
  };
}

export function parseWorkspaceImport(rawTextOrObject) {
  let data = rawTextOrObject;
  if (typeof rawTextOrObject === 'string') {
    try {
      data = JSON.parse(rawTextOrObject);
    } catch {
      throw new Error('导入失败：不是有效的 JSON 文件');
    }
  }

  if (!data || typeof data !== 'object') {
    throw new Error('导入失败：文件格式无效');
  }
  if (data.format !== EXPORT_FORMAT) {
    throw new Error(`导入失败：不支持的文件格式（需为 ${EXPORT_FORMAT}）`);
  }
  if (data.version !== 1) {
    throw new Error('导入失败：不支持的工作台导出版本（需为 version 1）');
  }

  const ws = data.workspace;
  if (!ws || typeof ws !== 'object') {
    throw new Error('导入失败：缺少 workspace 对象');
  }
  if (typeof ws.name !== 'string' || !ws.name.trim()) {
    throw new Error('导入失败：工作台名称不能为空');
  }
  if (!ws.snapshot?.config || typeof ws.snapshot.config !== 'object') {
    throw new Error('导入失败：缺少有效的 snapshot.config 配置');
  }

  const { name, note, sections, landingRoute, summary, snapshot } = ws;
  return {
    name: name.trim(),
    note: typeof note === 'string' ? note : '',
    sections: normalizeSections(sections),
    landingRoute: resolveLandingRoute(landingRoute, normalizeSections(sections)),
    summary,
    snapshot,
  };
}
