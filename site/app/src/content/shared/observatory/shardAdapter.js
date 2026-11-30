import {dateAt,time} from './calculation.js';

const keys=['observations','quantities','curveNodes','sourceRows'];
const calendarMarkets=['IB','SH','SZ','BJ'];
const shardPath=/^data\/[A-Za-z0-9][A-Za-z0-9_-]*\.json$/;
const sha256=/^[a-f0-9]{64}$/;

async function fetchShard(entry,version,signal,request) {
  if(!shardPath.test(entry.path)||!sha256.test(entry.sha256)) throw new Error('Invalid shard reference');
  const response=await request('./'+entry.path,{signal,redirect:'error'});
  if(!response.ok) throw new Error('Shard unavailable');
  const bytes=await response.arrayBuffer();
  const digest=await crypto.subtle.digest('SHA-256',bytes);
  const actual=Array.from(new Uint8Array(digest),byte=>byte.toString(16).padStart(2,'0')).join('');
  if(actual!==entry.sha256) throw new Error('Shard hash mismatch');
  const shard=JSON.parse(new TextDecoder().decode(bytes));
  if(shard.version!==version) throw new Error('Shard version mismatch');
  return shard;
}

export function shardAdapter(manifest,request=fetch) {
  const {catalog,families,version,shards}=manifest;
  const indexed=new Map(catalog.map(item=>[item.id,item]));
  const supported={};
  for(const item of catalog) {
    if(item.kind==='curve') (supported[item.family]??=[]).push(item.tenor);
  }
  const curveTenors={...supported,...manifest.curveTenors};
  const lazyDetails=manifest.layout==='bond-history-v1';
  const cache=new Map();
  async function cachedShard(entry,signal) {
    if(cache.has(entry.path)) {
      const shard=cache.get(entry.path);
      cache.delete(entry.path);
      cache.set(entry.path,shard);
      return shard;
    }
    const shard=await fetchShard(entry,version,signal,request);
    if(signal?.aborted) throw signal.reason;
    cache.set(entry.path,shard);
    if(cache.size>32) cache.delete(cache.keys().next().value);
    return shard;
  }
  return {
    catalog,families,curveCoverage:manifest.curveCoverage||{},dateRange:manifest.dateRange,preview:false,lazyDetails,
    async loadLiquidity({markets,start,end,signal}) {
      const selected=new Set(markets);
      const entries=shards.filter(entry=>entry.kind==='calendar'||entry.kind==='liquidityIndex'&&selected.has(entry.market)&&entry.year>=Number(start.slice(0,4))&&entry.year<=Number(end.slice(0,4)));
      if(!shards.some(entry=>entry.kind==='liquidityIndex')) throw new Error('Liquidity index unavailable');
      const liquidity=[],calendar={},closedCalendar={};
      for(let i=0;i<entries.length;i+=4) {
        const data=await Promise.all(entries.slice(i,i+4).map(entry=>cachedShard(entry,signal)));
        for(const shard of data) {
          for(const row of shard.liquidity||[]) if(row.date>=start&&row.date<=end) liquidity.push(row);
          for(const market of selected) for(const [key,target] of [['calendar',calendar],['closedCalendar',closedCalendar]])
            (target[market]??=[]).push(...(shard[key]?.[market]||[]).filter(date=>date>=start&&date<=end));
        }
      }
      return {liquidity,calendar,closedCalendar};
    },
    async loadSelection({ids,start,end,warmupDays=0,signal,family,details=false}) {
      const selected=new Set(ids);
      const low=dateAt(time(start)-warmupDays),high=dateAt(time(end)+warmupDays);
      const curveFamilies=new Set(ids.map(id=>indexed.get(id)?.family).filter(Boolean));
      if(family) curveFamilies.add(family);
      const groups=new Set(ids.map(id=>indexed.get(id)?.shardKey).filter(Boolean));
      const entries=lazyDetails?shards.filter(entry=>entry.kind==='calendar'||curveFamilies.has(entry.family)||
        selected.has(entry.bond)&&(entry.kind==='bondDaily'||details&&entry.kind==='bondDetails'))
        :shards.filter(entry=>entry.year>=Number(low.slice(0,4))&&entry.year<=Number(high.slice(0,4))&&
        (entry.kind==='calendar'||groups.has(entry.group)||curveFamilies.has(entry.family)));
      const result=Object.fromEntries(keys.map(key=>[key,[]]));
      const calendar=Object.fromEntries(calendarMarkets.map(market=>[market,new Set()]));
      const closedCalendar=Object.fromEntries(calendarMarkets.map(market=>[market,new Set()]));
      const datePass=date=>date>=low&&date<=high;
      function collect(shard) {
        for(const market of calendarMarkets) {
          for(const date of shard.calendar?.[market]||[]) if(datePass(date))calendar[market].add(date);
          for(const date of shard.closedCalendar?.[market]||[]) if(datePass(date))closedCalendar[market].add(date);
        }
        for(const key of keys) {
          for(const row of shard[key]||[]) {
            const id=row.id??row.代码,family=row.family??row.曲线,date=row.date??row.日期;
            if(datePass(date)&&(selected.has(id)||curveFamilies.has(family))) result[key].push(row);
          }
        }
        if(lazyDetails&&!details) {
          for(const row of shard.tradeDays||[]) if(selected.has(row.id)&&datePass(row.date)) result.observations.push(row);
        }
      }
      for(let i=0;i<entries.length;i+=lazyDetails?4:1) {
        const batch=entries.slice(i,i+(lazyDetails?4:1));
        const data=await Promise.all(batch.map(entry=>lazyDetails?cachedShard(entry,signal):fetchShard(entry,version,signal,request)));
        data.forEach(collect);
      }
      for(const row of result.observations)
        if(!row.summaryMetric) result.sourceRows.push({代码:row.id,日期:row.date,口径:row.basis,...row.source});
      for(const row of result.quantities)
        for(const ref of row.sourceRefs||[]) result.sourceRows.push({代码:row.id,日期:row.date,口径:'量能',...ref});
      for(const row of result.curveNodes)
        result.sourceRows.push({曲线:row.family,日期:row.date,期限:row.tenor,收益率:row.value,...row.source});
      const ordered=items=>Object.fromEntries(calendarMarkets.map(market=>[market,[...items[market]].sort()]));
      return {...result,curveTenors,calendar:ordered(calendar),closedCalendar:ordered(closedCalendar)};
    },
  };
}
