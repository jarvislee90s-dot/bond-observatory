// Dates are ISO calendar dates. Unknown calendar days never count towards a period.
export function volumePeriods({publicStart,publicEnd,visibleStart,visibleEnd,anchor,period,openDays,unknownDays=[]}) {
  if (!Number.isInteger(period) || !period || Math.abs(period)>365 || anchor<publicStart || anchor>publicEnd)
    return {buckets:[],reason:'基准日或周期无效'};
  const days=[...new Set(openDays)].filter(d=>d>=publicStart&&d<=publicEnd).sort();
  const directed=period>0?days.filter(d=>d<=anchor).reverse():days.filter(d=>d>=anchor);
  if (!directed.length) return {buckets:[],reason:'方向内没有已确认交易日'};
  const chunks=[];
  for(let i=0;i<directed.length;i+=Math.abs(period)) chunks.push({confirmed:directed.slice(i,i+Math.abs(period)),unknown:[]});
  const unknown=[...new Set(unknownDays)].filter(d=>d>=visibleStart&&d<=visibleEnd&&!days.includes(d)&&(period>0?d<=anchor:d>=anchor));
  for(const date of unknown) {
    const index=directed.findLastIndex(day=>period>0?day>=date:day<=date);
    if(Math.abs(period)===1) chunks.push({confirmed:[],unknown:[date]});
    else chunks[Math.floor(Math.max(0,index)/Math.abs(period))].unknown.push(date);
  }
  const buckets=[];
  for(const chunk of chunks) {
    const full=[...chunk.confirmed,...chunk.unknown].sort(), actual=full.filter(d=>d>=visibleStart&&d<=visibleEnd);
    const confirmed=chunk.confirmed.filter(d=>d>=visibleStart&&d<=visibleEnd).sort();
    if (!actual.length) continue;
    buckets.push({start:actual[0],end:actual.at(-1),date:period>0?(confirmed.at(-1)||actual.at(-1)):(confirmed[0]||actual[0]),days:confirmed,
      truncated:actual.length!==full.length||(chunk.confirmed.length>0&&chunk.confirmed.length<Math.abs(period))});
  }
  buckets.sort((a,b)=>a.date.localeCompare(b.date));
  return {buckets,reason:buckets.length?null:'基准日方向与图的范围没有交集'};
}

export function aggregatePeriod(bucket, facts, marketOpenDays, metric) {
  const open=new Set(marketOpenDays), byDate=new Map(facts.map(row=>[row.date,row]));
  const dates=bucket.days.filter(date=>open.has(date));
  const values=dates.map(date=>{
    const row=byDate.get(date);
    if (!row || !Number.isFinite(row.face) || row.face<0) return null;
    if (metric==='turnover') return Number.isFinite(row.balance)&&row.balance>0?100*row.face/row.balance:null;
    return row.face;
  }).filter(Number.isFinite);
  return {value:values.length?values.reduce((a,b)=>a+b,0):null,validDays:values.length,totalDays:dates.length,
    partial:values.length<dates.length,sourceRefs:dates.flatMap(date=>byDate.get(date)?.sourceRefs||[])};
}
