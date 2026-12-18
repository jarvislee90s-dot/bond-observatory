import React,{useCallback,useEffect,useRef,useState} from 'react';
import Observatory from '../shared/observatory/Observatory.jsx';
import {createSharedState,routeFor} from '../shared/observatory/workspaceState.js';
import {PublicConfig,ChipsPanel} from '../shared/observatory/PublicConfig.jsx';

const TOPICS=[['config','公共配置'],['market','行情比较'],['chips','筹码分布']];

export function DashboardContent({adapter,dataRevision=0}){
  const [meta,setMeta]=useState(null),[metaError,setMetaError]=useState('');
  const [selectedMap,setSelectedMap]=useState(()=>new Map());
  const [shared,setShared]=useState(()=>createSharedState({ids:[],bounds:{first:'',last:''},start:'',end:''}));
  const [marketRange,setMarketRange]=useState(null);
  const [route,setRoute]=useState(()=>routeFor(globalThis.location?.hash));
  const metaRef=useRef(null);
  const mergeItems=useCallback(items=>setSelectedMap(previous=>{
    const next=new Map(previous);for(const item of items||[])if(item?.id)next.set(item.id,item);return next;
  }),[]);
  // The selection response carries richer catalog rows than the basket query (term portions and
  // refreshed post-exercise balance evidence). Merging them keeps 行权余额/期限 evidence fresh
  // without discarding the basket-only liquidity fields.
  const mergeSelectionItems=useCallback(items=>setSelectedMap(previous=>{
    const next=new Map(previous);
    for(const item of items||[]){
      if(!item?.id)continue;
      const existing=next.get(item.id);
      next.set(item.id,existing?{...existing,...item}:item);
    }
    return next;
  }),[]);
  useEffect(()=>{
    let live=true,timer;
    // Background writes change only the data/facets; keep the current selection, applied
    // range and draft while reloading metadata for the same mounted dashboard.
    setMetaError('');
    async function loadMeta(){
      for(let attempt=0;attempt<60&&live;attempt++){
        try{
          const value=await adapter.getMeta();if(!live)return;
          metaRef.current=value;setMeta(value);mergeItems([...(value.defaultItems||[]),...(value.curveItems||[])]);
          const bounds=value.observationBounds?.first?value.observationBounds:value.calendarBounds;
          if(!metaRef.current?.curveFamilies||dataRevision===0){
            setShared(previous=>previous.ids?.length?previous:createSharedState({ids:value.defaultIds||[],bounds,start:bounds?.first||'',end:bounds?.last||''}));
          }
          return;
        }catch(error){
          if(!live)return;
          if(attempt===59){setMetaError(error.message||'元数据读取失败');return}
          await new Promise(resolve=>{timer=setTimeout(resolve,250)});
        }
      }
    }
    loadMeta();
    return()=>{live=false;clearTimeout(timer)};
  },[adapter,mergeItems,dataRevision]);
  useEffect(()=>{
    const sync=()=>setRoute(routeFor(globalThis.location?.hash));
    globalThis.addEventListener?.('hashchange',sync);return()=>globalThis.removeEventListener?.('hashchange',sync);
  },[]);
  const onMembers=ids=>setShared(previous=>{const keep=new Set(ids);return {...previous,ids:[...ids],hidden:new Set([...previous.hidden].filter(id=>keep.has(id)))}});
  const onToggle=id=>setShared(previous=>{const hidden=new Set(previous.hidden);if(hidden.has(id))hidden.delete(id);else hidden.add(id);return {...previous,hidden}});
  const onRange=(start,end)=>setShared(previous=>({...previous,start,end}));
  const onReset=()=>{
    const value=metaRef.current;if(!value)return;
    const bounds=value.observationBounds?.first?value.observationBounds:value.calendarBounds;
    setMarketRange(null);setShared(createSharedState({ids:value.defaultIds||[],bounds,start:bounds?.first||'',end:bounds?.last||''}));
  };
  const marketScope=marketRange?{...shared,...marketRange}:shared;
  if(metaError)return <article><div className="status-banner warn" role="alert">{metaError}<button className="btn" onClick={()=>globalThis.location?.reload()}>重试</button></div></article>;
  if(!meta)return <article className="loading" role="status">正在读取本地目录与样本元数据…</article>;
  return <>
    <nav className="bo-topics" data-nav="topics" aria-label="专题导航">{TOPICS.map(([key,label])=><a key={key} href={`#/${key}`} data-route={key} aria-current={route===key?'page':undefined}>{label}</a>)}</nav>
    <section data-page="config" hidden={route!=='config'} data-range-start={shared.start} data-range-end={shared.end}>
      <PublicConfig active={route==='config'} adapter={adapter} meta={meta} selectedMap={selectedMap} shared={shared} onItems={mergeItems} onMembers={onMembers} onToggle={onToggle} onRange={onRange} onReset={onReset} dataRevision={dataRevision}/>
    </section>
    <section data-page="market" hidden={route!=='market'} data-range-start={marketScope.start} data-range-end={marketScope.end}>
      <Observatory adapter={adapter} meta={meta} selectedMap={selectedMap} shared={marketScope} active={route==='market'} onToggle={onToggle} onRange={setMarketRange} onUseDefault={marketRange?()=>setMarketRange(null):undefined} defaultStart={shared.start} onSelectionItems={mergeSelectionItems} dataRevision={dataRevision}/>
    </section>
    <section data-page="chips" hidden={route!=='chips'} data-range-start={shared.start} data-range-end={shared.end}>
      <ChipsPanel adapter={adapter} meta={meta} selectedMap={selectedMap} shared={shared} active={route==='chips'} dataRevision={dataRevision}/>
    </section>
  </>;
}
export default DashboardContent;
