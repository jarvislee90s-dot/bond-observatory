const DAY_MS = 86400000;
const iso = day => new Date(day).toISOString().slice(0,10);

export function collectionWindow(item) {
  if(item.kind==='curve') return null;
  const actual = item.observedWindow?.length===2 ? item.observedWindow.join(' 至 ') : '';
  const spans = (item.collectionWindows||[]).map(([start,end])=>[Date.parse(start),Date.parse(end)])
    .filter(([start,end])=>Number.isFinite(start)&&Number.isFinite(end)&&start<=end)
    .sort(([a],[b])=>a-b);
  if(!spans.length) return actual ? {label:`实际数据 ${actual}`,details:`实际数据首末日 ${actual}`} : null;
  const merged=[];
  for(const [start,end] of spans) {
    const previous=merged.at(-1);
    if(previous&&start<=previous[1]+DAY_MS) previous[1]=Math.max(previous[1],end);
    else merged.push([start,end]);
  }
  const days=merged.reduce((sum,[start,end])=>sum+(end-start)/DAY_MS+1,0);
  const periods=merged.map(([start,end])=>`${iso(start)} 至 ${iso(end)}`).join('、');
  return {
    label:`取数 ${iso(merged[0][0])} 至 ${iso(merged.at(-1)[1])}${merged.length>1?` · ${merged.length} 段`:''}`,
    details:[`已查询 ${periods}，累计 ${days} 个自然日`,actual&&`实际数据 ${actual}`].filter(Boolean).join('\n'),
  };
}
