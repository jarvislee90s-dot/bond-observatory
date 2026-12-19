// 专题导航与公共配置的共享状态：hash 路由、日期校验、校验边界与公共篮子状态。
export const ROUTES=['config','market','chips'];
export const LEGACY_BOUNDS={first:'2019-01-01',last:'2026-10-31'};
// Legacy export retained for the unchanged pure-model compatibility tests; production defaults
// are supplied asynchronously by adapter.getMeta().
export const DEFAULT_IDS=['149975.SZ','149358.SZ','232480106.IB','232480033.IB','148438.SZ','148775.SZ'];
export const PREVIEW_IDS=['031770014.IB','1528009.IB'];

export function routeFor(hash) {
  const route=String(hash??'').trim().replace(/^#\/?/,'').replace(/\/+$/,'');
  return ROUTES.includes(route)?route:'config';
}

export function isCalendarDate(value) {
  if(!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const parsed=new Date(`${value}T00:00:00Z`);
  return Number.isFinite(parsed.getTime())&&parsed.toISOString().slice(0,10)===value;
}

export function parseDateInput(value) {
  const text=value.trim();
  const compact=/^\d{8}$/.test(text);
  const date=compact?`${text.slice(0,4)}-${text.slice(4,6)}-${text.slice(6)}`:text;
  return isCalendarDate(date)?date:null;
}

export function isValidRange(start,end,bounds=LEGACY_BOUNDS) {
  if(!isCalendarDate(start)||!isCalendarDate(end)||start>end) return false;
  const {first='',last=''}=bounds||{};
  return (!first||start>=first)&&(!last||end<=last);
}

// 校验边界来自发布清单的 dateRange（含两端）；缺失时回退到宽研究窗口。
export function boundsFor(adapter) {
  if(adapter?.preview) return LEGACY_BOUNDS;
  const range=adapter?.dateRange;
  return range&&range.first&&range.last?{first:range.first,last:range.last}:LEGACY_BOUNDS;
}

export function createSharedState({ids=[],hidden=[],bounds=LEGACY_BOUNDS,start=bounds.first,end=bounds.last}={}) {
  return {ids:[...ids],hidden:new Set(hidden),start,end};
}
