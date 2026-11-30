export function initialTerm(item) {
  const raw=item.windRaw;
  const years=Array.isArray(raw)?raw[0]:raw?.issueYears;
  const structure=String((Array.isArray(raw)?raw[1]:raw?.structure)??'').trim().toUpperCase();
  if (/^\d+(?:\.\d+)?\+N$/.test(structure)||/永续|无固定期限/.test(item.type||'')) return `无固定期限${structure.endsWith('+N')?`（${structure}）`:''}`;
  if (Number(years)>0&&Number.isFinite(Number(years))) return `${Number(years)}Y${/^\d+(?:\.\d+)?\+\d+(?:\.\d+)?$/.test(structure)?`（${structure}）`:''}`;
  return '待核';
}
