import {remainingAt} from './selection.js';

// Group membership is computed from visible bonds, never from chart series.
export function matchesLegendGroup(bond, group, tenorDate) {
  if (bond.kind === 'curve') return false;
  const market = (bond.code || bond.id || '').split('.').at(-1).toUpperCase();
  if (group.venue === '银行间' && market !== 'IB') return false;
  if (group.venue === '交易所' && !['SH','SZ','BJ'].includes(market)) return false;
  if (group.issueMethod && bond.issueMethod !== group.issueMethod) return false;
  if (group.issuer && bond.issuer !== group.issuer) return false;
  if (group.tenorDirection) {
    const years = remainingAt(bond, tenorDate), threshold = Number(group.tenorYears);
    if (years == null || group.tenorYears === '' || group.tenorYears == null || !Number.isInteger(threshold) || threshold < 0) return false;
    if (group.tenorDirection === 'lt' ? years >= threshold : years < threshold) return false;
  }
  return true;
}
export function legendGroupMembers(bonds, groups, tenorDate) {
  return groups.map(group => ({...group, members:[...new Map(bonds.filter(bond => matchesLegendGroup(bond, group, tenorDate)).map(bond => [bond.id,bond])).values()]}));
}
