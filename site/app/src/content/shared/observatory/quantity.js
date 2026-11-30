import {finite} from './calculation.js';
export const turnover = (face,balance) => finite(face)&&face>=0&&finite(balance)&&balance>0 ? 100*face/balance : null;
const validWindow = (rows,k) => rows.length===k && rows.every(finite);
export const movingAverage = (values,k) => values.map((_,i)=>{
  const window=values.slice(Math.max(0,i-k+1),i+1);
  return validWindow(window,k) ? window.reduce((a,b)=>a+b,0)/k : null;
});
export const relativeVolumeDetails = (values,n,mode='strict') => values.map((value,i)=>{
  const window=values.slice(Math.max(0,i-n),i), known=window.filter(finite);
  const minimum=mode==='valid'?Math.min(5,n):n;
  const sum=known.reduce((a,b)=>a+b,0);
  const reason=!finite(value)?'缺当日成交面额':window.length<n||known.length<minimum?'基期有效日数不足':sum<=0?'基期均量为零':null;
  return {value:reason?null:value*known.length/sum,count:known.length,window:n,reason};
});
export const relativeVolume = (values,n,mode='strict') => relativeVolumeDetails(values,n,mode).map(row=>row.value);
export function buildDailySeries({calendar,dailyFacts,coverage,sourcePolicy}) {
  const dates=[...new Set(calendar)].sort();
  const values=dates.map(date => finite(dailyFacts[date]) ? dailyFacts[date] :
    sourcePolicy?.zeroOnMissing===true && coverage?.[date]==='complete' ? 0 : null);
  return {dates,values,statuses:values.map(value=>finite(value)?'observed':'missing')};
}
export function issuerContributions(rows,metric) {
  if (!rows.length) return null;
  if (metric==='face') {
    const segments=rows.map(r=>finite(r.face)&&r.face>=0?r.face:null);
    const covered=segments.filter(finite).length;
    return covered?{segments,total:segments.reduce((a,b)=>a+(b??0),0),covered}:null;
  }
  if (rows.some(r=>!finite(r.face)||r.face<0)) return null;
  let segments;
  if (metric==='turnover') {
    if (rows.some(r=>!finite(r.balance)||r.balance<=0)) return null;
    const balance=rows.reduce((sum,r)=>sum+r.balance,0);
    segments=rows.map(r=>turnover(r.face,balance));
  } else if (metric==='relative') {
    if (rows.some(r=>!finite(r.baseline)||r.baseline<0)) return null;
    const baseline=rows.reduce((sum,r)=>sum+r.baseline,0);
    if (!baseline) return null;
    segments=rows.map(r=>r.face/baseline);
  } else segments=rows.map(r=>r.face);
  return {segments,total:segments.reduce((a,b)=>a+b,0)};
}
