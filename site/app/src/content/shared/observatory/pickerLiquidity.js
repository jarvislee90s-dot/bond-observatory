export function liquidityMetrics(items, data, start, end, metric) {
  const byBond = new Map();
  for (const row of data.liquidity || []) {
    if (!byBond.has(row.id)) byBond.set(row.id, new Map());
    byBond.get(row.id).set(row.date, row);
  }
  const result = new Map();
  for (const item of items) {
    if (item.kind === 'curve') continue;
    const market = item.id.split('.').at(-1);
    const days = (data.calendar?.[market] || []).filter(day => day >= start && day <= end).sort();
    const open = new Set(days);
    const closed = new Set(data.closedCalendar?.[market] || []);
    const rows = byBond.get(item.id) || new Map();
    const facts = [...rows.values()].filter(row => row.date >= start && row.date <= end && !closed.has(row.date));
    const valid = facts.filter(row => Number.isFinite(row.face) && row.faceStatus === 'valid');
    const sum = valid.reduce((total, row) => total + row.face, 0);
    const traded = facts.filter(row => row.hasTrade || row.face > 0);
    const unknownCalendarTrades = traded.filter(row => !open.has(row.date)).length;
    const last = days.at(-1);
    const balance = last ? rows.get(last)?.balance : null;
    const hasTradeEvidence = facts.some(row => row.hasTrade || row.face > 0 || row.faceStatus === 'confirmed_empty');
    const value = metric === 'face' ? (valid.length ? sum : null)
      : metric === 'days' ? (days.length && hasTradeEvidence ? traded.length : null)
      : (valid.length && balance > 0 ? 100 * sum / balance : null);
    const amount = sum >= 10000 ? `${(sum / 10000).toFixed(2)} 亿元` : `${sum.toFixed(2)} 万元`;
    const label = value === null ? '缺失' : metric === 'days'
      ? `有成交 ${traded.length} 日 / 本市场开市 ${days.length} 日`
      : metric === 'face' ? amount : `${value.toFixed(2)}%`;
    const count = status => days.filter(day => rows.get(day)?.faceStatus === status).length;
    const unknown = days.filter(day => !['valid','zero_unconfirmed','confirmed_empty'].includes(rows.get(day)?.faceStatus)).length;
    const detail = `已核面额 ${valid.length} 日；确认开市 ${days.length} 日中零待核 ${count('zero_unconfirmed')} 日、DM 已查无返回 ${count('confirmed_empty')} 日、证据未知 ${unknown} 日`
      + (unknownCalendarTrades ? `；另有 ${unknownCalendarTrades} 个实际成交日历待核，分母仅含确认开市日` : '')
      + (metric === 'turnover' && !(balance > 0) ? '；期末已核存量缺失' : '');
    result.set(item.id, {value, label, detail});
  }
  return result;
}

export function sortLiquidity(items, metrics) {
  return [...items].sort((a, b) => {
    const x = metrics.get(a.id)?.value, y = metrics.get(b.id)?.value;
    return x == null ? (y == null ? 0 : 1) : y == null ? -1 : y - x;
  });
}
