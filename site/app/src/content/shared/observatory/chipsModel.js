const key = row => `${row.id}\u0000${row.date}`;
const validRef = ref => ref && typeof ref.file === 'string' && ref.file && typeof ref.sha256 === 'string' && ref.sha256;
const sameSource = (a,b) => validRef(a) && validRef(b) && a.file === b.file && a.sha256 === b.sha256;
const equalNumber = (a,b) => Number.isFinite(a) && Number.isFinite(b) && Math.abs(a-b)<=1e-9*Math.max(1,Math.abs(a),Math.abs(b));
const unique = rows => [...new Map(rows.map(row=>[JSON.stringify(row),row])).values()];
const dailyFields = {
  'Wind 日成交均价':{price:['avg_price','avg_price1'],face:['volume_face','volume_face10000'],label:'Wind 日度近似'},
  'DM 日成交均价':{price:['dm_daily_avg_price'],face:['dm_daily_face'],label:'DM 逐笔汇总'},
};

export function clampChipWindow(window, start, end) {
  if (window.end < start || window.start > end) return {start,end};
  const from = Math.max(Date.parse(start),Math.min(Date.parse(end),Date.parse(window.start)||Date.parse(start)));
  const to = Math.max(from,Math.min(Date.parse(end),Date.parse(window.end)||Date.parse(end)));
  return {start:new Date(from).toISOString().slice(0,10),end:new Date(to).toISOString().slice(0,10)};
}

export function chipExtent(rows, field) {
  let min=Infinity,max=-Infinity;
  for (const row of rows) { const v=row[field]; if(Number.isFinite(v)){if(v<min)min=v;if(v>max)max=v;} }
  return {min,max};
}

// A daily summary is a single approximation, never a sum of duplicate records.
export function pairChipDays(data, ids, start, end) {
  const selected = new Set(ids), prices = new Map(), quantities = new Map();
  const accept = row => selected.has(row.id) && row.date >= start && row.date <= end;
  for (const row of data.observations || []) if (accept(row) && row.kind === 'dailySummary' && row.price>0 && dailyFields[row.basis]?.price.includes(row.source?.字段) && equalNumber(row.source.值,row.price)) {
    const k=key(row); (prices.get(k) || (prices.set(k,[]),prices.get(k))).push(row);
  }
  for (const row of data.quantities || []) if (accept(row) && Number.isFinite(row.face) && row.face > 0) {
    const k=key(row); (quantities.get(k) || (quantities.set(k,[]),quantities.get(k))).push(row);
  }
  const result=[];
  for (const [k,ps] of prices) {
    const p=unique(ps), q=unique(quantities.get(k)||[]);
    if(p.length!==1 || q.length!==1) continue;
    const fields=dailyFields[p[0].basis];
    const refs=(q[0].sourceRefs||[]).filter(ref=>fields.face.includes(ref.字段));
    if(refs.length!==1 || !equalNumber(refs[0].值,q[0].face) || !sameSource(p[0].source,refs[0])) continue;
    result.push({id:p[0].id,date:p[0].date,price:p[0].price,face:q[0].face,priceSource:p[0].source,faceSource:refs[0],label:fields.label});
  }
  return result.sort((a,b)=>a.date.localeCompare(b.date)||a.id.localeCompare(b.id));
}

export const NICE_STEPS = [0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10];
const DAY_MS = 86400000;
const roundGrid = value => Number((Math.round(value * 1e9) / 1e9).toFixed(9));

export function chooseNiceBinWidth(minPrice, maxPrice, manualWidth = null) {
  if (manualWidth !== null && manualWidth !== '' && Number.isFinite(Number(manualWidth)) && Number(manualWidth) > 0) {
    return Number(manualWidth);
  }
  if (!Number.isFinite(minPrice) || !Number.isFinite(maxPrice)) return 0.5;
  const span = maxPrice - minPrice;
  if (span <= 0) return 0.5;
  let bestStep = NICE_STEPS[0];
  let bestScore = Infinity;
  for (const step of NICE_STEPS) {
    const count = Math.ceil(span / step);
    const inTarget = count >= 10 && count <= 22;
    const distance = inTarget ? Math.abs(count - 16) * 0.1 : Math.min(Math.abs(count - 10), Math.abs(count - 22)) + 10;
    if (distance < bestScore) {
      bestScore = distance;
      bestStep = step;
    }
  }
  return bestStep;
}

export function formatPriceTick(value, step = 0.5) {
  if (!Number.isFinite(value)) return '—';
  const decimals = step >= 1 ? 1 : (Math.abs(step * 10 - Math.round(step * 10)) < 1e-6 ? 1 : 2);
  return Number(value).toFixed(decimals);
}

export function buildNicePriceAxis(minPrice, maxPrice, step = 0.5) {
  if (!Number.isFinite(minPrice) || !Number.isFinite(maxPrice) || !Number.isFinite(step) || step <= 0) {
    return { step: 0.5, axisMin: 0, axisMax: 1, ticks: [0, 0.5, 1] };
  }
  let axisMin = roundGrid(Math.floor(minPrice / step) * step);
  let axisMax = roundGrid(Math.ceil(maxPrice / step) * step);
  if (axisMax - axisMin < step * 0.5) {
    axisMin = roundGrid(minPrice - step / 2);
    axisMax = roundGrid(maxPrice + step / 2);
  }
  const totalSteps = Math.max(1, Math.round((axisMax - axisMin) / step));
  const tickEvery = totalSteps <= 8 ? 1 : Math.ceil(totalSteps / 6);
  const ticks = [];
  for (let i = 0; i <= totalSteps; i += tickEvery) {
    ticks.push(roundGrid(axisMin + i * step));
  }
  if (ticks[ticks.length - 1] < axisMax - 1e-9) {
    ticks.push(axisMax);
  }
  return { step, axisMin, axisMax, ticks };
}

export function chipBins(rows, width, anchorEnd = null) {
  if (!rows.length || !Number.isFinite(width) || width <= 0) return [];
  const bins = new Map();
  const anchorMs = anchorEnd ? Date.parse(anchorEnd) : NaN;
  for (const row of rows) {
    const index = Math.floor((row.price + width * 1e-9) / width);
    const bin = bins.get(index) || {
      low: roundGrid(index * width),
      high: roundGrid((index + 1) * width),
      total: 0,
      byId: {},
      short: 0,
      medium: 0,
      long: 0,
    };
    bin.total += row.face;
    bin.byId[row.id] = (bin.byId[row.id] || 0) + row.face;
    if (Number.isFinite(anchorMs) && row.date) {
      const diffDays = Math.round((anchorMs - Date.parse(row.date)) / DAY_MS);
      if (diffDays <= 5) bin.short += row.face;
      else if (diffDays <= 20) bin.medium += row.face;
      else bin.long += row.face;
    }
    bins.set(index, bin);
  }
  return [...bins.values()].sort((a, b) => a.low - b.low);
}

function weightedQuantilePrice(sortedRows, totalFace, q) {
  if (!sortedRows.length || totalFace <= 0) return null;
  if (sortedRows.length === 1) return sortedRows[0].price;
  const target = totalFace * q;
  let cum = 0;
  for (let i = 0; i < sortedRows.length; i += 1) {
    cum += sortedRows[i].face;
    if (cum >= target) {
      return sortedRows[i].price;
    }
  }
  return sortedRows[sortedRows.length - 1].price;
}

export function computeFocusedPriceBounds(rows) {
  const valid = rows.filter(r => Number.isFinite(r.price) && Number.isFinite(r.face) && r.face > 0);
  if (!valid.length) return { min: Infinity, max: -Infinity };
  const sorted = [...valid].sort((a, b) => a.price - b.price);
  const totalFace = sorted.reduce((sum, r) => sum + r.face, 0);
  const p025 = weightedQuantilePrice(sorted, totalFace, 0.025);
  const p975 = weightedQuantilePrice(sorted, totalFace, 0.975);
  return { min: p025 ?? sorted[0].price, max: p975 ?? sorted[sorted.length - 1].price };
}

export function computeChipStats(rows, bins, referencePrice = null) {
  const valid = rows.filter(r => Number.isFinite(r.price) && Number.isFinite(r.face) && r.face > 0);
  if (!valid.length) {
    return {
      totalFaceWan: 0,
      vwap: null,
      peakPrice: null,
      peakBin: null,
      range90: null,
      concentration90: null,
      profitSharePct: null,
    };
  }
  let totalFaceWan = 0;
  let weightedSum = 0;
  for (const row of valid) {
    totalFaceWan += row.face;
    weightedSum += row.price * row.face;
  }
  const vwap = totalFaceWan > 0 ? weightedSum / totalFaceWan : null;
  let peakBin = null;
  for (const bin of bins || []) {
    if (!peakBin || bin.total > peakBin.total) {
      peakBin = bin;
    }
  }
  const peakInfo = peakBin
    ? {
        low: peakBin.low,
        high: peakBin.high,
        mid: (peakBin.low + peakBin.high) / 2,
        total: peakBin.total,
        sharePct: totalFaceWan > 0 ? (peakBin.total / totalFaceWan) * 100 : 0,
      }
    : null;
  const sorted = [...valid].sort((a, b) => a.price - b.price);
  const p05 = weightedQuantilePrice(sorted, totalFaceWan, 0.05);
  const p95 = weightedQuantilePrice(sorted, totalFaceWan, 0.95);
  const range90 = p05 !== null && p95 !== null ? [p05, p95] : null;
  const concentration90 = range90 && (p95 + p05) > 0 ? ((p95 - p05) / (p95 + p05)) * 100 : 0;
  let profitSharePct = null;
  if (referencePrice !== null && referencePrice !== undefined && Number.isFinite(Number(referencePrice)) && totalFaceWan > 0) {
    const ref = Number(referencePrice);
    const belowFace = valid.reduce((sum, r) => (r.price <= ref ? sum + r.face : sum), 0);
    profitSharePct = (belowFace / totalFaceWan) * 100;
  }
  return {
    totalFaceWan,
    vwap,
    peakPrice: peakInfo ? peakInfo.mid : null,
    peakBin: peakInfo,
    range90,
    concentration90,
    profitSharePct,
  };
}

export function bucketChipAge(rows, anchorEnd) {
  let shortFace = 0;
  let mediumFace = 0;
  let longFace = 0;
  const anchorMs = Date.parse(anchorEnd);
  for (const row of rows) {
    if (!Number.isFinite(row.face) || row.face <= 0) continue;
    const diffDays = Number.isFinite(anchorMs) && row.date ? Math.round((anchorMs - Date.parse(row.date)) / DAY_MS) : 0;
    if (diffDays <= 5) shortFace += row.face;
    else if (diffDays <= 20) mediumFace += row.face;
    else longFace += row.face;
  }
  const totalFace = shortFace + mediumFace + longFace;
  return {
    shortFace,
    mediumFace,
    longFace,
    totalFace,
    shortPct: totalFace > 0 ? (shortFace / totalFace) * 100 : 0,
    mediumPct: totalFace > 0 ? (mediumFace / totalFace) * 100 : 0,
    longPct: totalFace > 0 ? (longFace / totalFace) * 100 : 0,
  };
}
