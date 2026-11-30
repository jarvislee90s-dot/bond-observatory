import React,{useEffect,useId,useRef,useState} from 'react';
import {initialTerm} from './terms.js';
import {matches} from './selection.js';
import {sortPickerItems,compareChinese} from './pickerSort.js';
import {collectionWindow} from './collectionWindow.js';
import {liquidityMetrics,sortLiquidity} from './pickerLiquidity.js';
import {parseNames,matchNames,validFilename,exportNames} from './bondListTransfer.js';
const fields=[['issuer','主体'],['category','类别'],['wave','轮次'],['role','观察组'],['type','品种'],['issueYear','发行年'],['coverage','覆盖']];
const labels=item=>[item.issuer,item.category,item.waves?.join(' / '),item.role,item.type,item.issueYear,item.coverage].filter(Boolean).join(' · ');
export default function BondPicker({catalog,members,onChange,onClose,embedded=false,adapter,range,bounds,active=true}) {
  const ref=useRef(null), tooltipId=useId();
  const loadedRef=useRef({markets:new Set(),data:{liquidity:[],calendar:{},closedCalendar:{}}});
  const [filters,setFilters]=useState({});
  const [sortInput,setSortInput]=useState({start:range?.start||'',end:range?.end||'',metric:'face'});
  const [sortResult,setSortResult]=useState(null),[sortError,setSortError]=useState(''),[loading,setLoading]=useState(false);
  const requestRef=useRef(null),serial=useRef(0),fileRef=useRef(null);
  const [paste,setPaste]=useState(null),[transferError,setTransferError]=useState(''),[unmatched,setUnmatched]=useState([]),[duplicates,setDuplicates]=useState([]),[chosen,setChosen]=useState([]);
  useEffect(()=>()=>requestRef.current?.abort(),[]);
  useEffect(()=>{if(!active){serial.current++;requestRef.current?.abort();setLoading(false)}},[active]);
  async function loadMarkets(config, markets, replace=false) {
    requestRef.current?.abort();
    const id=++serial.current, controller=new AbortController();
    requestRef.current=controller;
    setLoading(true);setSortError('');
    try {
      if(!adapter?.loadLiquidity) throw new Error('当前快照不支持量能索引');
      const previous=replace?{markets:new Set(),data:{liquidity:[],calendar:{},closedCalendar:{}}}:loadedRef.current;
      const missing=markets.filter(market=>!previous.markets.has(market));
      const incoming=missing.length?await adapter.loadLiquidity({...config,markets:missing,signal:controller.signal}):{liquidity:[],calendar:{},closedCalendar:{}};
      if(id!==serial.current||controller.signal.aborted) return;
      const data={liquidity:[...previous.data.liquidity,...incoming.liquidity],calendar:{...previous.data.calendar,...incoming.calendar},closedCalendar:{...previous.data.closedCalendar,...incoming.closedCalendar}};
      loadedRef.current={markets:new Set([...previous.markets,...missing]),data};
      setSortResult({...config,metrics:liquidityMetrics(catalog,data,config.start,config.end,config.metric)});
    } catch(e) {
      if(id===serial.current&&!controller.signal.aborted)setSortError('量能索引加载失败，可重试：'+e.message);
    } finally {if(id===serial.current)setLoading(false)}
  }
  function applySort() {
    const {start,end,metric}=sortInput;
    requestRef.current?.abort();serial.current++;setLoading(false);
    if(!start||!end||start>end||start<(bounds?.first||'')||end>(bounds?.last||'9999')) {setSortError('日期无效或超出发布范围');return}
    loadMarkets({start,end,metric},visibleMarkets,true);
  }
  function clearSort(){serial.current++;requestRef.current?.abort();setLoading(false);setSortError('');setSortResult(null);loadedRef.current={markets:new Set(),data:{liquidity:[],calendar:{},closedCalendar:{}}}}
  function importText(text,source='') {try {const matches=matchNames(parseNames(text),catalog), unique=matches.filter(x=>x.items.length===1).map(x=>x.items[0].id);onChange([...new Set([...members,...unique])]);setUnmatched(matches.filter(x=>!x.items.length).map(x=>x.name));setDuplicates(matches.filter(x=>x.items.length>1));setChosen([]);setTransferError('');setPaste(null)}catch(e){setTransferError((source?source+'：':'')+e.message)}}
  async function importFile(e){const file=e.target.files?.[0];e.target.value='';if(!file)return;try {if(!validFilename(file.name))throw new Error('文件名必须为有效日期的 简称清单-YYMMDD.txt');const text=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());importText(text,file.name)}catch(err){setTransferError(`${file.name}：${err.message}`)}}
  const [tenor,setTenor]=useState({date:'2025-12-31',min:'0',max:'5'});
  const [checked,setChecked]=useState([]);
  useEffect(()=>{if(!embedded)ref.current?.showModal()},[embedded]);
  const pool=new Set(members);
  const original=sortPickerItems(catalog.filter(item=>!pool.has(item.id)&&matches(item,filters)));
  const visibleMarkets=[...new Set(original.filter(item=>item.kind!=='curve').map(item=>item.id.split('.').at(-1)))].sort();
  const marketKey=visibleMarkets.join(',');
  useEffect(()=>{
    if(active&&!loading&&!sortError&&sortResult&&visibleMarkets.some(market=>!loadedRef.current.markets.has(market)))
      loadMarkets({start:sortResult.start,end:sortResult.end,metric:sortResult.metric},visibleMarkets);
  },[marketKey,sortResult,active,loading,sortError]);
  const left=sortResult?sortLiquidity(original,sortResult.metrics):original;
  const right=members.map(id=>catalog.find(item=>item.id===id)).filter(Boolean);
  const set=(key,value)=>setFilters(prev=>({...prev,[key]:value}));
  const checkedIds=new Set(checked);
  function move(items,add) {
    const ids=items.filter(item=>checkedIds.has(item.id)).map(item=>item.id);
    onChange(add?[...new Set([...members,...ids])]:members.filter(id=>!ids.includes(id)));
    setChecked(prev=>prev.filter(id=>!ids.includes(id)));
  }
  function side(items,title,key) {
    return <section data-picker-side={key}><h3>{title} · {items.length}</h3>
      <div className="bo-picker-toolbar"><button type="button" disabled={!items.length} onClick={()=>setChecked(prev=>[...new Set([...prev,...items.map(x=>x.id)])])}>全选本栏</button>
      <button type="button" disabled={!items.some(x=>checkedIds.has(x.id))} onClick={()=>{const ids=new Set(items.map(x=>x.id));setChecked(prev=>prev.filter(id=>!ids.has(id)))}}>取消全选</button>
      {key==='left'&&adapter&&<div className="bo-picker-sort"><label>起始日<input type="date" value={sortInput.start} onChange={e=>setSortInput({...sortInput,start:e.target.value})}/></label><label>结束日<input type="date" value={sortInput.end} onChange={e=>setSortInput({...sortInput,end:e.target.value})}/></label><label>排序指标<select value={sortInput.metric} onChange={e=>setSortInput({...sortInput,metric:e.target.value})}><option value="face">累计成交面额</option><option value="days">成交天数</option><option value="turnover">累计换手率</option></select></label><button type="button" onClick={applySort}>应用排序</button><button type="button" onClick={clearSort}>清除排序</button>{loading&&<small>加载中…</small>}{sortError&&<small role="alert">{sortError}</small>}{sortResult&&<small>已应用 {sortResult.start} 至 {sortResult.end}</small>}</div>}
      </div>{key==='right'&&<div className="bo-picker-io"><button type="button" disabled={!right.some(x=>x.kind!=='curve')} onClick={()=>exportNames(right)}>导出已选</button><span className="bo-picker-tooltip"><button type="button" aria-describedby={tooltipId+'-file'} onClick={()=>fileRef.current?.click()}>文件导入</button><span role="tooltip" id={tooltipId+'-file'}>支持 简称清单-YYMMDD.txt，UTF-8 文本，每行一个债券简称；可带行首行尾空格，兼容全角和半角括号</span></span><input ref={fileRef} type="file" accept=".txt" hidden onChange={importFile}/><span className="bo-picker-tooltip"><button type="button" aria-describedby={tooltipId+'-paste'} onClick={()=>setPaste('')}>粘贴导入</button><span role="tooltip" id={tooltipId+'-paste'}>每行粘贴一个债券简称；可带行首行尾空格，兼容全角和半角括号</span></span></div>}
      <div className="bo-picker-list">{items.map(item=>{
        const window=collectionWindow(item);
        return <label key={item.id} data-picker-id={item.id}>
        <input type="checkbox" checked={checkedIds.has(item.id)} onChange={event=>setChecked(prev=>event.target.checked?[...prev,item.id]:prev.filter(id=>id!==item.id))}/>
        <span>{item.name} <small>{item.code}</small>
          {item.kind!=='curve'&&<small className="bo-picker-terms">起息日 {item.interestStart||'待核'} · 初始发行期限 {initialTerm(item)}</small>}
          {window&&<small className="bo-meta bo-picker-window" title={window.details}>{window.label}</small>}
          {key==='left'&&item.kind!=='curve'&&sortResult&&<small className="bo-meta" title={sortResult.metrics.get(item.id)?.detail}>{sortResult.metrics.get(item.id)?.label||'缺失'} · {sortResult.metrics.get(item.id)?.detail}</small>}
          <small className="bo-meta">{labels(item)}</small></span>
        </label>;
      })}</div>
    </section>;
  }
  const body=<>
    {!embedded&&<header><h2 id="bo-picker-title">选券中心</h2><button type="button" onClick={onClose}>关闭</button></header>}
    <div className="bo-controls"><label>搜索<input type="search" value={filters.search||''} onChange={e=>set('search',e.target.value)}/></label>
      {fields.map(([key,label])=><label key={key}>{label}<select value={filters[key]||''} onChange={e=>set(key,e.target.value)}>
        <option value="">全部</option>{[...new Set(catalog.flatMap(item=>key==='wave'?(item.waves||[]):[item[key]]).filter(Boolean).map(String))].sort(key==='issuer'?compareChinese:undefined).map(value=><option key={value}>{value}</option>)}
      </select></label>)}
    </div>
    <div className="bo-controls">
      <label>期限观察日<input type="date" value={tenor.date} onChange={e=>setTenor({...tenor,date:e.target.value})}/></label>
      {['min','max'].map(key=><label key={key}>{key==='min'?'最短年限':'最长年限'}<input type="number" min="0" step=".25" value={tenor[key]} onChange={e=>setTenor({...tenor,[key]:e.target.value})}/></label>)}
      <button type="button" disabled={!tenor.date||tenor.min===''||tenor.max===''||+tenor.max<+tenor.min||+tenor.min<0} onClick={()=>setFilters({...filters,tenorDate:tenor.date,min:+tenor.min,max:+tenor.max})}>应用期限</button>
      <button type="button" disabled={!filters.tenorDate} onClick={()=>set('tenorDate','')}>清除期限</button>
      {filters.tenorDate&&<small>{filters.tenorDate} · {filters.min}–{filters.max} 年</small>}
      {filters.tenorDate&&<small>期限初筛使用参考期限；存续或条款未确认时需继续核实。</small>}
    </div>
    {transferError&&<p role="alert">{transferError}</p>}
    {paste!==null&&<div role="dialog" className="bo-picker-paste" aria-label="粘贴简称"><label>每行一个简称<textarea value={paste} onChange={e=>setPaste(e.target.value)}/></label><button type="button" onClick={()=>importText(paste)}>确认导入</button><button type="button" onClick={()=>setPaste(null)}>取消</button></div>}
    {(unmatched.length>0||duplicates.length>0)&&<div role="dialog" aria-label="导入结果">{unmatched.length>0&&<p>未匹配：{unmatched.join('、')}</p>}{duplicates.map(group=><fieldset key={group.name}><legend>{group.name}：请选择代码</legend>{group.items.map(item=><label key={item.id}><input type="checkbox" checked={chosen.includes(item.id)} onChange={e=>setChosen(prev=>e.target.checked?[...prev,item.id]:prev.filter(id=>id!==item.id))}/>{item.name} · {item.code} · {item.issuer} · {item.id.split('.').at(-1)}</label>)}</fieldset>)}<button type="button" onClick={()=>{onChange([...new Set([...members,...chosen])]);setDuplicates([]);setUnmatched([])}}>完成</button></div>}
    <div className="bo-transfer">{side(left,'候选池','left')}<div className="bo-transfer-actions">
      <button type="button" disabled={!left.some(x=>checkedIds.has(x.id))} onClick={()=>move(left,true)}>移入 →</button>
      <button type="button" disabled={!right.some(x=>checkedIds.has(x.id))} onClick={()=>move(right,false)}>← 移出</button>
    </div>{side(right,'已加入','right')}</div>
  </>;
  if(embedded) return <section className="bo-picker-embedded" data-picker-embedded aria-label="选券中心">{body}</section>;
  return <dialog ref={ref} className="bo-dialog" onCancel={onClose} onClose={onClose} aria-labelledby="bo-picker-title">{body}</dialog>;
}

