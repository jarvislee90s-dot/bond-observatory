/**
 * China-market (Asia/Shanghai, UTC+8) date helpers for ImportPage (B06, B07).
 */

export function chinaTodayIso(now = new Date()) {
  const ms = now.getTime() + 8 * 3600 * 1000;
  const d = new Date(ms);
  const y = d.getUTCFullYear();
  const m = String(d.getUTCMonth() + 1).padStart(2, '0');
  const day = String(d.getUTCDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

export function shiftChinaYears(isoDate, deltaYears) {
  const [yStr, mStr, dStr] = String(isoDate).split('-');
  const targetYear = Number(yStr) + deltaYears;
  const month = Number(mStr);
  const day = Number(dStr);
  // Clamp Feb 29 -> Feb 28 on non-leap target years (never overflow to March 1).
  const isLeap = (targetYear % 4 === 0 && targetYear % 100 !== 0) || targetYear % 400 === 0;
  const clampedDay = month === 2 && day === 29 && !isLeap ? 28 : day;
  return `${String(targetYear).padStart(4, '0')}-${String(month).padStart(2, '0')}-${String(clampedDay).padStart(2, '0')}`;
}

export function defaultChinaOneYearRange(now = new Date()) {
  const end = chinaTodayIso(now);
  return { start: shiftChinaYears(end, -1), end };
}

export function computeLifeCycleRange(confirmedBonds = [], now = new Date()) {
  const today = chinaTodayIso(now);
  const starts = [];
  const maturities = [];
  let hasOpenMaturity = false;
  for (const bond of confirmedBonds) {
    const s = bond?.issue_date || bond?.interest_start || bond?.list_date;
    if (typeof s === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(s)) starts.push(s);
    const m = bond?.maturity_date;
    if (typeof m === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(m)) maturities.push(m);
    else hasOpenMaturity = true;
  }
  const start = starts.length ? starts.sort()[0] : shiftChinaYears(today, -1);
  let end = today;
  if (!hasOpenMaturity && maturities.length) {
    const maxMat = maturities.sort()[maturities.length - 1];
    if (maxMat < today) end = maxMat;
  }
  return { start: start <= end ? start : end, end };
}
