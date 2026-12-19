import React,{useCallback,useEffect,useMemo,useRef,useState} from 'react';
import {DIRECTORY_PAGE_SIZE} from '../content/shared/workbook/workbookModel.js';
import {isTerminal,useActivePlan,useImportPlan} from '../shell/useImportPlan.js';
import {chinaTodayIso,computeLifeCycleRange,defaultChinaThreeMonthsRange,shiftChinaMonths,shiftChinaYears} from './import/dateRange.js';
import './import/import.css';

const STEPS = [['select','圈定债券名单'],['configure','设定周期与通道'],['estimate','执行前汇总预估'],['run','持久化执行']];
const TERMINAL = new Set(['COMPLETED','ABANDONED']);

function StepBar({step}){
  return <ol className="import-steps" aria-label="导入步骤">
    {STEPS.map(([key,label],index)=><li key={key} className={index===step?'is-current':index<step?'is-done':undefined} aria-current={index===step?'step':undefined}>
      <span className="step-number">{index+1}</span><span>{label}</span>
    </li>)}
  </ol>;
}

/** Banner for any *open* plan (DRAFT included).
 *
 * A DRAFT exists from the moment the user confirms the wizard; if the window closed before
 * the run started it must be recoverable rather than silently occupying the lock forever.
 */
function ActivePlanBanner({plan,onResume,onView,onAbandon,onDiscard,onAskAbandon,busy}){
  if(!plan)return null;
  const draft=plan.status==='DRAFT';
  const paused=plan.status==='PAUSED_CAPTCHA'||plan.status==='PAUSED_USER';
  const running=plan.status==='RUNNING';
  return <section className="status-banner warn" role="alert" data-active-plan data-plan-status={plan.status}>
    <div>
      <strong>{draft?'存在已确认但尚未执行的方案':plan.status==='PAUSED_CAPTCHA'?'采集已暂停：需要人工完成 DM 验证':'存在未完成的导入方案'}</strong>
      <span className="sub"> · 方案 <code>{plan.plan_id}</code>（{plan.total_bonds} 只 · 已处理 <b className="num">{plan.completed_bonds}</b>{plan.failed_bonds?` · 失败 ${plan.failed_bonds}`:''}）。
        未释放前不能新建方案。</span>
    </div>
    <div className="btn-row">
      {draft
        ? <button type="button" className="btn primary" disabled={busy} onClick={onResume}>继续这个方案</button>
        : running
          ? <button type="button" className="btn primary" disabled={busy} onClick={onView}>查看执行进度</button>
          : <button type="button" className="btn primary" disabled={busy||!paused} onClick={onResume}>继续续传</button>}
      {draft
        ? <button type="button" className="btn" disabled={busy} onClick={onAskAbandon}>删除草稿</button>
        : <button type="button" className="btn danger" disabled={busy} onClick={onAskAbandon}>放弃方案</button>}
    </div>
  </section>;
}

/** One row of the confirmed list: identity plus where it came from. */
function SelectionList({bonds,onRemove}){
  if(!bonds.length)return <p className="sub">尚未加入任何债券。</p>;
  return <div className="table-scroll" style={{maxHeight:260}}>
    <table data-import-selection aria-label="已确认的采集名单">
      <thead><tr><th>代码</th><th>简称</th><th>发行人</th><th>市场</th><th>本地状态</th><th>操作</th></tr></thead>
      <tbody>{bonds.map(bond=><tr key={bond.bond_code}>
        <td className="mono">{bond.bond_code}</td><td>{bond.short_name}</td><td>{bond.issuer}</td><td>{bond.market}</td>
        <td>{bond.local?<span className="pill ok">本地已有</span>:<span className="pill warn">新券</span>}</td>
        <td><button type="button" className="btn small" onClick={()=>onRemove(bond.bond_code)}>移出</button></td>
      </tr>)}</tbody></table>
  </div>;
}

/** Paste parser: split on newlines, spaces and both comma forms. */
export function parseTokens(text){
  return String(text||'').split(/[\s,，、;；]+/).map(value=>value.trim()).filter(Boolean);
}

/** Default issuer-pool filters (R3.1): active only, all markets, exercise/YTE basis for
 *  callable bonds (maturity always for plain bonds), remaining tenor strictly > 1 year,
 *  no upper bound and no valuation bounds.  Explicit paste/local selections bypass them. */
const DEFAULT_FILTERS=()=>({
  markets:['IB','SZ','SH','BJ'],basis:'default',tenorPreset:'gt1y',tenorMin:'1',tenorMax:'',yieldMin:'',yieldMax:'',
  status:'active',nodeDate:'',volumeMin:'',volumeMax:'',daysMin:'',daysMax:'',page:1,pageSize:50,
  sort:'code',sortDir:'asc',
});
const parseFilterPayload=f=>{
  const num=value=>value===''||value===null||value===undefined?null:Number(value);
  return {
    markets:f.markets,basis:f.basis,status:f.status,strict_tenor_min:true,
    tenor_min:num(f.tenorMin),tenor_max:num(f.tenorMax),
    yield_min:num(f.yieldMin),yield_max:num(f.yieldMax),
    node_date:f.nodeDate||null,volume_min:num(f.volumeMin),volume_max:num(f.volumeMax),
    days_min:num(f.daysMin),days_max:num(f.daysMax),page:f.page,page_size:f.pageSize,
    sort:f.sort||'code',sort_dir:f.sortDir||'asc',
  };
};
const fmtPct=value=>value===null||value===undefined?'—':`${Number(value).toFixed(4)}%`;
const fmtYi=value=>value===null||value===undefined||value===''?'未知':`${(Number(value)/10000).toFixed(2)} 亿元`;
const fmtTenor=value=>value===null||value===undefined?'—':`${Number(value).toFixed(2)} 年`;

function SearchPanel({adapter,onConfirm,confirmed}){
  const [mode,setMode]=useState('issuer');
  const [keyword,setKeyword]=useState('');
  const [issuers,setIssuers]=useState([]);
  const [issuer,setIssuer]=useState(null);
  const [issuerResult,setIssuerResult]=useState(null);
  const [filters,setFilters]=useState(DEFAULT_FILTERS);
  const [paste,setPaste]=useState('');
  const [pasteResult,setPasteResult]=useState(null);
  const [pickedMap,setPickedMap]=useState({});
  const [pasteChoices,setPasteChoices]=useState({});
  const [pasteExcluded,setPasteExcluded]=useState({});
  const [pasteMatched,setPasteMatched]=useState({});
  const [loading,setLoading]=useState(false);
  const [issuerSearching,setIssuerSearching]=useState(false);
  const [error,setError]=useState('');
  const seq=useRef(0);
  const issuerSeq=useRef(0);
  const poolSeq=useRef(0);

  // U1: Explicit issuer search only (button click or Enter when not IME-composing).
  const runIssuerSearch=async()=>{
    const trimmed=keyword.trim();
    if(!trimmed||issuerSearching)return;
    const id=++issuerSeq.current;
    poolSeq.current+=1;
    setIssuerSearching(true);setLoading(true);setError('');
    setIssuers([]);setIssuer(null);setIssuerResult(null);setPickedMap({});
    try{
      const value=await adapter.searchDmIssuers({keyword:trimmed,limit:50},{signal:undefined});
      if(id!==issuerSeq.current)return;
      setIssuers(value.issuers||[]);setError('');
    }catch(reason){
      if(id===issuerSeq.current){setIssuers([]);setError(reason.message||'DM 搜索失败')}
    }finally{
      if(id===issuerSeq.current){setIssuerSearching(false);setLoading(false)}
    }
  };

  const loadPool=async(confirmedIssuer,nextFilters,options={})=>{
    if(!confirmedIssuer)return;
    const id=++poolSeq.current;
    setLoading(true);setError('');
    if(options.refresh)setPickedMap({});
    try{
      const value=await adapter.searchDmBonds({
        issuer_full_name:confirmedIssuer.full_name,
        com_uni_code:confirmedIssuer.com_uni_code,
        filters:parseFilterPayload(nextFilters),
        node_date:nextFilters.nodeDate||null,
        refresh:Boolean(options.refresh),
      });
      if(id!==poolSeq.current)return;
      setIssuerResult(value);
    }catch(reason){if(id===poolSeq.current){setIssuerResult(null);setError(reason.message||'主体债券明细读取失败')}}
    finally{if(id===poolSeq.current)setLoading(false)}
  };

  const confirmIssuer=candidate=>{
    issuerSeq.current+=1;poolSeq.current+=1;
    setIssuer(candidate);setIssuerResult(null);setError('');setPickedMap({});
    setIssuerSearching(false);setLoading(false);
    setFilters(DEFAULT_FILTERS());
  };
  // Typing only updates the keyword; the previous issuer list and confirmed basket stay visible
  // until the user explicitly clicks "查询发行人" or switches issuer.
  const onKeywordChange=value=>{
    setKeyword(value);
    setError('');
  };
  const onPasteChange=value=>{
    seq.current+=1;
    setPaste(value);
    setPasteResult(null);setPasteChoices({});setPasteExcluded({});setPasteMatched({});
    setError('');setLoading(false);
  };
  const patchFilter=(field,value)=>{
    setFilters(previous=>({...previous,[field]:value,page:field==='page'?value:1}));
  };
  const setTenorPreset=preset=>{
    const next=preset==='gt1y'
      ? {...filters,tenorPreset:'gt1y',tenorMin:'1',tenorMax:'',page:1}
      : preset==='custom'
        ? {...filters,tenorPreset:'custom',page:1}
        : {...filters,tenorPreset:'all',tenorMin:'',tenorMax:'',page:1};
    setFilters(next);
    if(issuerResult)loadPool(issuer,next);
  };
  const applyFilters=nextFilters=>{
    const payload=nextFilters?{...filters,...nextFilters}:filters;
    if(payload.tenorMin!==''&&payload.tenorMax!==''&&Number(payload.tenorMin)>Number(payload.tenorMax)){
      setError('剩余期限下限不能大于上限');return;
    }
    if(payload.yieldMin!==''&&payload.yieldMax!==''&&Number(payload.yieldMin)>Number(payload.yieldMax)){
      setError('估值下限不能大于上限');return;
    }
    setError('');
    loadPool(issuer,nextFilters?{page:1,...payload}:payload);
  };
  const clearTenorBounds=()=>{
    const next={...filters,tenorPreset:'all',tenorMin:'',tenorMax:'',page:1};
    setFilters(next);
    if(issuerResult)loadPool(issuer,next);
  };
  const resetFilters=()=>{
    const next=DEFAULT_FILTERS();
    setFilters(next);
    if(issuer&&issuerResult)loadPool(issuer,next);
  };
  const toggleMarket=market=>{
    const current=filters.markets.includes(market)?filters.markets.filter(item=>item!==market):[...filters.markets,market];
    if(!current.length)return;
    const next={...filters,markets:current,page:1};
    setFilters(next);
    if(issuerResult)applyFilters(next);
  };

  const runPaste=async()=>{
    const tokens=parseTokens(paste);
    if(!tokens.length){setError('请输入至少一个代码或简称');return}
    const id=++seq.current;
    setLoading(true);setError('');setIssuerResult(null);
    setPasteResult(null);setPasteChoices({});setPasteExcluded({});setPasteMatched({});
    try{
      const value=await adapter.searchDmBonds({tokens:[...new Set(tokens)]});
      if(id!==seq.current)return;
      setPasteResult({...value,rawInputs:tokens});
      setPasteMatched(Object.fromEntries((value.matched||[]).map(item=>[item.bond_code,true])));
      setPickedMap({});setPasteChoices({});setPasteExcluded({});
    }catch(reason){if(id===seq.current){setPasteResult(null);setError(reason.message||'解析失败')}}
    finally{if(id===seq.current)setLoading(false)}
  };

  const addIssuerPicked=()=>{
    const list=Object.values(pickedMap);
    if(!list.length)return;
    onConfirm(list,issuerResult?.selection_token);
    setPickedMap({});
  };
  const pasteSelection=useMemo(()=>{
    if(!pasteResult)return {chosen:[],remaining:[],outcomes:[],canSubmit:false};
    const chosen=[];
    const remaining=[];
    const seen=new Set();
    const key=text=>text.trim().toUpperCase();
    const matches=new Map(pasteResult.matched.map(bond=>[key(bond.input||bond.bond_code),bond]));
    const groups=new Map(pasteResult.ambiguous.map(group=>[key(group.input),group]));
    const unknown=new Map(pasteResult.unrecognized.map(item=>[key(item.input),item]));
    const outcomes=pasteResult.rawInputs.map(raw_input=>{
      const normalized=key(raw_input);
      const group=groups.get(normalized);
      const item=unknown.get(normalized);
      const bond=group?group.candidates.find(b=>b.bond_code===pasteChoices[group.input]):matches.get(normalized);
      const excluded=pasteExcluded[group?.input||item?.input||raw_input]||(!group&&bond&&!pasteMatched[bond.bond_code]);
      const base={raw_input,normalized,entered_plan:false,final_code:null};
      if(!bond||excluded){
        if(!excluded)remaining.push(raw_input);
        return {...base,decision:'excluded',reason:item?.reason||'人工排除'};
      }
      if(seen.has(bond.bond_code))return {...base,decision:'duplicate',final_code:bond.bond_code,reason:'本批重复'};
      seen.add(bond.bond_code);chosen.push(bond);
      return {...base,decision:'confirmed',final_code:bond.bond_code,entered_plan:true,reason:group?'歧义人工选定':'精确匹配'};
    });
    return {chosen,remaining,outcomes,canSubmit:chosen.length>0&&remaining.length===0};
  },[pasteResult,pasteChoices,pasteExcluded,pasteMatched]);

  const resolvePaste=async()=>{
    if(!pasteResult)return;
    const {chosen,remaining,outcomes}=pasteSelection;
    if(remaining.length){setError(`仍有未处理条目：${remaining.join('、')}（请选择候选或明确排除）`);return}
    if(!chosen.length){setError('没有可加入的条目');return}
    const requestId=++seq.current;
    let finalBonds=chosen;
    let finalToken=pasteResult.selection_token;
    if(adapter.enrichImportBonds){
      setLoading(true);
      try{
        const enriched=await adapter.enrichImportBonds({
          bonds:chosen,
          selection_tokens:pasteResult.selection_token?[pasteResult.selection_token]:[],
        });
        if(requestId!==seq.current)return;
        if(enriched?.bonds?.length!==chosen.length||!chosen.every(b=>enriched.bonds.some(row=>row.bond_code===b.bond_code))){
          setError('返回名单不一致，请重新解析');return;
        }
        const pending=enriched.bonds.filter(b=>b.fundamentals_status==='pending');
        if(pending.length){
          setError(pending.map(b=>`${b.bond_code}：${b.fundamentals_reason||'待核基本要素'}`).join('；')+'。请重试或取消勾选后再加入');return;
        }
        finalBonds=enriched.bonds;
        if(enriched?.selection_token)finalToken=enriched.selection_token;
      }catch(reason){
        if(requestId===seq.current)setError(reason?.message||'补齐基本要素失败，请重试');
        return;
      }finally{if(requestId===seq.current)setLoading(false)}
    }
    onConfirm(finalBonds,finalToken,outcomes);
    setPasteResult(null);setPaste('');setPickedMap({});setPasteMatched({});setPasteChoices({});setPasteExcluded({});
  };

  const known=new Set(confirmed.map(bond=>bond.bond_code));
  const items=issuerResult?.items||[];
  const totalPages=Math.max(1,Math.ceil((issuerResult?.total||0)/(issuerResult?.page_size||50)));
  const pickedCodes=Object.keys(pickedMap);
  const visibleCodeSet=new Set(items.map(item=>item.bond_code));
  const hiddenPickedCount=pickedCodes.filter(code=>!visibleCodeSet.has(code)).length;
  const selectableVisible=items.filter(bond=>!known.has(bond.bond_code));
  const allVisiblePicked=selectableVisible.length>0&&selectableVisible.every(bond=>Boolean(pickedMap[bond.bond_code]));
  const togglePicked=(bond,on)=>setPickedMap(previous=>{
    if(on)return {...previous,[bond.bond_code]:bond};
    const next={...previous};
    delete next[bond.bond_code];
    return next;
  });
  const selectAllVisible=()=>{
    if(!selectableVisible.length)return;
    setPickedMap(previous=>{
      const next={...previous};
      for(const bond of selectableVisible)next[bond.bond_code]=bond;
      return next;
    });
  };
  const clearAllPicked=()=>setPickedMap({});
  const matchedBonds=pasteResult?.matched||[];
  const allPasteMatched=matchedBonds.length>0&&matchedBonds.every(bond=>Boolean(pasteMatched[bond.bond_code]));
  const anyPasteMatched=matchedBonds.some(bond=>Boolean(pasteMatched[bond.bond_code]));
  const selectAllPaste=()=>setPasteMatched(Object.fromEntries(matchedBonds.map(bond=>[bond.bond_code,true])));
  const clearAllPaste=()=>setPasteMatched({});

  return <section className="card" aria-label="DM 搜券">
    <div className="card-head"><div><h2>从 DM 查找债券</h2><p className="sub">关键词仅联想发行人；确认全称与主体编号后读取 DM「流通中债券 → 债券明细」正式来源并逐页取齐（关键词证券结果不替代主体明细）。搜索只读，不写入任何数据。</p></div>
      <div className="tabs"><button type="button" aria-pressed={mode==='issuer'} onClick={()=>{seq.current+=1;issuerSeq.current+=1;poolSeq.current+=1;setMode('issuer');setPasteResult(null);setPasteChoices({});setPasteExcluded({});setPasteMatched({});setLoading(false);setError('')}}>发行人搜索</button>
        <button type="button" aria-pressed={mode==='paste'} onClick={()=>{seq.current+=1;issuerSeq.current+=1;poolSeq.current+=1;setMode('paste');setPickedMap({});setLoading(false);setIssuerSearching(false);setError('')}}>批量粘贴</button></div></div>
    {mode==='issuer'?<>
      <div className="toolbar">
        <label>关键词<input aria-label="DM 搜索关键词" type="search" value={keyword} placeholder="输入发行人简称 / 全称片段" onChange={event=>onKeywordChange(event.target.value)} onKeyDown={event=>{if(event.key==='Enter'&&!event.nativeEvent?.isComposing){event.preventDefault();runIssuerSearch()}}}/></label>
        <button type="button" className="btn primary" disabled={!keyword.trim()||issuerSearching} onClick={runIssuerSearch}>{issuerSearching?'查询中…':'查询发行人'}</button>
        {loading&&<span className="sub" role="status">DM 查询中…</span>}
      </div>
      {!!issuers.length&&<div data-issuer-candidates>
        <p className="sub">请选择并确认发行主体（切换主体不会清空下方已加入的采集名单）：</p>
        <div className="table-scroll" style={{maxHeight:200}}><table aria-label="发行人候选">
          <thead><tr><th>主体全称</th><th>简称</th><th>主体编号</th><th>操作</th></tr></thead>
          <tbody>{issuers.map(candidate=>{
            const isCurrent=Boolean(issuer&&issuer.com_uni_code===candidate.com_uni_code&&issuer.full_name===candidate.full_name);
            return <tr key={`${candidate.com_uni_code}-${candidate.full_name}`} className={isCurrent?'is-selected':undefined}>
              <td>{candidate.full_name}</td><td>{candidate.short_name||'—'}</td><td className="mono">{candidate.com_uni_code??'—'}</td>
              <td><button type="button" className={`btn small${isCurrent?'':' primary'}`} disabled={!candidate.full_name||!candidate.com_uni_code||isCurrent} onClick={()=>confirmIssuer(candidate)}>{isCurrent?'当前主体':'确认此主体'}</button></td>
            </tr>;
          })}</tbody></table></div>
      </div>}
      {issuer&&<div className="status-banner" role="status" data-issuer-confirmed>
        <div><strong>已确认主体 · {issuer.full_name}</strong><span className="sub"> · 主体编号 <code>{issuer.com_uni_code}</code></span></div>
        <button type="button" className="btn small" onClick={()=>{issuerSeq.current+=1;poolSeq.current+=1;setIssuer(null);setIssuerResult(null);setError('')}}>修改主体输入</button>
      </div>}
      {issuer&&<>
        <div className="bo-controls" data-issuer-filters>
          <span className="sub">市场</span>{['IB','SZ','SH','BJ'].map(market=><label className="label-check" key={market}><input type="checkbox" checked={filters.markets.includes(market)} onChange={()=>toggleMarket(market)}/>{market}</label>)}
          <label>含权券口径<select aria-label="含权券期限与估值口径" value={filters.basis} onChange={event=>patchFilter('basis',event.target.value)}>
            <option value="default">行权（默认，普通券按到期）</option><option value="exercise">行权（YTE）</option><option value="maturity">到期（YTM）</option></select></label>
          <label>存续状态<select aria-label="存续状态筛选" value={filters.status} onChange={event=>patchFilter('status',event.target.value)}>
            <option value="active">仅存续</option><option value="matured">仅已到期</option><option value="all">全部</option></select></label>
          <label>估值区间(%)<span className="sub">下限</span><input aria-label="估值下限" type="number" step="any" value={filters.yieldMin} onChange={event=>patchFilter('yieldMin',event.target.value)} placeholder="不限" style={{width:84}}/>
            <span className="sub">至</span><input aria-label="估值上限" type="number" step="any" value={filters.yieldMax} onChange={event=>patchFilter('yieldMax',event.target.value)} placeholder="不限" style={{width:84}}/></label>
          <div className="bo-inline-group" role="group" aria-label="剩余期限(年)">
            <span className="sub">剩余期限(年)</span>
            <button type="button" className={`btn small${filters.tenorPreset==='all'?' primary':''}`} onClick={()=>setTenorPreset('all')}>不限</button>
            <button type="button" className={`btn small${filters.tenorPreset==='gt1y'?' primary':''}`} onClick={()=>setTenorPreset('gt1y')}>严格大于 1 年</button>
            <label><span className="sub">&gt;</span><input aria-label="期限严格下限" type="number" step="any" value={filters.tenorMin} onChange={event=>{patchFilter('tenorPreset','custom');patchFilter('tenorMin',event.target.value)}} placeholder="不限" style={{width:84}}/></label>
            <label><span className="sub">至</span><input aria-label="期限上限" type="number" step="any" value={filters.tenorMax} onChange={event=>{patchFilter('tenorPreset','custom');patchFilter('tenorMax',event.target.value)}} placeholder="不限" style={{width:84}}/></label>
          </div>
          <label>排序<select aria-label="主体候选排序" value={filters.sort} onChange={event=>{const next={...filters,sort:event.target.value,page:1};setFilters(next);if(issuerResult)applyFilters(next)}}>
            <option value="code">代码</option><option value="tenor">期限</option><option value="yield">估值</option><option value="volume">成交量</option><option value="days">成交天数</option><option value="maturity">到期日</option></select></label>
          <label>方向<select aria-label="主体候选排序方向" value={filters.sortDir} onChange={event=>{const next={...filters,sortDir:event.target.value,page:1};setFilters(next);if(issuerResult)applyFilters(next)}}>
            <option value="asc">升序</option><option value="desc">降序</option></select></label>
          <button type="button" className="btn small" onClick={clearTenorBounds}>清除期限</button>
          <button type="button" className="btn small" onClick={resetFilters}>重置筛选</button>
          <button type="button" className="btn small primary" disabled={loading} onClick={()=>applyFilters()}>查询债券</button>
          <button type="button" className="btn small" disabled={loading} onClick={()=>applyFilters()}>应用筛选</button>
          <button type="button" className="btn small" disabled={loading} data-refresh-issuer onClick={()=>loadPool(issuer,filters,{refresh:true})}>{loading?'刷新中…':'刷新主体明细'}</button>
        </div>
        <div className="bo-controls" data-issuer-more-filters>
          <label>节点日期<input aria-label="节点日期筛选" type="text" maxLength={10} placeholder="YYYY-MM-DD" value={filters.nodeDate} onChange={event=>patchFilter('nodeDate',event.target.value)} style={{width:120}}/></label>
          <label>成交量(万元) 下限<input aria-label="成交量下限" type="number" step="any" value={filters.volumeMin} onChange={event=>patchFilter('volumeMin',event.target.value)} placeholder="不限" style={{width:90}}/></label>
          <label>上限<input aria-label="成交量上限" type="number" step="any" value={filters.volumeMax} onChange={event=>patchFilter('volumeMax',event.target.value)} placeholder="不限" style={{width:90}}/></label>
          <label>成交天数 下限<input aria-label="成交天数下限" type="number" step="any" value={filters.daysMin} onChange={event=>patchFilter('daysMin',event.target.value)} placeholder="不限" style={{width:80}}/></label>
          <label>上限<input aria-label="成交天数上限" type="number" step="any" value={filters.daysMax} onChange={event=>patchFilter('daysMax',event.target.value)} placeholder="不限" style={{width:80}}/></label>
        </div>
      </>}
      {issuerResult&&<>
        {issuerResult.truncated&&<div className="status-banner warn" role="alert" data-issuer-truncated>
          <div><strong>主体明细未完整读取</strong><span className="sub"> · {issuerResult.scope_note}（已读 {issuerResult.detail_pages||0} 页 / 源声明 {issuerResult.detail_total??issuerResult.raw_count} 条）。可用批量粘贴按完整代码补录。</span></div>
        </div>}
        <p className="sub" data-issuer-summary>源明细 {issuerResult.detail_total??issuerResult.raw_count} 条（{issuerResult.detail_pages||1} 页，去重 {issuerResult.duplicates??0} 条，身份不符剔除 {issuerResult.mismatched_rows||0} 条） · 符合身份 {issuerResult.returned_count} 只 · 筛选后 <b className="num">{issuerResult.total}</b> 只 · 缺期限 {issuerResult.missing?.tenor||0} 只 · 缺估值 {issuerResult.missing?.yield||0} 只 · 缺成交量 {issuerResult.missing?.volume||0} 只 · 缺成交天数 {issuerResult.missing?.days||0} 只 · 缺节点观测 {issuerResult.missing?.node_date||0} 只{issuerResult.complete?' · 主体明细已完整读取':' · 主体明细读取不完整（'+ (issuerResult.incomplete_reason||'未知') +'）'}</p>
        {issuerResult.obs_window&&<p className="sub" data-obs-window>本地成交量/成交天数统计期：{issuerResult.obs_window.start||'未知'} ~ {issuerResult.obs_window.end||'未知'}（{issuerResult.obs_window.days||0}/{issuerResult.obs_window.requested||20} 个开市日）· 节点日期 {issuerResult.node_date||'未知'} · 源端当前估值无估值日期字段，单独标为未知；本地观测另列。</p>}
        <div className="table-scroll" style={{maxHeight:320}}>
          <table data-dm-candidates aria-label="DM 主体债券候选">
            <thead><tr><th><label className="label-check"><input aria-label="全选当前页债券" type="checkbox" disabled={!selectableVisible.length} checked={allVisiblePicked} onChange={event=>event.target.checked?selectAllVisible():clearAllPicked()}/>选择</label></th><th>代码</th><th>简称</th><th>市场</th><th className="num">发行规模(亿元)</th><th>期限 / 剩余</th><th className="num">中债行权(YTE)</th><th className="num">中债到期(YTM)</th><th>源估值口径/日期</th><th>本地覆盖与观测</th><th>成交量/天数(统计期)</th><th>状态</th></tr></thead>
            <tbody>{items.map(bond=>{
              const local=confirmed.find(item=>item.bond_code===bond.bond_code)||known.has(bond.bond_code);
              const coverage=bond.coverage?.first?`${bond.coverage.first}~${bond.coverage.last}`:'未收录';
              const sourceState=bond.source_valuation_state||{};
              const yteState=sourceState.YTE||(bond.source_yte_pct!=null?'valid':'source_null');
              const ytmState=sourceState.YTM||(bond.source_ytm_pct!=null?'valid':'source_null');
              const vLabel=state=>state==='valid'?'有效':state==='source_null'?'源端暂无估值':state==='not_queried'?'未查询':'提取失败';
              const volLabel=bond.volume_observed?`${Number(bond.volume_wan).toLocaleString('zh-CN')} 万元`:(bond.volume_wan===null?'未观测':'—');
              const daysLabel=bond.days_observed?`${bond.trade_days} 日`:(bond.trade_days===null?'未观测':'—');
              const yteDisplay=bond.source_yte_pct!=null?fmtPct(bond.source_yte_pct):(!bond.callable_flag?'—':vLabel(yteState));
              const yteTitle=bond.source_yte_pct!=null?vLabel(yteState):(!bond.callable_flag?'普通债无行权收益率':vLabel(yteState));
              return <tr key={bond.bond_code} className={known.has(bond.bond_code)?'is-selected':undefined}
                data-yte-state={yteState} data-ytm-state={ytmState} data-volume-observed={bond.volume_observed?'true':'false'}>
                <td><input aria-label={`选择主体券 ${bond.bond_code}`} type="checkbox" disabled={known.has(bond.bond_code)} checked={Boolean(pickedMap[bond.bond_code])} onChange={event=>togglePicked(bond,event.target.checked)}/></td>
                <td className="mono">{bond.bond_code}</td><td>{bond.short_name}</td><td>{bond.market}</td>
                <td className="num">{fmtYi(bond.issue_size_wan)}</td>
                <td>{bond.issue_tenor||'—'} · {bond.remaining_tenor_raw||'—'}{bond.callable_flag?' · 含权':''}</td>
                <td className="num" title={yteTitle}>{yteDisplay}</td>
                <td className="num" title={vLabel(ytmState)}>{bond.source_ytm_pct!=null?fmtPct(bond.source_ytm_pct):vLabel(ytmState)}</td>
                <td className="mono">{bond.local_valuation_date?`本地 ${bond.local_valuation_date}`:'源端估值日未知'}</td>
                <td className="mono">{local?'已加入':coverage}{bond.local_observed?'':' · 本地未观测'}</td>
                <td className="num">{volLabel} / {daysLabel}</td>
                <td>{bond.status==='matured'?'已到期':'存续'}</td>
              </tr>;
            })}</tbody></table>
        </div>
        {!items.length&&<p className="sub">当前筛选无候选；可清除期限/估值限制或切换主体状态后重试。</p>}
        <div className="btn-row">
          <span className="sub">已勾选 {pickedCodes.length} 只{hiddenPickedCount>0?`（含其他页或当前筛选外 ${hiddenPickedCount} 只）`:''}</span>
          <button type="button" className="btn small" disabled={!selectableVisible.length||allVisiblePicked} onClick={selectAllVisible}>一键全选</button>
          <button type="button" className="btn small" disabled={!pickedCodes.length} onClick={clearAllPicked}>一键取消</button>
          <button type="button" className="btn small" disabled={filters.page<=1||loading} onClick={()=>{patchFilter('page',filters.page-1);loadPool(issuer,{...filters,page:filters.page-1})}}>上一页</button>
          <span className="sub">第 {filters.page} / {totalPages} 页</span>
          <button type="button" className="btn small" disabled={filters.page>=totalPages||loading} onClick={()=>{patchFilter('page',filters.page+1);loadPool(issuer,{...filters,page:filters.page+1})}}>下一页</button>
          <button type="button" className="btn primary" disabled={!pickedCodes.length} onClick={addIssuerPicked}>加入清单</button>
        </div>
      </>}
    </>:<>
      <div className="toolbar">
        <label>粘贴代码或简称<textarea aria-label="批量粘贴债券" rows={3} value={paste} placeholder={'2228006.IB\n22中国银行二级01'} onChange={event=>onPasteChange(event.target.value)}/></label>
        <button type="button" className="btn primary" disabled={loading||!paste.trim()} onClick={runPaste}>{loading?'解析中…':'解析'}</button>
      </div>
      {pasteResult&&<>
        <p className="sub">解析结果：匹配 <b className="num">{pasteResult.matched.length}</b> · 重名 <b className="num">{pasteResult.ambiguous.length}</b> · 未识别 <b className="num">{pasteResult.unrecognized.length}</b> · 已选 <b className="num">{pasteSelection.chosen.length}</b> 只</p>
        <div className="table-scroll" style={{maxHeight:300}}>
          <table data-dm-resolved aria-label="粘贴解析结果">
            <thead><tr><th>处理</th><th>输入</th><th>代码</th><th>简称</th><th>发行人</th></tr></thead>
            <tbody>
              {pasteResult.matched.map(bond=><tr key={bond.input||bond.bond_code}>
                <td><label className="label-check"><input aria-label={`确认 ${bond.bond_code}`} type="checkbox" disabled={loading} checked={Boolean(pasteMatched[bond.bond_code])} onChange={event=>setPasteMatched(previous=>({...previous,[bond.bond_code]:event.target.checked}))}/>采用</label></td>
                <td>{bond.input||bond.bond_code}</td><td className="mono">{bond.bond_code}</td><td>{bond.short_name}</td><td>{bond.issuer}</td>
              </tr>)}
              {pasteResult.ambiguous.map(group=><React.Fragment key={`group-${group.input}`}>
                <tr><td colSpan={5}><strong>重名需逐项单选或排除 · {group.input}</strong></td></tr>
                {group.candidates.map(bond=><tr key={`${group.input}-${bond.bond_code}`}>
                  <td><input type="radio" name={`ambiguous-${group.input}`} aria-label={`选择 ${bond.bond_code}`} disabled={loading||Boolean(pasteExcluded[group.input])} checked={pasteChoices[group.input]===bond.bond_code} onChange={()=>{setPasteExcluded(previous=>({...previous,[group.input]:false}));setPasteChoices(previous=>({...previous,[group.input]:bond.bond_code}))}}/></td>
                  <td>{group.input}</td><td className="mono">{bond.bond_code}</td><td>{bond.short_name}</td><td>{bond.issuer}</td>
                </tr>)}
                <tr><td colSpan={5}><button type="button" className="btn small" disabled={loading} onClick={()=>{setPasteChoices(previous=>{const next={...previous};delete next[group.input];return next});setPasteExcluded(previous=>({...previous,[group.input]:true}))}}>排除此项（{group.input}）</button>{pasteExcluded[group.input]&&<span className="sub"> · 已明确排除</span>}</td></tr>
              </React.Fragment>)}
              {pasteResult.unrecognized.map(item=><tr key={`unknown-${item.input}`}>
                <td><button type="button" className="btn small" disabled={loading} onClick={()=>setPasteExcluded(previous=>({...previous,[item.input]:true}))}>排除</button></td>
                <td>{item.input}</td><td>—</td><td colSpan={2}>{item.reason||'DM 未找到唯一匹配'} {pasteExcluded[item.input]?'· 已明确排除':''}</td>
              </tr>)}
            </tbody></table>
        </div>
        <div className="btn-row">
          <span className="sub">手工粘贴不受期限筛选影响，加入后保留已有清单。</span>
          <button type="button" className="btn small" disabled={loading||!matchedBonds.length||allPasteMatched} onClick={selectAllPaste}>一键全选</button>
          <button type="button" className="btn small" disabled={loading||!anyPasteMatched} onClick={clearAllPaste}>一键取消</button>
          <button type="button" className="btn primary" disabled={loading||!pasteSelection.canSubmit} onClick={resolvePaste}>加入清单</button>
        </div>
      </>}
    </>}
    {error&&<p className="error" role="alert">{error}</p>}
  </section>;
}

function LocalSelector({adapter,onAdd,confirmed}){
  const [search,setSearch]=useState('');
  const [debounced,setDebounced]=useState('');
  const [items,setItems]=useState([]);
  const [total,setTotal]=useState(0);
  const [page,setPage]=useState(1);
  const [loading,setLoading]=useState(false);
  const request=useRef(0);
  useEffect(()=>{const timer=setTimeout(()=>{setDebounced(search.trim());setPage(1)},250);return()=>clearTimeout(timer)},[search]);
  useEffect(()=>{
    const seq=++request.current;let live=true;
    setLoading(true);
    adapter.listDatasetBonds({q:debounced,page,page_size:DIRECTORY_PAGE_SIZE})
      .then(value=>{if(live&&seq===request.current){setItems(value.items||[]);setTotal(value.total||0)}})
      .catch(()=>{if(live&&seq===request.current){setItems([]);setTotal(0)}})
      .finally(()=>{if(live&&seq===request.current)setLoading(false)});
    return ()=>{live=false};
  },[adapter,debounced,page]);
  const known=new Set(confirmed.map(bond=>bond.bond_code));
  const pages=Math.max(1,Math.ceil(total/DIRECTORY_PAGE_SIZE));
  return <section className="card" aria-label="本地选券">
    <div className="card-head"><div><h2>本地已有债券</h2><p className="sub">已收录的券可直接加入；新券请用上方 DM 搜索确认身份。</p></div>
      <span className="sub">共 {total.toLocaleString('zh-CN')} 只 · 每页 {DIRECTORY_PAGE_SIZE}</span></div>
    <div className="toolbar">
      <label>搜索<input aria-label="导入搜索债券" type="search" value={search} placeholder="代码 / 简称 / 发行人" onChange={event=>setSearch(event.target.value)}/></label>
      {loading&&<span className="sub" role="status">目录读取中…</span>}
    </div>
    <div className="table-scroll" style={{maxHeight:280}}>
      <table data-import-bonds aria-label="导入债券目录">
        <thead><tr><th>选择</th><th>代码</th><th>简称</th><th>发行人</th><th>市场</th></tr></thead>
        <tbody>{items.map(item=><tr key={item.id} className={known.has(item.id)?'is-selected':undefined}>
          <td><input aria-label={`导入选择 ${item.id}`} type="checkbox" disabled={known.has(item.id)} checked={known.has(item.id)} onChange={event=>{if(event.target.checked)onAdd({bond_code:item.id,short_name:item.name,issuer:item.issuer,market:item.market,issue_date:item.issueDate,interest_start:item.interestStart,list_date:item.list_date,maturity_date:item.maturityDate,local:true})}}/></td>
          <td className="mono">{item.id}</td><td>{item.name}</td><td>{item.issuer}</td><td>{item.market}</td>
        </tr>)}</tbody>
      </table>
    </div>
    <div className="pager"><span className="pager-info">第 {page} / {pages} 页</span>
      <span className="pager-controls">
        <button type="button" className="btn small" disabled={page<=1} onClick={()=>setPage(page-1)}>上一页</button>
        <button type="button" className="btn small" disabled={page>=pages} onClick={()=>setPage(page+1)}>下一页</button>
      </span></div>
  </section>;
}

export function validateImportDates(start,end){
  const iso=/^\d{4}-\d{2}-\d{2}$/;
  if(!iso.test(start||'')||!iso.test(end||''))return '日期格式必须为 YYYY-MM-DD';
  const a=new Date(start+'T00:00:00Z'),b=new Date(end+'T00:00:00Z');
  if(Number.isNaN(a.getTime())||Number.isNaN(b.getTime())||a.toISOString().slice(0,10)!==start||b.toISOString().slice(0,10)!==end)return '日期不是有效日期';
  if(start>end)return '开始日期不能晚于结束日期';
  return '';
}

function ConfigureStep({form,onChange,windAvailable,estimate,dateError}){
  return <section className="card" aria-label="导入配置">
    <div className="card-head"><div><h2>设定提取周期与通道</h2><p className="sub">通道互斥单选；补 Wind 缺口开关独立。日期按每券存续期在后端裁剪。</p></div></div>
    <div className="bo-controls">
      <label>开始日期<input aria-label="导入开始日期" type="text" inputMode="numeric" maxLength={10} placeholder="YYYY-MM-DD" value={form.start} onChange={event=>onChange('start',event.target.value)}/></label>
      <label>结束日期<input aria-label="导入结束日期" type="text" inputMode="numeric" maxLength={10} placeholder="YYYY-MM-DD" value={form.end} onChange={event=>onChange('end',event.target.value)}/></label>
    </div>
    <div className="btn-row">
      <button type="button" className="btn small" onClick={()=>onChange('rangePreset','1m')}>近1个月</button>
      <button type="button" className="btn small" onClick={()=>onChange('rangePreset','3m')}>近3个月</button>
      <button type="button" className="btn small" onClick={()=>onChange('rangePreset','6m')}>近6个月</button>
      <button type="button" className="btn small" onClick={()=>onChange('rangePreset','9m')}>近9个月</button>
      <button type="button" className="btn small" onClick={()=>onChange('rangePreset','1y')}>近一年</button>
      <button type="button" className="btn small" onClick={()=>onChange('rangePreset','3y')}>近三年</button>
      <button type="button" className="btn small" onClick={()=>onChange('rangePreset','life')}>存续全周期</button>
      <span className="sub">或直接输入自定义起止日期</span>
    </div>
    {dateError&&<p className="error" role="alert" data-import-date-error>{dateError}</p>}
    <fieldset className="import-channel"><legend>采集通道</legend>
      <label className="label-check"><input type="radio" name="channel" checked={form.channelMode==='DM_ONLY'} onChange={()=>onChange('channelMode','DM_ONLY')}/>极速降级模式（仅 DM）</label>
      <label className="label-check"><input type="radio" name="channel" checked={form.channelMode==='DM_WIND'} disabled={!windAvailable} onChange={()=>onChange('channelMode','DM_WIND')}/>完整模式（DM + Wind）{!windAvailable&&<span className="sub"> · 本机未检测到 Wind</span>}</label>
    </fieldset>
    <label className="label-check"><input type="checkbox" checked={form.backfillWindGaps} disabled={form.channelMode!=='DM_WIND'} onChange={event=>onChange('backfillWindGaps',event.target.checked)}/>同时补齐所选区间内已有日期的 Wind 缺口</label>
    {estimate&&<p className="sub">日期区间：每券实际起止以后端裁剪结果为准（预估表内可见）。</p>}
  </section>;
}

function EstimateStep({estimate,onRemove}){
  if(!estimate)return <p className="loading">正在计算缺口与预估…</p>;
  const {counts}=estimate;
  const risk=estimate.risk_level||'LOW';
  const riskLabel={HIGH:'高风险：大批次请保持 Excel 可用并预留时间',WARN:'提醒：批次较大，建议分批执行',LOW:'风险低'}[risk]||risk;
  const fmtSeconds=value=>value===undefined||value===null?'—':`${Math.round(value)} 秒（约 ${(value/60).toFixed(1)} 分钟）`;
  const confirmedTotal=estimate.total_bonds??estimate.plans.length;
  const attempted=estimate.attempted_bonds??estimate.plans.filter(plan=>plan.action_type!=='SKIP').length;
  return <section className="card" aria-label="导入预估">
    <div className="card-head"><div><h2>执行前汇总预估</h2><p className="sub">只读预检，不创建方案、不访问外部数据源。确认总数 {confirmedTotal} 只 · 实际待采 {attempted} 只。</p></div>
      <span className={`pill ${risk==='HIGH'?'danger':risk==='WARN'?'warn':'ok'}`} data-estimate-risk={risk}>{risk}</span></div>
    <div className={`status-banner ${risk==='HIGH'?'warn':risk==='WARN'?'warn':''}`} role="status" data-estimate-risk-banner><span>{riskLabel}</span></div>
    <div className="metric-grid">
      <div className="metric"><code>FULL</code><strong className="num">{counts.FULL}</strong><span className="sub">首次全量</span></div>
      <div className="metric"><code>INCREMENTAL</code><strong className="num">{counts.INCREMENTAL}</strong><span className="sub">增量补缺</span></div>
      <div className="metric"><code>WIND_GAP_ONLY</code><strong className="num">{counts.WIND_GAP_ONLY}</strong><span className="sub">仅补 Wind 缺口</span></div>
      <div className="metric"><code>SKIP</code><strong className="num">{counts.SKIP}</strong><span className="sub">无需采集</span></div>
    </div>
    <p className="sub">预估增量：DM 缺口 <b className="num">{estimate.dm_missing_days}</b> 日 · Wind 银行间缺口 <b className="num">{estimate.wind_ib_missing_days}</b> 日 · Wind 存量缺口 <b className="num">{estimate.wind_out_missing_days}</b> 日 · 预计新增 <b className="num">{estimate.estimated_rows??'—'}</b> 行 · 空间约 <b className="num">{estimate.estimated_bytes?`${(estimate.estimated_bytes/1024).toFixed(1)} KB`:'—'}</b></p>
    <p className="sub">预估耗时：DM <b className="num">{fmtSeconds(estimate.dm_seconds)}</b> · Wind <b className="num">{fmtSeconds(estimate.wind_seconds)}</b> · 合计 <b className="num" data-estimate-seconds>{fmtSeconds(estimate.estimated_seconds)}</b>{estimate.estimate_basis?.explicit_seconds_override?'（含显式覆盖参数）':''}</p>
    {estimate.estimate_basis&&<p className="sub" data-estimate-basis>估算依据：{estimate.estimate_basis.basis_note||'默认参数'} · DM 窗口 {estimate.dm_windows_total||0} 个 · Wind 批次 {estimate.wind_batches_total||0} 批 · 估值范围约 {Math.round((estimate.estimated_seconds||0)*0.7)}–{Math.round((estimate.estimated_seconds||0)*1.5)} 秒 · 仅统计采集耗时，不含人工暂停与网络等待。</p>}
    {confirmedTotal>0&&attempted===0&&<div className="status-banner" role="status" data-all-skip><span>{estimate.plans.every(p=>p.skip_reason==='已有覆盖')?'数据已完整，无需执行':'当前范围没有可采集的数据，请查看各券原因。'}</span></div>}
    <div className="table-scroll" style={{maxHeight:300}}>
      <table data-import-estimate><thead><tr><th>券码</th><th>简称</th><th>通道</th><th>动作</th><th>实际区间</th><th className="num">DM 缺口</th><th className="num">Wind 量价缺口</th><th className="num">Wind 存量缺口</th><th className="num">预计行数</th><th className="num">预计耗时</th><th>操作</th></tr></thead>
        <tbody>{estimate.plans.map(plan=><tr key={plan.bond_code}>
          <td className="mono">{plan.bond_code}</td><td>{plan.short_name||'—'}</td><td>{plan.channel_mode==='DM_WIND'?'DM+Wind':'仅 DM'}</td><td><span className="pill">{plan.action_type}</span>{plan.skip_reason&&<div className="sub">{plan.skip_reason}</div>}</td>
          <td className="mono">{plan.target_start||'—'} ~ {plan.target_end||'—'}{plan.dm_coverage_known===false&&<div className="sub" data-coverage-unknown>{plan.dm_coverage_note||'覆盖范围未知'}</div>}</td>
          <td className="num">{plan.dm_missing_dates.length}</td>
          <td className="num">{plan.wind_ib_missing_dates.length}</td>
          <td className="num">{plan.wind_out_missing_dates.length}</td>
          <td className="num">{plan.rows??'—'}</td>
          <td className="num">{plan.estimated_seconds===undefined?'—':fmtSeconds(plan.estimated_seconds)}</td>
          <td><button type="button" className="btn small" onClick={()=>onRemove(plan.bond_code)}>移出</button></td>
        </tr>)}</tbody></table>
    </div>
  </section>;
}

const ERROR_LABELS={ESTIMATE_STALE:'已确认的采集范围发生变化，请重新预估',WindControlError:'Wind 正控校验失败，请检查数据源后重试',WindUnavailableError:'Wind 暂不可用，请检查 Excel 和加载项后重试','DM_PERMISSION_DENIED':'当前 DM 账号没有该项业务数据权限，已停止并保留断点','DMAuthRequiredError':'DM 验证已失效，需本人重新验证','WIND_DRIVER_UNAVAILABLE':'Wind 驱动存在但未通过就绪/正控校验，本站未降级','EMPTY_BATCH_FOR_GAP':'请求来源未返回有效业务数据，未标记完成','INCOMPLETE_DM_VALUATIONS_FOR_GAP':'DM 返回缺失估值日期，未标记完成','INCOMPLETE_WIND_IB_FOR_GAP':'Wind 量价存在未确认日期，未标记完成','INCOMPLETE_WIND_OUTSTANDING_FOR_GAP':'Wind 存量存在未确认日期，未标记完成','RUNNER_FAILED':'采集器异常，已保留断点可继续','NETWORK_INTERRUPTED':'网络中断，已暂停并保留断点','IDENTITY_CONFLICT_COM_UNI_CODE':'确认发行人与源返回不一致，已零写入','IDENTITY_CONFLICT_BOND_UNI_CODE':'确认债券与源返回不一致，已零写入','NO_BUSINESS_ROWS_FOR_NEW_BOND':'未取得业务数据，未写入空壳主档，可稍后重查','WIND_DRIVER_ABSENT_FOR_GAP':'仅补 Wind 缺口但本机无可用 Wind 驱动，缺口保留','OFFLINE_SOURCE_FORBIDDEN_IN_RELEASE':'正式安装包禁止启用测试假源'};
function RunStep({plan,onPause,onRetry,onRefresh,busy,log,polling,error}){
  if(!plan)return null;
  const done=plan.items.filter(item=>item.status==='DONE'||item.status==='SKIPPED').length;
  const pct=plan.total_bonds?Math.round(done*100/plan.total_bonds):0;
  const terminal=TERMINAL.has(plan.status);
  const paused=plan.status==='PAUSED_USER'||plan.status==='PAUSED_CAPTCHA';
  const pausing=paused&&Boolean(plan.runner_exiting);
  const statusLabel=pausing?'正在暂停，等待当前批结束':paused?'已暂停':plan.status;
  const prog=plan.progress;
  const summary=plan.summary||{
    written_bonds:plan.items.filter(i=>i.status==='DONE'&&(i.written_rows===undefined||i.written_rows>0)).length,
    zero_write_bonds:plan.items.filter(i=>i.status==='DONE'&&i.written_rows===0).length,
    skipped_bonds:plan.items.filter(i=>i.status==='SKIPPED').length,
    failed_bonds:plan.failed_bonds||0,
  };
  const summaryText=summary.all_covered
    ?`无需新增写入（已覆盖 ${(summary.skipped_bonds||0)+(summary.zero_write_bonds||0)} 只）`
    :`本次写入 ${summary.written_bonds??0} 只${summary.skipped_bonds?` · 跳过 ${summary.skipped_bonds} 只`:''}${summary.zero_write_bonds?` · 无新增 ${summary.zero_write_bonds} 只`:''}${summary.failed_bonds?` · 失败 ${summary.failed_bonds} 只`:''}`;
  return <section className="card" aria-label="导入执行">
    <div className="card-head"><div><h2>执行方案 <code>{plan.plan_id}</code></h2><p className="sub">状态 <b data-plan-status>{plan.status}</b>（{statusLabel}） · <span data-plan-summary>{summaryText}</span>{polling&&plan.status==='RUNNING'?' · 后台执行中':''}</p></div>
      <div className="btn-row">
        <button type="button" className="btn primary" disabled={busy||terminal||plan.status!=='RUNNING'} onClick={onRefresh}>{busy?'刷新中…':'刷新进度'}</button>
        <button type="button" className="btn" disabled={busy||plan.status!=='RUNNING'} onClick={onPause}>暂停并保留断点</button>
        <button type="button" className="btn" disabled={!onRetry||busy||!plan.failed_bonds} onClick={onRetry}>仅重试失败项</button>
      </div></div>
    {prog&&!terminal&&<p className="sub" data-real-progress>当前券 <span className="mono">{prog.current_bond||'—'}</span> · 来源 {prog.source||'—'} · 阶段 {prog.stage} · 区间 {prog.date_start||'—'} ~ {prog.date_end||'—'} · 批次 {prog.current_batch}/{prog.total_batches} · 已推进 {prog.completed_units}/{prog.total_units}{prog.formula_count!=null?` · 公式 ${prog.formula_count} 条`:''} · 等待 {prog.waiting_seconds??0}s{prog.retry_hint?` · ${prog.retry_hint}`:''}</p>}
    {paused&&prog?.last_error&&prog.last_error!=='PAUSED_USER'&&<p className="error" role="alert">{ERROR_LABELS[prog.last_error]||prog.last_error}</p>}
    {error&&<p className="error" role="alert">{error}</p>}
    <div className="import-progress" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}><span style={{width:`${pct}%`}}/></div>
    <div className="table-scroll" style={{maxHeight:320}}>
      <table data-import-items><thead><tr><th>券码</th><th>动作</th><th>状态</th><th>结果 / 原因</th></tr></thead>
        <tbody>{plan.items.map(item=>{
          const detail=item.status==='FAILED'
            ?(item.error_message?(ERROR_LABELS[item.error_message]||item.error_message):'采集失败')
            :item.status==='SKIPPED'
              ?(item.skip_reason||'未记录跳过原因')
              :item.status==='DONE'
                ?(item.written_rows===0?'无新增行':item.written_rows>0?`已写入 ${item.written_rows} 行`:'已完成')
                :'—';
          return <tr key={item.bond_code}>
            <td className="mono">{item.bond_code}</td><td>{item.action_type}</td>
            <td><span className={`pill ${item.status==='DONE'?'ok':item.status==='FAILED'?'danger':''}`}>{item.status}</span></td>
            <td className="sub">{detail}</td>
          </tr>;
        })}</tbody></table>
    </div>
    {plan.input_outcomes_note&&<p className="sub">{plan.input_outcomes_note}</p>}
    {Array.isArray(plan.input_outcomes)&&plan.input_outcomes.length>0&&<details style={{marginTop:10}} data-input-outcomes>
      <summary className="sub">输入去向追溯（共 {plan.input_outcomes.length} 条输入）</summary>
      <div className="table-scroll" style={{maxHeight:180,marginTop:6}}>
        <table><thead><tr><th>原始输入</th><th>去向</th><th>最终券码</th><th>原因</th></tr></thead>
          <tbody>{plan.input_outcomes.map((o,idx)=><tr key={`${o.raw_input}-${idx}`}>
            <td className="mono">{o.raw_input}</td><td>{{confirmed:'已确认',excluded:'已排除',duplicate:'重复'}[o.decision]||o.decision}</td><td className="mono">{o.final_code||'—'}</td><td className="sub">{o.reason||'—'}</td>
          </tr>)}</tbody></table>
      </div>
    </details>}
    {plan.items.some(item=>{try{const c=JSON.parse(item.checkpoint_json||'{}');return (c.confirmed_empty_dates||[]).length>0}catch{return false}})?<p className="sub" data-partial-valuation-note>部分日期源端确认暂无估值（已写入其他有效业务数据，后续可补查）；未写入零值估值行。</p>:null}
    {plan.items.some(item=>{try{const c=JSON.parse(item.checkpoint_json||'{}');return (c.extraction_failed_dates||[]).length>0}catch{return false}})?<p className="sub" data-failed-valuation-note>估值提取失败的券未写入，其他券的结果见上表。</p>:null}
    {terminal&&<p className="sub">方案已结束（{plan.status}）。已提交的数据保留；可开始新方案。</p>}
    {!!log.length&&<pre className="import-log" aria-label="执行日志">{log.join('\n')}</pre>}
  </section>;
}

export default function ImportPage({adapter,onDataChanged,dataRevision=0,shellPlanId='',setShellPlanId,shellPlan,shellPlanError,refreshShellPlan,shellActive,shellActiveError,shellActiveChecked,shellRefreshActive,shellSetActive}){
  const [step,setStep]=useState(0);
  const [confirmed,setConfirmed]=useState([]);
  const [inputOutcomes,setInputOutcomes]=useState([]);
  // Keep every confirmation token separately: a later search must not erase an earlier
  // search's proof for a new bond still present in the merged list.
  const [tokens,setTokens]=useState([]);
  const [form,setForm]=useState(()=>{const r=defaultChinaThreeMonthsRange();return {start:r.start,end:r.end,channelMode:'DM_ONLY',backfillWindGaps:false}});
  const [estimate,setEstimate]=useState(null);
  const [estimateStamp,setEstimateStamp]=useState('');
  const [planId,setPlanIdState]=useState(shellPlanId||'');
  const setPlanId=useCallback(value=>{setPlanIdState(value);setShellPlanId?.(value)},[setShellPlanId]);
  useEffect(()=>{if(shellPlanId&&shellPlanId!==planId)setPlanIdState(shellPlanId)},[shellPlanId]);
  const [windAvailable,setWindAvailable]=useState(false);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [log,setLog]=useState([]);
  const [confirmAbandon,setConfirmAbandon]=useState(null);
  const [confirmRun,setConfirmRun]=useState(false);
  const [authWindow,setAuthWindow]=useState(null);
  const estimateSeq=useRef(0);

  const stampOf=list=>[list.map(bond=>bond.bond_code).sort().join(','),form.start,form.end,form.channelMode,form.backfillWindGaps?1:0].join('|');

  const notifyTerminal=useCallback(value=>{
    setLog(previous=>[...previous,`方案 ${value.plan_id} 结束：${value.status}`]);
    if(value.status==='COMPLETED')onDataChanged?.({
      plan_id:value.plan_id,
      bond_codes:value.items.filter(item=>item.status==='DONE').map(item=>item.bond_code),
    });
  },[onDataChanged]);

  // The shell holds the single plan observer so progress and the "return to plan" entry
  // survive page switches; when ImportPage is mounted without a shell (tests/legacy), fall
  // back to the local hooks.
  const shellProvided=typeof shellSetActive==='function';
  const localPlan=useImportPlan({adapter,planId,onTerminal:notifyTerminal,enabled:!shellProvided});
  const localActive=useActivePlan({adapter,enabled:!shellProvided});
  const plan=shellPlan??localPlan.plan;
  const pollError=shellPlanError??localPlan.error;
  const refresh=shellPlan!==undefined?refreshShellPlan:localPlan.refresh;
  const active=shellProvided?(shellActive??null):localActive.active;
  const activeError=shellProvided?(shellActiveError??''):localActive.error;
  const refreshActive=shellProvided?shellRefreshActive:localActive.refresh;
  const setActive=shellProvided?shellSetActive:localActive.setActive;
  const activeChecked=shellProvided?Boolean(shellActiveChecked):localActive.checked;

  useEffect(()=>{adapter.getWindStatus().then(value=>setWindAvailable(Boolean(value?.available))).catch(()=>setWindAvailable(false))},[adapter]);

  // When this page holds the observer fallback, keep the active banner mirrored.
  useEffect(()=>{
    if(shellProvided||!plan)return;
    if(isTerminal(plan.status))setActive(null);
    else setActive(plan);
  },[shellProvided,plan,setActive]);
  // A terminal plan also means the server-side active pointer is changing; re-read it so
  // the banner cannot keep a stale copy from the last poll.
  useEffect(()=>{
    if(plan&&isTerminal(plan.status))refreshActive();
  },[plan,refreshActive]);

  const pruneTokensFor=useCallback(async(keptCodes)=>{
    if(!tokens.length||!adapter.pruneSelectionToken)return;
    const revision=estimateSeq.current;
    try{
      const pruned=await adapter.pruneSelectionToken({selection_tokens:tokens,selection_token:tokens[0],bond_codes:keptCodes});
      if(revision===estimateSeq.current&&pruned?.selection_token)setTokens([pruned.selection_token]);
    }catch{/* best-effort: old tokens only authorise codes present in confirmed list */}
  },[adapter,tokens]);

  const addBond=useCallback((bond,nextToken)=>{
    estimateSeq.current+=1;setConfirmRun(false);setBusy(false);
    setConfirmed(previous=>previous.some(item=>item.bond_code===bond.bond_code)?previous:[...previous,bond]);
    setInputOutcomes(previous=>[...previous,{
      raw_input:bond.bond_code,final_code:bond.bond_code,decision:'confirmed',reason:'本地选择',
    }]);
    if(nextToken)setTokens(previous=>previous.includes(nextToken)?previous:[...previous,nextToken]);
    setEstimate(null);setEstimateStamp('');
  },[]);
  const addMany=useCallback((bonds,nextToken,outcomes=null)=>{
    estimateSeq.current+=1;setConfirmRun(false);setBusy(false);
    setConfirmed(previous=>{
      const codes=new Set(previous.map(bond=>bond.bond_code));
      return [...previous,...bonds.filter(bond=>!codes.has(bond.bond_code))];
    });
    const entries=outcomes||bonds.map(bond=>({
      raw_input:bond.bond_code,final_code:bond.bond_code,decision:'confirmed',reason:'主体选券',
    }));
    setInputOutcomes(previous=>[...previous,...entries]);
    if(nextToken)setTokens(previous=>previous.includes(nextToken)?previous:[...previous,nextToken]);
    setEstimate(null);setEstimateStamp('');
  },[]);

  // Any change to the deadline, channel or list invalidates the estimate the user approved;
  // bump the sequence so a late estimate response for the old inputs is discarded too.
  const patchForm=(field,value)=>{
    estimateSeq.current+=1;setConfirmRun(false);setBusy(false);
    if(field==='rangePreset')return;
    setForm(previous=>({
      ...previous,
      [field]:value,
      ...(field==='channelMode'&&value==='DM_ONLY'?{backfillWindGaps:false}:{}),
    }));
    setEstimate(null);setEstimateStamp('');
  };

  const requestEstimate=async(list=confirmed,nextForm=form)=>{
    if(!list.length){setError('名单为空');return}
    const dateMessage=validateImportDates(nextForm.start,nextForm.end);
    if(dateMessage){setError(dateMessage);return}
    const stamp=stampOf(list);const seq=++estimateSeq.current;
    setBusy(true);setError('');
    try{
      const value=await adapter.estimateImport({
        bond_codes:list.map(bond=>bond.bond_code),
        date_start:nextForm.start, date_end:nextForm.end,
        channel_mode:nextForm.channelMode, backfill_wind_gaps:nextForm.backfillWindGaps,
        selection_token:tokens[0]||undefined,
        selection_tokens:tokens,
      });
      if(seq!==estimateSeq.current)return;
      setEstimate(value);setEstimateStamp(stamp);setStep(2);
    }catch(reason){if(seq===estimateSeq.current){setError(reason.message||'预估失败');setEstimate(null);setEstimateStamp('');setStep(1)}}
    finally{if(seq===estimateSeq.current)setBusy(false)}
  };

  const dateError=validateImportDates(form.start,form.end);
  const applyPreset=preset=>{
    const end=chinaTodayIso();
    if(preset==='1m'){patchForm('start',shiftChinaMonths(end,-1));patchForm('end',end)}
    else if(preset==='3m'){patchForm('start',shiftChinaMonths(end,-3));patchForm('end',end)}
    else if(preset==='6m'){patchForm('start',shiftChinaMonths(end,-6));patchForm('end',end)}
    else if(preset==='9m'){patchForm('start',shiftChinaMonths(end,-9));patchForm('end',end)}
    else if(preset==='1y'){patchForm('start',shiftChinaYears(end,-1));patchForm('end',end)}
    else if(preset==='3y'){patchForm('start',shiftChinaYears(end,-3));patchForm('end',end)}
    else {const life=computeLifeCycleRange(confirmed);patchForm('start',life.start);patchForm('end',life.end)}
  };
  const runEstimate=()=>{
    const message=validateImportDates(form.start,form.end);
    if(message){setError(message);return}
    requestEstimate(confirmed,form);
  };

  const removeBond=useCallback(code=>{
    estimateSeq.current+=1;setConfirmRun(false);setBusy(false);
    const next=confirmed.filter(bond=>bond.bond_code!==code);
    setConfirmed(next);
    setInputOutcomes(previous=>previous.map(o=>o.final_code===code&&o.decision==='confirmed'?{...o,decision:'excluded',reason:'从待采名单移除',entered_plan:false}:o));
    setEstimate(null);setEstimateStamp('');
    // Drop confirmation proof for removed new bonds so it cannot be reused later.
    pruneTokensFor(next.map(bond=>bond.bond_code));
    if(step===2){
      if(!next.length){setStep(0);return}
      // Removing a bond from the approved estimate must recompute the estimate instead of
      // leaving stale rows or a disabled create button.
      requestEstimate(next,form);
    }
  },[confirmed,form,step,tokens,pruneTokensFor]);

  const configureSelection=async()=>{
    const missing=confirmed.filter(b=>!b.issue_date&&!b.interest_start&&!b.list_date);
    if(!missing.length){setStep(1);return}
    const revision=++estimateSeq.current;
    setBusy(true);setError('');
    try{
      const result=await adapter.enrichImportBonds({bonds:missing,selection_tokens:tokens});
      if(revision!==estimateSeq.current)return;
      const updates=new Map(result.bonds.map(row=>[row.bond_code,row]));
      const unresolved=missing.filter(b=>{
        const row=updates.get(b.bond_code);
        return !row||row.fundamentals_status==='pending'||!(row.issue_date||row.interest_start||row.list_date);
      });
      if(unresolved.length){
        setError(`待核基本要素：${unresolved.map(b=>b.bond_code).join('、')}。请重试、移除或通过完整代码重新选券。`);return;
      }
      setConfirmed(confirmed.map(b=>({...b,...updates.get(b.bond_code)})));
      if(result.selection_token)setTokens(previous=>[result.selection_token,...previous]);
      setStep(1);
    }catch(reason){if(revision===estimateSeq.current)setError(reason.message||'无法补齐基本要素，请重试')}
    finally{if(revision===estimateSeq.current)setBusy(false)}
  };
  const normalizedOutcomes=useMemo(()=>{
    const seen=new Set();
    return inputOutcomes.map(item=>{
      if(item.decision!=='confirmed')return item;
      if(seen.has(item.final_code))return {...item,decision:'duplicate',entered_plan:false,reason:'与已加入券重复'};
      seen.add(item.final_code);
      return {...item,entered_plan:true};
    });
  },[inputOutcomes]);
  const [latest,setLatest]=useState(null);
  const showLatest=async()=>{
    setBusy(true);setError('');
    try{
      const result=await adapter.getLatestImportResult();
      setLatest(result);
      if(!result)setError('暂无已结束的采集方案');
    }catch(reason){setError(reason.message||'读取最近结果失败')}
    finally{setBusy(false)}
  };
  const [creating,setCreating]=useState(false);
  const createPlan=async()=>{
    if(!estimateValid||creating)return;
    setCreating(true);
    setBusy(true);setError('');
    try{
      const created=await adapter.createImportPlan({
        bond_codes:confirmed.map(bond=>bond.bond_code),
        date_start:form.start, date_end:form.end,
        channel_mode:form.channelMode, backfill_wind_gaps:form.backfillWindGaps,
        selection_token:tokens[0]||undefined,
        selection_tokens:tokens,
        estimate_fingerprint:estimate?.estimate_fingerprint||undefined,
        input_outcomes:normalizedOutcomes.length?normalizedOutcomes:undefined,
      });
      setStep(3);
      setLog(previous=>[...previous,`方案 ${created.plan_id} 已创建（DRAFT），确认后启动后台采集`]);
      // One confirm starts the executor; progress is then polled, never a long request.
      await adapter.startImportPlan(created.plan_id);
      setPlanId(created.plan_id);
      setActive(created);
      setLog(previous=>[...previous,`方案 ${created.plan_id} 已派发后台执行`]);
    }catch(reason){
      if(reason.status===409){
        const activePlan=await refreshActive();
        setError(activePlan?`已有未完成方案 ${activePlan.plan_id}，请先继续或放弃`:'存在未完成方案');
      }else setError(reason.message||'创建方案失败');
    }finally{setCreating(false);setBusy(false)}
  };

  const pause=async()=>{
    if(!planId)return;
    setBusy(true);setError('');
    try{await adapter.pauseImportPlan(planId);await refresh();setLog(previous=>[...previous,'已请求暂停：当前券完成后停在下一只券前'])}
    catch(reason){setError(reason.message||'暂停失败')}
    finally{setBusy(false)}
  };
  const retry=async()=>{
    if(!planId)return;
    setBusy(true);setError('');
    try{
      const value=await adapter.retryFailedImport(planId);
      setLog(previous=>[...previous,`已重置 ${value.retried} 只失败项，后台继续执行`]);
      // The server re-dispatches the executor; the existing plan observer keeps polling
      // this plan ID, and a manual refresh picks up the RUNNING snapshot immediately.
      await refresh?.();
      await refreshActive?.();
    }catch(reason){setError(reason.message||'重试失败')}
    finally{setBusy(false)}
  };

  // Reopening an open plan: a DRAFT is started by "continue"; a paused plan resumes.
  const openVerification=async()=>{
    setBusy(true);setError('');
    try{
      const state=await adapter.startDmAuthBrowser();
      setAuthWindow(state);
    }catch(reason){setError(reason.message||'无法打开验证窗口')}
    finally{setBusy(false)}
  };
  const completeVerification=async()=>{
    setBusy(true);setError('');
    try{
      const value=await adapter.completeDmAuthBrowser();
      setAuthWindow(null);
      if(value.ok){
        if(active){await adapter.resumeImportPlan(active.plan_id);setPlanId(active.plan_id);setStep(3);await refreshActive?.()}
        setLog(previous=>[...previous,'DM 验证成功，已继续执行方案']);
      }else setError(value.detail||value.reason||'验证未完成，请重新验证');
    }catch(reason){setError(reason.message||'验证收口失败')}
    finally{setBusy(false)}
  };
  const resumeActive=async()=>{
    const current=active;if(!current)return;
    setBusy(true);setError('');
    try{
      if(current.status==='DRAFT'){
        await adapter.startImportPlan(current.plan_id);
      }else{
        await adapter.resumeImportPlan(current.plan_id);
      }
      setPlanId(current.plan_id);setStep(3);
      setLog(previous=>[...previous,`方案 ${current.plan_id} 已进入 RUNNING`]);
      await refreshActive();
    }catch(reason){setError(reason.message||'恢复失败')}
    finally{setBusy(false)}
  };
  const abandonPlan=async(current)=>{
    if(!current)return;
    setBusy(true);setError('');
    try{
      await adapter.abandonImportPlan(current.plan_id);
      await refreshActive();setActive(null);
      if(planId===current.plan_id)setPlanId('');
      onDataChanged?.({plan_id:current.plan_id,abandoned:true});
      setLog(previous=>[...previous,`方案 ${current.plan_id} 已放弃，锁已释放`]);
    }catch(reason){setError(reason.message||'放弃失败')}
    finally{setBusy(false)}
  };
  const abandonActive=()=>abandonPlan(active);

  const canNext=useMemo(()=>step===0?confirmed.length>0:true,[step,confirmed.length]);
  const estimateValid=Boolean(estimate&&estimateStamp===stampOf(confirmed));
  const activeKnown=Boolean(activeChecked)&&!activeError;
  const locked=Boolean(active&&step!==3||!activeKnown);
  const shownError=error||activeError||pollError;

  return <article className="import-page">
    <div className="page-head"><div><h1 className="serif">数据导入</h1><p>本机 DM 与 Wind 采集：确认名单、预估工作量、执行可续传任务。普通数据包仍在数据集浏览器。</p></div></div>
    <ActivePlanBanner plan={active} busy={busy} onResume={resumeActive} onView={()=>{if(active){setPlanId(active.plan_id);setStep(3)}}} onAbandon={abandonActive} onAskAbandon={()=>setConfirmAbandon(active)} onDiscard={abandonActive}/>
    {active?.status==='PAUSED_CAPTCHA'&&<div className="status-banner warn" role="alert" data-import-verification>
      <div><strong>需要本人完成 DM 验证</strong><span className="sub"> · 断点已保留。打开验证窗口完成任务后，可在此一键续跑。</span></div>
      <div className="btn-row">
        {!authWindow&&<button type="button" className="btn primary" disabled={busy} onClick={openVerification}>打开 DM 验证窗口</button>}
        {authWindow&&<button type="button" className="btn primary" disabled={busy} onClick={completeVerification}>我已完成验证并续跑</button>}
      </div>
    </div>}
    {confirmAbandon&&<div className="card" role="alertdialog" aria-label="确认放弃方案" data-abandon-confirm>
      <div className="card-head"><div><h2>确认放弃方案？</h2><p className="sub">方案 <code>{confirmAbandon.plan_id}</code> · 已提交 {confirmAbandon.summary?.written_bonds??0} 只，跳过 {confirmAbandon.summary?.skipped_bonds??0} 只，剩余 {Math.max(0,confirmAbandon.total_bonds-confirmAbandon.completed_bonds)} 只未完成。已写入的数据保留，放弃后不可恢复执行。</p></div></div>
      <div className="btn-row"><button type="button" className="btn" disabled={busy} onClick={()=>setConfirmAbandon(null)}>取消</button><button type="button" className="btn danger" disabled={busy} onClick={()=>{const current=confirmAbandon;setConfirmAbandon(null);abandonPlan(current)}}>确认放弃</button></div>
    </div>}
    <StepBar step={step}/>
    {shownError&&<div className="status-banner warn" role="alert"><span>{shownError}</span><button type="button" className="btn small" onClick={()=>setError('')}>知道了</button></div>}
    {step===0&&<>
      {adapter.getLatestImportResult&&<button className="btn small" type="button" disabled={busy} onClick={latest?()=>setLatest(null):showLatest}>{latest?'收起最近结果':'查看最近一次采集结果'}</button>}
      {latest&&<RunStep plan={latest} busy={false} log={[]} polling={false}/>}
      <SearchPanel adapter={adapter} confirmed={confirmed} onConfirm={addMany}/>
      <LocalSelector adapter={adapter} confirmed={confirmed} onAdd={addBond}/>
      <section className="card" aria-label="采集名单"><div className="card-head"><div><h2>采集名单</h2><p className="sub">已确认 {confirmed.length} 只；这里与看板分析篮、工作簿勾选相互独立。</p></div>
        {!!confirmed.length&&<button type="button" className="btn small" onClick={()=>{estimateSeq.current+=1;setConfirmed([]);setInputOutcomes([]);setTokens([]);setEstimate(null);setEstimateStamp('');setBusy(false);setConfirmRun(false)}}>清空名单</button>}</div>
        <SelectionList bonds={confirmed} onRemove={removeBond}/>
        <div className="btn-row"><span className="sub">已选 {confirmed.length} 只</span>
          <button type="button" className="btn primary" disabled={busy||!canNext||locked||!activeKnown} onClick={configureSelection}>下一步：设定周期</button>
          {locked&&<span className="sub">存在未完成方案，需先继续或放弃。</span>}</div>
      </section>
    </>}
    {step===1&&<>
      <ConfigureStep form={form} windAvailable={windAvailable} estimate={estimate} dateError={dateError} onChange={(field,value)=>field==='rangePreset'?applyPreset(value):patchForm(field,value)}/>
      <div className="btn-row">
        <button type="button" className="btn" onClick={()=>setStep(0)}>返回选券</button>
        <button type="button" className="btn primary" disabled={busy||Boolean(dateError)} onClick={runEstimate}>{busy?'计算中…':'计算缺口并预估'}</button>
      </div>
    </>}
    {step===2&&<>
      {!!normalizedOutcomes.length&&<p className="sub">原始输入 {normalizedOutcomes.length} 条 · 进入方案 {confirmed.length} 只 · 排除 {normalizedOutcomes.filter(o=>o.decision==='excluded').length} 条 · 重复 {normalizedOutcomes.filter(o=>o.decision==='duplicate').length} 条</p>}
      <EstimateStep estimate={estimateValid?estimate:null} onRemove={removeBond}/>
      {confirmRun&&<div className="card" role="alertdialog" aria-label="最终确认" data-run-confirm>
        <div className="card-head"><div><h2>确认启动后台采集？</h2><p className="sub">通道 {form.channelMode==='DM_WIND'?'完整模式（DM + Wind）':'极速降级模式（仅 DM）'} · 区间 {form.start} ~ {form.end} · 名单 {confirmed.length} 只 · 风险 {estimate?.risk_level} · 预计 {estimate?.estimated_seconds??'—'} 秒。确认后将创建方案并立即在后台执行，逐券提交。</p></div></div>
        <div className="btn-row"><button type="button" className="btn" disabled={busy} onClick={()=>setConfirmRun(false)}>取消</button><button type="button" className="btn primary" disabled={busy} onClick={()=>{setConfirmRun(false);createPlan()}}>确认并开始</button></div>
      </div>}
      <div className="btn-row">
        <button type="button" className="btn" onClick={()=>setStep(1)}>返回配置</button>
        <button type="button" className="btn primary" disabled={busy||creating||!confirmed.length||!estimateValid||Boolean(active)||!activeKnown||(estimate?.attempted_bonds===0)} onClick={()=>setConfirmRun(true)}>确认执行</button>
        {estimate?.attempted_bonds===0&&<span className="sub">全部为 SKIP，无需执行。</span>}
        {!estimateValid&&<span className="sub">名单或参数已变化，需重新计算预估。</span>}
        {active&&<span className="sub">存在未完成方案，需先继续或放弃。</span>}
      </div>
    </>}
    {step===3&&<>
      <RunStep plan={plan||active} busy={busy} log={log} polling={Boolean((plan||active)&&!isTerminal((plan||active).status))} error={pollError} onPause={pause} onRetry={retry} onRefresh={refresh}/>
      <div className="btn-row"><button type="button" className="btn" disabled={Boolean(active)} onClick={()=>{if(active)return;setStep(0);setEstimate(null);setEstimateStamp('');setPlanId('');setConfirmed([]);setInputOutcomes([]);setTokens([]);setActive(null);refreshActive()}}>开始新方案</button>{active&&<span className="sub">存在未完成方案，需先继续或放弃后才能开始新方案。</span>}</div>
    </>}
  </article>;
}
