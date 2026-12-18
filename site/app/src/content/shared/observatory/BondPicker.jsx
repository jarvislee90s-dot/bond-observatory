import React,{useEffect,useMemo,useRef,useState} from 'react';
import {initialTerm} from './terms.js';
import {parseNames,normalizeName,validFilename,exportNames} from './bondListTransfer.js';

const ROW_HEIGHT=56,VIEW_HEIGHT=400,OVERSCAN=5,PAGE_SIZE=50;
const emptyResult={total:0,page:1,page_size:PAGE_SIZE,items:[]};
const EMPTY_FACETS={markets:[],categories:[],bondTypes:[]};
const EMPTY_FILTERS={market:'',category:'',bond_type:'',issuer:'',coverage_filter:''};

export function virtualWindow(scrollTop,total,rowHeight=ROW_HEIGHT,viewHeight=VIEW_HEIGHT){
  const start=Math.max(0,Math.floor(scrollTop/rowHeight)-OVERSCAN);
  const end=Math.min(total,Math.ceil((scrollTop+viewHeight)/rowHeight)+OVERSCAN);
  return {start,end,offset:start*rowHeight};
}

function FilterBar({search,onSearch,filters,onFilter,facets}){
  return <>
    <div className="bo-controls">
      <label>搜索<input aria-label="搜索债券" type="search" placeholder="代码 / 简称 / 发行人" value={search} onChange={event=>onSearch(event.target.value)}/></label>
      {[['market','市场',facets.markets],['category','类别',facets.categories],['bond_type','品种',facets.bondTypes]].map(([key,label,values])=><label key={key}>{label}
        <select value={filters[key]} onChange={event=>onFilter(key,event.target.value)}><option value="">全部</option>{(values||[]).map(value=><option key={value}>{value}</option>)}</select>
      </label>)}
      <label>数据口径<select value={filters.coverage_filter} onChange={event=>onFilter('coverage_filter',event.target.value)}><option value="">全部</option><option value="approx">DM 近似存量</option><option value="missing_wind">缺 Wind 银行间</option></select></label>
    </div>
    <div className="bo-controls">
      <label>发行人联想
        <input list="issuer-suggestions" value={filters.issuer} onChange={event=>onFilter('issuer',event.target.value)} placeholder="输入发行人以检索"/>
        <datalist id="issuer-suggestions">{facets.issuers.map(item=><option key={item.issuer} value={item.issuer}>{item.bondCount} 只</option>)}</datalist>
      </label>
    </div>
  </>;
}

function SortBar({sort,setSort}){
  return <div className="bo-controls">
    <label>排序开始<input type="date" value={sort.start} onChange={event=>setSort(previous=>({...previous,start:event.target.value}))}/></label>
    <label>结束<input type="date" value={sort.end} onChange={event=>setSort(previous=>({...previous,end:event.target.value}))}/></label>
    <label>排序<select value={sort.metric} onChange={event=>setSort(previous=>({...previous,metric:event.target.value}))}><option value="face">成交面额</option><option value="days">成交天数</option><option value="turnover">换手率</option><option value="maturity">到期日</option><option value="code">代码</option></select></label>
  </div>;
}

function TenorBar({tenor,setTenor,appliedTenor,onApply,onClear}){
  return <div className="bo-controls">
    <label>期限观察日<input type="date" value={tenor.date} onChange={event=>setTenor(previous=>({...previous,date:event.target.value}))}/></label>
    {['min','max'].map(key=><label key={key}>{key==='min'?'最短年限':'最长年限'}<input type="number" min="0" step=".25" value={tenor[key]} onChange={event=>setTenor(previous=>({...previous,[key]:event.target.value}))}/></label>)}
    <button className="btn" onClick={onApply}>应用期限</button>
    <button className="btn" disabled={!appliedTenor} onClick={onClear}>清除期限</button>
  </div>;
}

function CandidateRow({item,checked,onToggle,disabled=false}){
  return <label className="bo-virtual-row" style={{height:ROW_HEIGHT}} data-picker-id={item.id}>
    <input type="checkbox" checked={checked} disabled={disabled} onChange={event=>onToggle(item.id,event.target.checked)}/>
    <span title={`${item.issuer} · ${item.category||''}`}>
      <b>{item.name}</b> <small className="mono">{item.code}</small>
      <small className="sub"> · {item.issuer} · {initialTerm(item)} · {item.coverageLabel}{item.windCoverageLabel ? ` · ${item.windCoverageLabel}` : ''}</small>
    </span>
  </label>;
}

function SelectedRow({item,checked,onToggle}){
  return <label className="bo-virtual-row" data-picker-id={item.id}>
    <input type="checkbox" checked={checked} onChange={event=>onToggle(item.id,event.target.checked)}/>
    <span>{item.name}<small className="mono"> {item.code||item.id}</small></span>
  </label>;
}

function CandidatePool({result,visible,windowOffset,loading,page,onScroll,checkedSet,onToggle,onSelectPage,onClearChecked,onPage,actionsEnabled=true}){
  const pages=Math.max(1,Math.ceil(result.total/PAGE_SIZE));
  const pageChecked=result.items.filter(item=>checkedSet.has(item.id)).length;
  return <section data-picker-side="left">
    <h3 data-left-total={result.total}>候选池 · {result.total.toLocaleString()} 只 <span className="sub" data-left-checked>本页已勾选 {pageChecked}</span> · 本页 {result.items.length} 只</h3>
    <div className="bo-controls">
      <button className="btn" disabled={!actionsEnabled||!result.items.length} onClick={onSelectPage}>全选本页</button>
      <button className="btn" disabled={!actionsEnabled||!pageChecked} onClick={onClearChecked}>清空勾选</button>
      <span className="sub">每页 {PAGE_SIZE} 条 · 固定行高虚拟窗口</span>
    </div>
    <div className="bo-virtual-viewport" data-picker-viewport onScroll={event=>onScroll(event.currentTarget.scrollTop)}>
      <div style={{height:result.items.length*ROW_HEIGHT,position:'relative'}}>
        <div style={{transform:`translateY(${windowOffset}px)`}}>
          {visible.map(item=><CandidateRow key={item.id} item={item} checked={checkedSet.has(item.id)} disabled={!actionsEnabled} onToggle={onToggle}/>)}
        </div>
      </div>
      {(loading||!actionsEnabled)&&<div className="loading" role="status">{loading?'加载中…':'正在核对当前查询…'}</div>}
    </div>
    <div className="bo-controls">
      <button className="btn" disabled={page<=1} onClick={()=>onPage(page-1)}>上一页</button>
      <span className="mono">第 {page} / {pages} 页</span>
      <button className="btn" disabled={page>=pages} onClick={()=>onPage(page+1)}>下一页</button>
    </div>
  </section>;
}

function SelectedPool({right,checkedSet,onToggle,onSelectAll,onClearChecked,onExport,onPickFile,onPaste,fileRef,onFile}){
  const allChecked=right.length>0&&right.every(item=>checkedSet.has(item.id));
  const someChecked=right.some(item=>checkedSet.has(item.id))&&!allChecked;
  return <section data-picker-side="right">
    <h3>已加入 · {right.length} <span className="sub" data-right-checked>已勾选 {right.filter(item=>checkedSet.has(item.id)).length}</span></h3>
    <div className="bo-controls">
      <button className="btn" onClick={onSelectAll}>全选本栏</button>
      <button className="btn" onClick={onClearChecked}>清空勾选</button>
      <button className="btn" disabled={!right.some(item=>item.kind!=='curve')} onClick={onExport}>导出已选</button>
      <button className="btn" onClick={onPickFile}>文件导入</button>
      <button className="btn" onClick={onPaste}>粘贴导入</button>
      <input ref={fileRef} type="file" accept=".txt" hidden onChange={onFile}/>
    </div>
    <span className="sub" data-right-hint>清空勾选保留成员；勾选后点「← 移出」才更新分析篮。</span>
    <div className="bo-picker-list" data-picker-list="right">
      <label className="bo-virtual-row bo-virtual-row-head">
        <input aria-label="全选本栏" type="checkbox" checked={allChecked} ref={node=>{if(node)node.indeterminate=someChecked}} disabled={!right.length} onChange={event=>event.target.checked?onSelectAll():onClearChecked()}/>
        <span>全选已加入成员</span>
      </label>
      {right.map(item=><SelectedRow key={item.id} item={item} checked={checkedSet.has(item.id)} onToggle={onToggle}/>)}
      {!right.length&&<p className="bo-empty">比较篮为空。请从左侧候选池勾选并「移入 →」。</p>}
    </div>
  </section>;
}

function PastePanel({paste,onChange,onConfirm,onCancel}){
  return <div className="card">
    <label>每行一个简称或代码<textarea rows="5" value={paste} onChange={event=>onChange(event.target.value)}/></label>
    <button className="btn" onClick={onConfirm}>确认导入</button>
    <button className="btn" onClick={onCancel}>取消</button>
  </div>;
}

function DuplicatePanel({unmatched,duplicates,chosen,onChoose,onFinish}){
  return <div className="card">
    <p>未匹配：{unmatched.join('、')||'无'}</p>
    {duplicates.map(group=><fieldset key={group.name}>
      <legend>{group.name}：请选择代码</legend>
      {group.items.map(item=><label key={item.id}><input type="checkbox" checked={chosen.includes(item.id)} onChange={event=>onChoose(item.id,event.target.checked)}/>{item.name} · {item.code} · {item.issuer}</label>)}
    </fieldset>)}
    <button className="btn" onClick={onFinish}>完成</button>
  </div>;
}

export default function BondPicker({members,selectedMap,onItems,onChange,onClose,embedded=false,adapter,range,bounds,meta,active=true,dataRevision=0}){
  const [search,setSearch]=useState('');
  const [debounced,setDebounced]=useState('');
  const [filters,setFilters]=useState(EMPTY_FILTERS);
  const [sort,setSort]=useState({start:range?.start||bounds?.first||'',end:range?.end||bounds?.last||'',metric:'face',dir:'desc'});
  const [tenor,setTenor]=useState({date:'2026-12-06',min:'0',max:'5'});
  const [appliedTenor,setAppliedTenor]=useState(null);
  const [page,setPage]=useState(1);
  // The result carries the query it belongs to: a page/filter switch must not leave the
  // previous page's rows actionable while the new page is still loading.
  const [result,setResult]=useState({...emptyResult,key:''});
  const [loading,setLoading]=useState(false);
  const [error,setError]=useState('');
  const [scrollTop,setScrollTop]=useState(0);
  // Left and right columns keep independent check lists: clearing the candidate pool must
  // never silently clear the already-added column (spec §3.2).
  const [checked,setChecked]=useState([]);
  const [rightChecked,setRightChecked]=useState([]);
  const [issuerQuery,setIssuerQuery]=useState('');
  const [issuerOptions,setIssuerOptions]=useState([]);
  const [paste,setPaste]=useState(null);
  const [transferError,setTransferError]=useState('');
  const [unmatched,setUnmatched]=useState([]);
  const [duplicates,setDuplicates]=useState([]);
  const [chosen,setChosen]=useState([]);
  // Both the basket query and the issuer suggestions are sequence-guarded: rapid filter or
  // issuer typing can never let an older response overwrite the newer one.
  const request=useRef(0),issuerRequest=useRef(0),fileRef=useRef(null);

  // The typed text and the applied query diverge during the 250 ms debounce. Rows on screen
  // then no longer correspond to what the user is asking for, so page actions stay disabled
  // until the debounced value catches up.
  const [pendingSearch,setPendingSearch]=useState(false);
  useEffect(()=>{
    if(search.trim()===debounced){setPendingSearch(false);return undefined}
    setPendingSearch(true);
    const timer=setTimeout(()=>{setDebounced(search);setPage(1);setPendingSearch(false)},250);
    return()=>clearTimeout(timer);
  },[search,debounced]);

  useEffect(()=>{
    const serial=++issuerRequest.current;
    if(!issuerQuery){setIssuerOptions([]);return undefined;}
    const timer=setTimeout(()=>adapter.listIssuers(issuerQuery,30)
      .then(value=>{if(serial===issuerRequest.current)setIssuerOptions(value||[])})
      .catch(()=>{}),250);
    return()=>{clearTimeout(timer);if(serial===issuerRequest.current)issuerRequest.current+=1};
  },[issuerQuery,adapter]);

  const params=useMemo(()=>({
    search:debounced,...filters,data_revision:dataRevision,
    issuer:filters.issuer||undefined,
    coverage_filter:filters.coverage_filter||undefined,
    tenor_date:appliedTenor?.date,tenor_min:appliedTenor?.min,tenor_max:appliedTenor?.max,
    exclude_ids:members,sort_metric:sort.metric,sort_dir:sort.dir,sort_start:sort.start,sort_end:sort.end,
    page,page_size:PAGE_SIZE,
  }),[debounced,filters,appliedTenor,members,sort,page,dataRevision]);

  const resultKey=useMemo(()=>JSON.stringify(params),[params]);
  useEffect(()=>{
    if(!active)return undefined;
    const serial=++request.current,controller=new AbortController();
    setLoading(true);setError('');
    adapter.queryBasket({...params,signal:controller.signal})
      .then(value=>{
        if(serial!==request.current)return;
        setResult({...value,key:resultKey});onItems(value.items);
      })
      .catch(reason=>{if(serial===request.current&&!controller.signal.aborted)setError(reason.message||'债券目录读取失败')})
      .finally(()=>{if(serial===request.current)setLoading(false)});
    return()=>controller.abort();
  },[adapter,active,params,onItems,resultKey]);

  // Leaving the page invalidates any in-flight basket request so it cannot land later.
  useEffect(()=>{if(!active)request.current+=1},[active]);

  // Actions on stale rows are blocked: the rows on screen must belong to the query whose
  // filters and page are currently displayed.
  const resultFresh=!loading&&!error&&!pendingSearch&&result.key===resultKey;
  const right=members.map(id=>selectedMap.get(id)).filter(Boolean);
  const window=virtualWindow(scrollTop,result.items.length);
  const visible=result.items.slice(window.start,window.end);
  const checkedSet=new Set(checked);
  const rightCheckedSet=new Set(rightChecked);
  const facets={...EMPTY_FACETS,...(meta.facets||{}),issuers:issuerOptions};

  const setFilter=(key,value)=>{
    setFilters(previous=>({...previous,[key]:value}));
    if(key==='issuer')setIssuerQuery(value);
    setPage(1);
  };
  // Each column has its own toggle: a check in one column must not look checked in the other.
  const toggleChecked=(id,on)=>setChecked(previous=>on?[...new Set([...previous,id])]:previous.filter(value=>value!==id));
  const toggleRightChecked=(id,on)=>setRightChecked(previous=>on?[...new Set([...previous,id])]:previous.filter(value=>value!==id));
  const changePage=next=>{setPage(next);setScrollTop(0)};
  function move(items,add){
    const set=add?checkedSet:rightCheckedSet;
    const ids=items.filter(item=>set.has(item.id)).map(item=>item.id);
    onChange(add?[...new Set([...members,...ids])]:members.filter(id=>!ids.includes(id)));
    if(add)setChecked(previous=>previous.filter(id=>!ids.includes(id)));
    else setRightChecked(previous=>previous.filter(id=>!ids.includes(id)));
  }

  async function importText(text,source=''){
    try{
      const names=parseNames(text),unique=[],duplicate=[],missing=[],all=[];
      for(let offset=0;offset<names.length;offset+=4){
        const groups=await Promise.all(names.slice(offset,offset+4).map(async name=>{
          const response=await adapter.queryBasket({search:name,page:1,page_size:PAGE_SIZE});
          const items=response.items.filter(item=>normalizeName(item.name||'')===name||item.code===name||item.id===name);
          return {name,items};
        }));
        for(const group of groups){
          all.push(...group.items);
          if(group.items.length===1)unique.push(group.items[0].id);
          else if(group.items.length)duplicate.push(group);
          else missing.push(group.name);
        }
      }
      onItems(all);onChange([...new Set([...members,...unique])]);
      setDuplicates(duplicate);setUnmatched(missing);setChosen([]);setTransferError('');setPaste(null);
    }catch(reason){setTransferError((source?source+'：':'')+reason.message)}
  }

  async function importFile(event){
    const file=event.target.files?.[0];event.target.value='';
    if(!file)return;
    try{
      if(!validFilename(file.name))throw new Error('文件名必须为有效日期的 简称清单-YYMMDD.txt');
      const text=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());
      await importText(text,file.name);
    }catch(reason){setTransferError(`${file.name}：${reason.message}`)}
  }

  const body=<>
    {!embedded&&<header><h2>选券中心</h2><button className="btn" onClick={onClose}>关闭</button></header>}
    <FilterBar search={search} onSearch={setSearch} filters={filters} onFilter={setFilter} facets={facets}/>
    <SortBar sort={sort} setSort={setSort}/>
    <TenorBar tenor={tenor} setTenor={setTenor} appliedTenor={appliedTenor}
      onApply={()=>{setAppliedTenor({...tenor,min:+tenor.min,max:+tenor.max});setPage(1)}}
      onClear={()=>setAppliedTenor(null)}/>
    {error&&<p role="alert" className="error">{error}</p>}
    {transferError&&<p role="alert" className="error">{transferError}</p>}
    {paste!==null&&<PastePanel paste={paste} onChange={setPaste} onConfirm={()=>importText(paste)} onCancel={()=>setPaste(null)}/>}
    {(unmatched.length||duplicates.length)>0&&<DuplicatePanel unmatched={unmatched} duplicates={duplicates} chosen={chosen}
      onChoose={(id,on)=>setChosen(previous=>on?[...previous,id]:previous.filter(value=>value!==id))}
      onFinish={()=>{onChange([...new Set([...members,...chosen])]);setDuplicates([]);setUnmatched([])}}/>}
    <div className="bo-transfer">
      <CandidatePool result={result} visible={visible} windowOffset={window.offset} loading={loading} actionsEnabled={resultFresh}
        page={page} onScroll={setScrollTop} checkedSet={checkedSet}
        onToggle={toggleChecked} onSelectPage={()=>setChecked(previous=>[...new Set([...previous,...result.items.map(item=>item.id)])])}
        onClearChecked={()=>setChecked(previous=>previous.filter(id=>!result.items.some(item=>item.id===id)))} onPage={changePage}/>
      <div className="bo-transfer-actions">
        <button className="btn" disabled={!resultFresh||!result.items.some(item=>checkedSet.has(item.id))} onClick={()=>move(result.items,true)}>移入 →</button>
        <button className="btn" disabled={!right.some(item=>rightCheckedSet.has(item.id))} onClick={()=>move(right,false)}>← 移出</button>
      </div>
      <SelectedPool right={right} checkedSet={rightCheckedSet} onToggle={toggleRightChecked}
        onSelectAll={()=>setRightChecked(previous=>[...new Set([...previous,...right.map(item=>item.id)])])}
        onClearChecked={()=>setRightChecked(previous=>previous.filter(id=>!right.some(item=>item.id===id)))}
        onExport={()=>exportNames(right)} onPickFile={()=>fileRef.current?.click()}
        onPaste={()=>setPaste('')} fileRef={fileRef} onFile={importFile}/>
    </div>
  </>;
  if(embedded)return <section className="bo-picker-embedded" data-picker-embedded aria-label="选券中心">{body}</section>;
  return <div className="modal-backdrop"><section className="modal" role="dialog" aria-label="选券中心">{body}</section></div>;
}
