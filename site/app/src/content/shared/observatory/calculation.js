export const DAY = 86400000;
export const time = date => Date.parse(date + 'T00:00:00Z') / DAY;
export const dateAt = day => new Date(day * DAY).toISOString().slice(0, 10);
export const finite = Number.isFinite;
export const spreadBP = (yieldPct, referencePct) => finite(yieldPct) && finite(referencePct) ? (yieldPct - referencePct) * 100 : null;
export function referenceYield(nodes, date, tenor) {
  if (!finite(tenor)) return null;
  const row = nodes.filter(node => node.date === date).sort((a,b) => a.tenor-b.tenor);
  const right = row.findIndex(node => node.tenor >= tenor);
  if (right < 0) return null;
  const b = row[right], a = row[right-1];
  if (b.tenor === tenor) return finite(b.value) ? b.value : null;
  if (!a || !finite(a.value) || !finite(b.value)) return null;
  return a.value + (b.value-a.value)*(tenor-a.tenor)/(b.tenor-a.tenor);
}
function quantile(sorted, fraction) {
  const index = (sorted.length-1)*fraction, low = Math.floor(index);
  return sorted[low] + (sorted[Math.ceil(index)]-sorted[low])*(index-low);
}
const valuesOf = records => records.map(r => typeof r === 'number' ? r : r.value).filter(finite).sort((a,b) => a-b);
export function dailyMedian(records) {
  const values = valuesOf(records);
  return values.length ? quantile(values,.5) : null;
}
export function boxSummary(records) {
  const values = valuesOf(records);
  if(values.length<4) return null;
  const q1=quantile(values,.25),q3=quantile(values,.75),width=q3-q1;
  const inlier=value=>value>=q1-1.5*width&&value<=q3+1.5*width;
  const inside=values.filter(inlier);
  return {min:inside[0],q1,median:quantile(values,.5),q3,max:inside.at(-1),outliers:values.filter(value=>!inlier(value))};
}
function interpolator(points) {
  const h = points.slice(1).map((p,i) => p.day-points[i].day);
  const delta = h.map((width,i) => (points[i+1].value-points[i].value)/width);
  const slope = points.map(() => 0);
  if (points.length === 2) slope[0] = slope[1] = delta[0];
  if (points.length > 2) {
    for (let i=1;i<points.length-1;i++) {
      if (delta[i-1]*delta[i] <= 0) continue;
      const w1=2*h[i]+h[i-1], w2=h[i]+2*h[i-1];
      slope[i]=(w1+w2)/(w1/delta[i-1]+w2/delta[i]);
    }
    const edge = (a,b,c,d) => {
      const m=((2*a+b)*c-a*d)/(a+b);
      if (Math.sign(m)!==Math.sign(c)) return 0;
      return Math.sign(c)!==Math.sign(d) && Math.abs(m)>3*Math.abs(c) ? 3*c : m;
    };
    slope[0]=edge(h[0],h[1],delta[0],delta[1]);
    slope[points.length-1]=edge(h.at(-1),h.at(-2),delta.at(-1),delta.at(-2));
  }
  return day => {
    const i = points.findIndex(p => p.day >= day);
    if (i<0) return null;
    if (points[i].day===day) return points[i].value;
    if (i===0) return null;
    const t=(day-points[i-1].day)/h[i-1], t2=t*t, t3=t2*t;
    return (2*t3-3*t2+1)*points[i-1].value+(t3-2*t2+t)*h[i-1]*slope[i-1]
      +(-2*t3+3*t2)*points[i].value+(t3-t2)*h[i-1]*slope[i];
  };
}
export function pchipSeries(anchors,maxGapDays=30) {
  const segments=[];
  for (const point of [...anchors].sort((a,b)=>a.date.localeCompare(b.date))) {
    const day=time(point.date);
    if (!finite(day)||!finite(point.value)) continue;
    const current=segments.at(-1), last=current?.at(-1);
    if (last?.day===day) continue;
    if (!last || day-last.day>maxGapDays || last.termRegimeId!==point.termRegimeId) segments.push([]);
    segments.at(-1).push({...point,day});
  }
  const functions=segments.map(interpolator);
  const segmentIndex=date=>{
    const day=time(date);
    return segments.findIndex(s=>day>=s[0].day&&day<=s.at(-1).day);
  };
  return {segments, evaluate(date) {
    const index=segmentIndex(date);
    return index<0 ? null : functions[index](time(date));
  }, sourceRefs(date) {
    return (segments[segmentIndex(date)]||[]).flatMap(point=>point.sources||[]);
  }};
}
export function observable(value, unit, basis, sourceRefs=[], reason='缺少当日有效数据', status) {
  return {value:finite(value)?value:null,unit,basis,sourceRefs,status:status || (finite(value)?'observed':'missing'),reason:finite(value)?null:reason};
}
// Mouse-position picking for dense batch-drawn scatter paths: entries carry precomputed view
// coordinates, and the nearest entry within `radius` (view units) wins; null means "off data".
export function pickObservation(entries, vx, vy, radius=12) {
  let best = null, bestD = radius*radius;
  for (const entry of entries) {
    const dx = entry.x-vx, dy = entry.y-vy, d = dx*dx+dy*dy;
    if (d <= bestD) { bestD = d; best = entry; }
  }
  return best;
}
