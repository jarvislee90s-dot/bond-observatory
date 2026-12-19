import React,{useCallback,useEffect,useMemo,useRef,useState} from 'react';
import Observatory from '../shared/observatory/Observatory.jsx';
import {createSharedState,isValidRange,routeFor} from '../shared/observatory/workspaceState.js';
import {resolveLandingRoute,sanitizeWorkspaceSnapshot} from '../shared/observatory/workspacePreset.js';
import {PublicConfig,ChipsPanel} from '../shared/observatory/PublicConfig.jsx';
import {defaultRecentThreeMonthsWindow} from '../../pages/import/dateRange.js';
import SaveWorkspaceModal from '../../components/SaveWorkspaceModal.jsx';

const TOPICS=[['config','公共配置'],['market','行情比较'],['chips','筹码分布']];

function collectCandidateBondIds(snapshot={}){
  const ids=new Set();
  const add=raw=>{
    if(typeof raw!=='string')return;
    const trimmed=raw.trim();
    if(trimmed&&!trimmed.startsWith('curve:'))ids.add(trimmed);
  };
  const addAll=list=>{
    if(Array.isArray(list)){
      for(const item of list)add(item);
    }
  };
  addAll(snapshot?.config?.ids);
  addAll(snapshot?.config?.hidden);
  const compare=snapshot?.market?.compare;
  if(compare&&typeof compare==='object'){
    add(compare.a);
    addAll(compare.selected);
    if(typeof compare.left==='string')add(compare.left.split('|')[0]);
    if(typeof compare.right==='string')add(compare.right.split('|')[0]);
  }
  const chips=snapshot?.chips;
  if(chips&&typeof chips==='object'){
    add(chips.selected);
    if(Array.isArray(chips.groups)){
      for(const group of chips.groups){
        addAll(group?.ids);
      }
    }
  }
  return [...ids];
}

export function DashboardContent({
  adapter,
  dataRevision=0,
  pendingWorkspace=null,
  onWorkspaceConsumed,
  onActiveWorkspaceChange,
  workspaceSyncEvent=null,
}){
  const [meta,setMeta]=useState(null),[metaError,setMetaError]=useState('');
  const [selectedMap,setSelectedMap]=useState(()=>new Map());
  const [shared,setShared]=useState(()=>createSharedState({ids:[],bounds:{first:'',last:''},start:'',end:''}));
  const [marketRange,setMarketRange]=useState(null);
  const [route,setRoute]=useState(()=>routeFor(globalThis.location?.hash));
  const metaRef=useRef(null);
  const selectedMapRef=useRef(selectedMap);
  selectedMapRef.current=selectedMap;

  const marketStateRef=useRef(null);
  const chipsStateRef=useRef(null);
  const restoreSeqRef=useRef(0);
  const consumedWorkspaceRef=useRef(null);

  const [marketRestoreSignal,setMarketRestoreSignal]=useState(null);
  const [chipsRestoreSignal,setChipsRestoreSignal]=useState(null);
  const [activeWorkspace,setActiveWorkspace]=useState(null);
  const activeWorkspaceRef=useRef(null);
  activeWorkspaceRef.current=activeWorkspace;
  const restoringRef=useRef(false);
  const onWorkspaceConsumedRef=useRef(onWorkspaceConsumed);
  onWorkspaceConsumedRef.current=onWorkspaceConsumed;
  const lastSyncSeqRef=useRef(0);
  const [workspaceDirty,setWorkspaceDirty]=useState(false);
  const [saveModalOpen,setSaveModalOpen]=useState(false);
  const [saveModalSnapshot,setSaveModalSnapshot]=useState(null);
  const [savingWorkspace,setSavingWorkspace]=useState(false);
  const [saveError,setSaveError]=useState('');
  const [workspaceBanner,setWorkspaceBanner]=useState(null);

  useEffect(()=>{
    onActiveWorkspaceChange?.(activeWorkspace);
  },[activeWorkspace,onActiveWorkspaceChange]);

  useEffect(()=>{
    if(!workspaceSyncEvent||!workspaceSyncEvent.seq||workspaceSyncEvent.seq===lastSyncSeqRef.current)return;
    lastSyncSeqRef.current=workspaceSyncEvent.seq;
    setActiveWorkspace(prev=>{
      if(!prev||prev.id!==workspaceSyncEvent.id)return prev;
      if(workspaceSyncEvent.type==='deleted'){
        setWorkspaceDirty(false);
        return null;
      }
      if(workspaceSyncEvent.type==='updated'&&workspaceSyncEvent.workspace){
        return {...prev,...workspaceSyncEvent.workspace};
      }
      return prev;
    });
  },[workspaceSyncEvent]);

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
          const initial=defaultRecentThreeMonthsWindow(bounds);
          setShared(previous=>(previous.start&&previous.end)
            ?previous
            :createSharedState({
              ids:previous.ids?.length?previous.ids:(value.defaultIds||[]),
              bounds,
              start:initial.start,
              end:initial.end,
            }));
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

  useEffect(()=>{
    if(!pendingWorkspace||!meta||consumedWorkspaceRef.current===pendingWorkspace)return;
    consumedWorkspaceRef.current=pendingWorkspace;
    let live=true;
    let restoreTimer;
    (async()=>{
      try{
        const availableCurveIds=(meta.curveItems||[]).map(item=>item?.id).filter(Boolean);
        const rawSnapshot=pendingWorkspace.snapshot||{};
        const rawCfg=rawSnapshot.config||{};
        const bounds=meta.observationBounds?.first?meta.observationBounds:meta.calendarBounds;
        const today=new Date().toISOString().slice(0,10);
        const safeStart=isValidRange(rawCfg.start,rawCfg.end,{first:'',last:''})
          ?rawCfg.start
          :(bounds?.first||today);
        const safeEnd=isValidRange(rawCfg.start,rawCfg.end,{first:'',last:''})
          ?rawCfg.end
          :(bounds?.last||today);
        const candidateBondIds=collectCandidateBondIds(rawSnapshot);
        let availableBondIds=new Set();
        let resolvedItems=[];
        if(candidateBondIds.length>0){
          if(typeof adapter?.getSelection==='function'){
            try{
              const selectionResult=await adapter.getSelection({
                ids:candidateBondIds,
                start:safeStart,
                end:safeEnd,
                warmupDays:0,
                details:false,
              });
              if(!live)return;
              resolvedItems=Array.isArray(selectionResult?.selectedItems)?selectionResult.selectedItems:[];
              availableBondIds=new Set(resolvedItems.map(item=>item?.id).filter(Boolean));
            }catch(error){
              if(!live)return;
              setWorkspaceBanner({
                kind:'warn',
                text:`加载方案「${pendingWorkspace.name}」失败：无法读取本地债券元数据（${error?.message||'请求失败'}）`,
              });
              return;
            }
          }else{
            availableBondIds=new Set(
              [...(meta.defaultItems||[]),...selectedMapRef.current.values()]
                .filter(item=>item?.id&&item.kind!=='curve')
                .map(item=>item.id)
            );
          }
        }
        if(!live)return;
        if(resolvedItems.length>0){
          mergeSelectionItems(resolvedItems);
        }
        const {snapshot:sanitized,missingBondIds,missingCurveIds}=sanitizeWorkspaceSnapshot(
          rawSnapshot,
          availableBondIds,
          availableCurveIds
        );
        const cfg=sanitized.config||{};
        const ids=Array.isArray(cfg.ids)?cfg.ids:[];
        const hidden=Array.isArray(cfg.hidden)?cfg.hidden:[];
        const nextStart=typeof cfg.start==='string'?cfg.start:'';
        const nextEnd=typeof cfg.end==='string'?cfg.end:'';
        restoringRef.current=true;
        // Apply saved config strictly without extending start/end to the latest trading day.
        setShared(createSharedState({
          ids,
          hidden,
          bounds,
          start:nextStart,
          end:nextEnd,
        }));
        const nextMarketRange=sanitized.market?.marketRange;
        setMarketRange(
          nextMarketRange&&typeof nextMarketRange==='object'&&nextMarketRange.start&&nextMarketRange.end
            ?{start:nextMarketRange.start,end:nextMarketRange.end}
            :null
        );
        const seq=++restoreSeqRef.current;
        setMarketRestoreSignal({key:seq,value:sanitized.market??null});
        setChipsRestoreSignal({key:seq,value:sanitized.chips??null});

        const targetRoute=resolveLandingRoute(pendingWorkspace.landingRoute,pendingWorkspace.sections);
        setRoute(targetRoute);
        if(globalThis.location){
          globalThis.location.hash=`#/${targetRoute}`;
        }

        setActiveWorkspace(pendingWorkspace);
        setWorkspaceDirty(false);
        restoreTimer=setTimeout(()=>{
          if(live)restoringRef.current=false;
        },0);
        const missingParts=[];
        if(missingBondIds.length>0){
          missingParts.push(`${missingBondIds.length} 只债券（${missingBondIds.join('、')}）`);
        }
        if(missingCurveIds.length>0){
          missingParts.push(`${missingCurveIds.length} 条基准曲线（${missingCurveIds.join('、')}）`);
        }
        if(missingParts.length>0){
          setWorkspaceBanner({
            kind:'warn',
            text:`方案「${pendingWorkspace.name}」已加载；其中 ${missingParts.join('、')} 在本地库中已不存在，已自动忽略`,
          });
        }else{
          setWorkspaceBanner({
            kind:'ok',
            text:`方案「${pendingWorkspace.name}」已加载`,
          });
        }
      }finally{
        if(live)onWorkspaceConsumedRef.current?.();
      }
    })();
    return()=>{
      live=false;
      if(restoreTimer)clearTimeout(restoreTimer);
    };
  },[pendingWorkspace,meta,adapter,mergeSelectionItems]);

  const markDirty=useCallback(()=>{
    setWorkspaceDirty(prev=>prev?prev:true);
  },[]);

  const handleChildStateChange=useCallback(()=>{
    if(!activeWorkspaceRef.current||restoringRef.current)return;
    markDirty();
  },[markDirty]);

  const bondNameMap=useMemo(()=>{
    const map={};
    for(const [id,item] of selectedMap.entries()){
      if(id)map[id]=item?.shortName||item?.name||'';
    }
    return map;
  },[selectedMap]);

  const onMembers=ids=>{
    setShared(previous=>{
      const keep=new Set(ids);
      return {...previous,ids:[...ids],hidden:new Set([...previous.hidden].filter(id=>keep.has(id)))};
    });
    if(activeWorkspace)markDirty();
  };
  const onToggle=id=>{
    setShared(previous=>{
      const hidden=new Set(previous.hidden);
      if(hidden.has(id))hidden.delete(id);else hidden.add(id);
      return {...previous,hidden};
    });
    if(activeWorkspace)markDirty();
  };
  const onRange=(start,end)=>{
    setShared(previous=>({...previous,start,end}));
    if(activeWorkspace)markDirty();
  };
  const onMarketRange=useCallback(next=>{
    setMarketRange(next);
    if(activeWorkspace)markDirty();
  },[activeWorkspace,markDirty]);
  const onReset=()=>{
    const value=metaRef.current;if(!value)return;
    const bounds=value.observationBounds?.first?value.observationBounds:value.calendarBounds;
    const initial=defaultRecentThreeMonthsWindow(bounds);
    setMarketRange(null);setShared(createSharedState({ids:value.defaultIds||[],bounds,start:initial.start,end:initial.end}));
    if(activeWorkspace)markDirty();
  };

  const openSaveModal=()=>{
    const marketSnapshot=marketStateRef.current?{...marketStateRef.current}:undefined;
    const chipsSnapshot=chipsStateRef.current?{...chipsStateRef.current}:undefined;
    setSaveModalSnapshot({
      config:{
        ids:[...shared.ids],
        hidden:[...shared.hidden],
        start:shared.start,
        end:shared.end,
      },
      market:marketSnapshot,
      chips:chipsSnapshot,
    });
    setSaveError('');
    setSaveModalOpen(true);
  };

  const handleSaveWorkspace=async({mode,payload})=>{
    setSavingWorkspace(true);
    setSaveError('');
    try{
      const saved=mode==='update'&&activeWorkspace?.id
        ?await adapter.updateWorkspace(activeWorkspace.id,payload)
        :await adapter.createWorkspace(payload);
      setActiveWorkspace(saved);
      setWorkspaceDirty(false);
      setSaveModalOpen(false);
      setWorkspaceBanner({
        kind:'ok',
        text:mode==='update'&&activeWorkspace?.id
          ?`方案「${saved?.name||payload.name}」已覆盖更新`
          :`方案「${saved?.name||payload.name}」已保存`,
      });
    }catch(error){
      setSaveError(error?.message||'保存方案失败');
    }finally{
      setSavingWorkspace(false);
    }
  };

  const marketScope=marketRange?{...shared,...marketRange}:shared;
  if(metaError)return <article><div className="status-banner warn" role="alert">{metaError}<button className="btn" onClick={()=>globalThis.location?.reload()}>重试</button></div></article>;
  if(!meta)return <article className="loading" role="status">正在读取本地目录与样本元数据…</article>;
  return <>
    <nav className="bo-topics" data-nav="topics" aria-label="专题导航" style={{display:'flex',alignItems:'center',justifyContent:'space-between',gap:12,flexWrap:'wrap'}}>
      <div style={{display:'flex',alignItems:'center',gap:8,flexWrap:'wrap'}}>
        {TOPICS.map(([key,label])=><a key={key} href={`#/${key}`} data-route={key} aria-current={route===key?'page':undefined}>{label}</a>)}
      </div>
      <div style={{display:'flex',alignItems:'center',gap:10,flexWrap:'wrap',marginLeft:'auto'}}>
        {activeWorkspace&&(
          <span
            data-active-workspace={activeWorkspace.id||''}
            title={workspaceDirty?'当前方案有未保存改动':`当前方案：${activeWorkspace.name}`}
            style={{
              display:'inline-flex',
              alignItems:'center',
              gap:5,
              fontSize:12,
              padding:'3px 8px',
              borderRadius:999,
              border:'1px solid var(--border)',
              background:'var(--glass-control, transparent)',
              color:'var(--secondary)',
              maxWidth:240,
              overflow:'hidden',
              textOverflow:'ellipsis',
              whiteSpace:'nowrap',
            }}
          >
            <span>当前方案：{activeWorkspace.name}</span>
            {workspaceDirty&&<span aria-label="有未保存改动" style={{color:'var(--terracotta)',fontSize:10}}>●</span>}
          </span>
        )}
        <button type="button" className="btn primary small" onClick={openSaveModal}>保存快照</button>
      </div>
    </nav>
    {workspaceBanner&&(
      <div
        className={`status-banner ${workspaceBanner.kind==='warn'?'warn':'ok'}`}
        role="status"
        style={{display:'flex',alignItems:'center',justifyContent:'space-between',gap:12,marginBottom:10}}
      >
        <span>{workspaceBanner.text}</span>
        <button type="button" className="btn small" onClick={()=>setWorkspaceBanner(null)}>关闭</button>
      </div>
    )}
    <section data-page="config" hidden={route!=='config'} data-range-start={shared.start} data-range-end={shared.end}>
      <PublicConfig active={route==='config'} adapter={adapter} meta={meta} selectedMap={selectedMap} shared={shared} onItems={mergeItems} onMembers={onMembers} onToggle={onToggle} onRange={onRange} onReset={onReset} dataRevision={dataRevision}/>
    </section>
    <section data-page="market" hidden={route!=='market'} data-range-start={marketScope.start} data-range-end={marketScope.end}>
      <Observatory adapter={adapter} meta={meta} selectedMap={selectedMap} shared={marketScope} active={route==='market'} onToggle={onToggle} onRange={onMarketRange} onUseDefault={marketRange?()=>onMarketRange(null):undefined} defaultStart={shared.start} onSelectionItems={mergeSelectionItems} dataRevision={dataRevision} marketRange={marketRange} stateRef={marketStateRef} restoreSignal={marketRestoreSignal} onStateChange={handleChildStateChange}/>
    </section>
    <section data-page="chips" hidden={route!=='chips'} data-range-start={shared.start} data-range-end={shared.end}>
      <ChipsPanel adapter={adapter} meta={meta} selectedMap={selectedMap} shared={shared} active={route==='chips'} dataRevision={dataRevision} stateRef={chipsStateRef} restoreSignal={chipsRestoreSignal} onStateChange={handleChildStateChange}/>
    </section>
    <SaveWorkspaceModal
      open={saveModalOpen}
      onClose={()=>{if(!savingWorkspace)setSaveModalOpen(false);}}
      onSave={handleSaveWorkspace}
      activeWorkspace={activeWorkspace}
      initialSnapshot={saveModalSnapshot}
      bondNameMap={bondNameMap}
      currentRoute={route}
      saving={savingWorkspace}
      error={saveError}
    />
  </>;
}
export default DashboardContent;
