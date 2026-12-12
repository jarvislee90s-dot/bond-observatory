import React,{useEffect,useMemo,useRef,useState} from 'react';
import {initialTerm} from './terms.js';
import {parseNames,normalizeName,validFilename,exportNames} from './bondListTransfer.js';

const ROW_HEIGHT=56,VIEW_HEIGHT=400,OVERSCAN=5;
const emptyResult={total:0,page:1,page_size:50,items:[]};

export function virtualWindow(scrollTop,total,rowHeight=ROW_HEIGHT,viewHeight=VIEW_HEIGHT){
  const start=Math.max(0,Math.floor(scrollTop/rowHeight)-OVERSCAN);
  const end=Math.min(total,Math.ceil((scrollTop+viewHeight)/rowHeight)+OVERSCAN);
  return {start,end,offset:start*rowHeight};
}

export default function BondPicker({members,selectedMap,onItems,onChange,onClose,embedded=false,adapter,range,bounds,meta,active=true}){
  const [search,setSearch]=useState(''),[debounced,setDebounced]=useState('');
  const [filters,setFilters]=useState({market:'',category:'',bond_type:'',issuer:'',coverage_filter:''});
  const [sort,setSort]=useState({start:range?.start||bounds?.first||'',end:range?.end||bounds?.last||'',metric:'face',dir:'desc'});
  const [tenor,setTenor]=useState({date:'2026-12-06',min:'0',max:'5'}),[appliedTenor,setAppliedTenor]=useState(null);
  const [page,setPage]=useState(1),[result,setResult]=useState(emptyResult),[loading,setLoading]=useState(false),[error,setError]=useState('');
  const [scrollTop,setScrollTop]=useState(0),[checked,setChecked]=useState([]);
  const [issuerQuery,setIssuerQuery]=useState(''),[issuerOptions,setIssuerOptions]=useState([]);
  const [paste,setPaste]=useState(null),[transferError,setTransferError]=useState(''),[unmatched,setUnmatched]=useState([]),[duplicates,setDuplicates]=useState([]),[chosen,setChosen]=useState([]);
  const request=useRef(0),fileRef=useRef(null);
  useEffect(()=>{const timer=setTimeout(()=>{setDebounced(search);setPage(1)},250);return()=>clearTimeout(timer)},[search]);
  useEffect(()=>{if(!issuerQuery){setIssuerOptions([]);return}const timer=setTimeout(()=>adapter.listIssuers(issuerQuery,30).then(setIssuerOptions).catch(()=>{}),250);return()=>clearTimeout(timer)},[issuerQuery,adapter]);
  const params=useMemo(()=>({search:debounced,...filters,issuer:filters.issuer||undefined,coverage_filter:filters.coverage_filter||undefined,tenor_date:appliedTenor?.date,tenor_min:appliedTenor?.min,tenor_max:appliedTenor?.max,exclude_ids:members,sort_metric:sort.metric,sort_dir:sort.dir,sort_start:sort.start,sort_end:sort.end,page,page_size:50}),[debounced,filters,appliedTenor,members,sort,page]);
  useEffect(()=>{
    if(!active)return;const serial=++request.current;const controller=new AbortController();setLoading(true);setError('');
    adapter.queryBasket({...params,signal:controller.signal}).then(value=>{if(serial!==request.current)return;setResult(value);onItems(value.items)}).catch(reason=>{if(serial===request.current&&!controller.signal.aborted)setError(reason.message||'债券目录读取失败')}).finally(()=>{if(serial===request.current)setLoading(false)});
    return()=>controller.abort();
  },[adapter,active,params,onItems]);
  useEffect(()=>{if(!active)request.current++},[active]);
  const right=members.map(id=>selectedMap.get(id)).filter(Boolean);
  const window=virtualWindow(scrollTop,result.items.length);
  const visible=result.items.slice(window.start,window.end);
  const pages=Math.max(1,Math.ceil(result.total/50));
  const checkedSet=new Set(checked);
  const setFilter=(key,value)=>{setFilters(previous=>({...previous,[key]:value}));setPage(1)};
  function move(items,add){const ids=items.filter(item=>checkedSet.has(item.id)).map(item=>item.id);onChange(add?[...new Set([...members,...ids])]:members.filter(id=>!ids.includes(id)));setChecked(previous=>previous.filter(id=>!ids.includes(id)))}
  async function importText(text,source=''){
    try{
      const names=parseNames(text),unique=[],duplicate=[],missing=[],all=[];
      for(let offset=0;offset<names.length;offset+=4){
        const groups=await Promise.all(names.slice(offset,offset+4).map(async name=>{
          const response=await adapter.queryBasket({search:name,page:1,page_size:50});
          const items=response.items.filter(item=>normalizeName(item.name||'')===name||item.code===name||item.id===name);return {name,items};
        }));
        for(const group of groups){all.push(...group.items);if(group.items.length===1)unique.push(group.items[0].id);else if(group.items.length)duplicate.push(group);else missing.push(group.name)}
      }
      onItems(all);onChange([...new Set([...members,...unique])]);setDuplicates(duplicate);setUnmatched(missing);setChosen([]);setTransferError('');setPaste(null);
    }catch(reason){setTransferError((source?source+'：':'')+reason.message)}
  }
  async function importFile(event){const file=event.target.files?.[0];event.target.value='';if(!file)return;try{if(!validFilename(file.name))throw new Error('文件名必须为有效日期的 简称清单-YYMMDD.txt');const text=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());await importText(text,file.name)}catch(reason){setTransferError(`${file.name}：${reason.message}`)}}
  const facets=meta.facets||{markets:[],categories:[],bondTypes:[]};
  const body=<>
    {!embedded&&<header><h2>选券中心</h2><button className="btn" onClick={onClose}>关闭</button></header>}
    <div className="bo-controls"><label>搜索<input aria-label="搜索债券" type="search" placeholder="代码 / 简称 / 发行人" value={search} onChange={event=>setSearch(event.target.value)}/></label>{[['market','市场',facets.markets],['category','类别',facets.categories],['bond_type','品种',facets.bondTypes]].map(([key,label,values])=><label key={key}>{label}<select value={filters[key]} onChange={event=>setFilter(key,event.target.value)}><option value="">全部</option>{(values||[]).map(value=><option key={value}>{value}</option>)}</select></label>)}<label>数据口径<select value={filters.coverage_filter} onChange={event=>setFilter('coverage_filter',event.target.value)}><option value="">全部</option><option value="approx">DM 近似存量</option><option value="missing_wind">缺 Wind 银行间</option></select></label></div>
    <div className="bo-controls"><label>发行人联想<input list="issuer-suggestions" value={filters.issuer} onChange={event=>{setFilter('issuer',event.target.value);setIssuerQuery(event.target.value)}} placeholder="输入发行人以检索"/><datalist id="issuer-suggestions">{issuerOptions.map(item=><option key={item.issuer} value={item.issuer}>{item.bondCount} 只</option>)}</datalist></label><label>排序开始<input type="date" value={sort.start} onChange={event=>setSort(previous=>({...previous,start:event.target.value}))}/></label><label>结束<input type="date" value={sort.end} onChange={event=>setSort(previous=>({...previous,end:event.target.value}))}/></label><label>排序<select value={sort.metric} onChange={event=>setSort(previous=>({...previous,metric:event.target.value}))}><option value="face">成交面额</option><option value="days">成交天数</option><option value="turnover">换手率</option><option value="maturity">到期日</option><option value="code">代码</option></select></label></div>
    <div className="bo-controls"><label>期限观察日<input type="date" value={tenor.date} onChange={event=>setTenor(previous=>({...previous,date:event.target.value}))}/></label>{['min','max'].map(key=><label key={key}>{key==='min'?'最短年限':'最长年限'}<input type="number" min="0" step=".25" value={tenor[key]} onChange={event=>setTenor(previous=>({...previous,[key]:event.target.value}))}/></label>)}<button className="btn" onClick={()=>{setAppliedTenor({...tenor,min:+tenor.min,max:+tenor.max});setPage(1)}}>应用期限</button><button className="btn" disabled={!appliedTenor} onClick={()=>setAppliedTenor(null)}>清除期限</button></div>
    {error&&<p role="alert" className="error">{error}</p>}{transferError&&<p role="alert" className="error">{transferError}</p>}
    {paste!==null&&<div className="card"><label>每行一个简称或代码<textarea rows="5" value={paste} onChange={event=>setPaste(event.target.value)}/></label><button className="btn" onClick={()=>importText(paste)}>确认导入</button><button className="btn" onClick={()=>setPaste(null)}>取消</button></div>}
    {(unmatched.length||duplicates.length)>0&&<div className="card"><p>未匹配：{unmatched.join('、')||'无'}</p>{duplicates.map(group=><fieldset key={group.name}><legend>{group.name}：请选择代码</legend>{group.items.map(item=><label key={item.id}><input type="checkbox" checked={chosen.includes(item.id)} onChange={event=>setChosen(previous=>event.target.checked?[...previous,item.id]:previous.filter(id=>id!==item.id))}/>{item.name} · {item.code} · {item.issuer}</label>)}</fieldset>)}<button className="btn" onClick={()=>{onChange([...new Set([...members,...chosen])]);setDuplicates([]);setUnmatched([])}}>完成</button></div>}
    <div className="bo-transfer"><section><h3>候选池 · {result.total.toLocaleString()} 只</h3><div className="bo-controls"><button className="btn" onClick={()=>setChecked(previous=>[...new Set([...previous,...result.items.map(item=>item.id)])])}>全选本页</button><button className="btn" onClick={()=>setChecked([])}>清除勾选</button><span className="sub">每页 50 条 · 固定行高虚拟窗口</span></div><div className="bo-virtual-viewport" data-picker-viewport onScroll={event=>setScrollTop(event.currentTarget.scrollTop)}><div style={{height:result.items.length*ROW_HEIGHT,position:'relative'}}><div style={{transform:`translateY(${window.offset}px)`}}>{visible.map(item=><label className="bo-virtual-row" style={{height:ROW_HEIGHT}} key={item.id} data-picker-id={item.id}><input type="checkbox" checked={checkedSet.has(item.id)} onChange={event=>setChecked(previous=>event.target.checked?[...previous,item.id]:previous.filter(id=>id!==item.id))}/><span title={`${item.issuer} · ${item.category||''}`}><b>{item.name}</b> <small className="mono">{item.code}</small><small className="sub"> · {item.issuer} · {initialTerm(item)} · {item.coverageLabel}</small></span></label>)}</div></div>{loading&&<div className="loading">加载中…</div>}</div><div className="bo-controls"><button className="btn" disabled={page<=1} onClick={()=>{setPage(value=>value-1);setScrollTop(0)}}>上一页</button><span className="mono">第 {page} / {pages} 页</span><button className="btn" disabled={page>=pages} onClick={()=>{setPage(value=>value+1);setScrollTop(0)}}>下一页</button></div></section>
      <div className="bo-transfer-actions"><button className="btn" disabled={!result.items.some(item=>checkedSet.has(item.id))} onClick={()=>move(result.items,true)}>移入 →</button><button className="btn" disabled={!right.some(item=>checkedSet.has(item.id))} onClick={()=>move(right,false)}>← 移出</button></div>
      <section><h3>已加入 · {right.length}</h3><div className="bo-controls"><button className="btn" disabled={!right.some(item=>item.kind!=='curve')} onClick={()=>exportNames(right)}>导出已选</button><button className="btn" onClick={()=>fileRef.current?.click()}>文件导入</button><button className="btn" onClick={()=>setPaste('')}>粘贴导入</button><input ref={fileRef} type="file" accept=".txt" hidden onChange={importFile}/></div><div className="bo-picker-list">{right.map(item=><label className="bo-virtual-row" key={item.id} data-picker-id={item.id}><input type="checkbox" checked={checkedSet.has(item.id)} onChange={event=>setChecked(previous=>event.target.checked?[...previous,item.id]:previous.filter(id=>id!==item.id))}/><span>{item.name}<small className="mono"> {item.code||item.id}</small></span></label>)}</div></section></div>
  </>;
  if(embedded)return <section className="bo-picker-embedded" data-picker-embedded aria-label="选券中心">{body}</section>;
  return <div className="modal-backdrop"><section className="modal" role="dialog" aria-label="选券中心">{body}</section></div>;
}
