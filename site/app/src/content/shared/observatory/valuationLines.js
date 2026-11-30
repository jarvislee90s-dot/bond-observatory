import {time} from './calculation.js';

export function valuationPaths(points,calendar,closed,boundaries) {
  const open=new Set(calendar), holidays=new Set(closed);
  const paths=[];
  for(let i=1;i<points.length;i++) {
    const a=points[i-1],b=points[i];
    const switched=a.provider!==b.provider;
    const netBasis=p=>!switched&&p.provider==='DM'&&p.valuationNetBasis==='cnbd-recommended'?'cnbd-dm-net':p.valuationNetBasis;
    if(!netBasis(a)||netBasis(a)!==netBasis(b)) continue;
    if(holidays.has(a.date)||holidays.has(b.date)) continue;
    if(boundaries.some(day=>day>a.date&&day<=b.date)) continue;
    const gap=time(b.date)-time(a.date);
    let contiguous=gap>0&&(!switched||open.has(a.date)&&open.has(b.date));
    for(let d=time(a.date)+1;contiguous&&d<time(b.date);d++) {
      const day=new Date(d*86400000).toISOString().slice(0,10);
      if(open.has(day)||!holidays.has(day)) contiguous=false;
    }
    if(!contiguous) continue;
    const last=paths.at(-1);
    if(!switched&&last&&!last[0].sourceSwitch&&last.at(-1)===a) last.push(b);
    else paths.push(switched?[{...a,sourceSwitch:true},b]:[a,b]);
  }
  return paths;
}
