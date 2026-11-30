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

export function chipBins(rows, width) {
  if (!rows.length || !Number.isFinite(width) || width<=0) return [];
  const bins=new Map();
  for (const row of rows) {
    const index=Math.floor((row.price+width*1e-9)/width);
    const bin=bins.get(index)||{low:index*width,high:(index+1)*width,total:0,byId:{}};
    bin.total+=row.face; bin.byId[row.id]=(bin.byId[row.id]||0)+row.face; bins.set(index,bin);
  }
  return [...bins.values()].sort((a,b)=>a.low-b.low);
}
