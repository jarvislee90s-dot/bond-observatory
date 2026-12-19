import React,{useEffect,useId,useMemo,useRef,useState} from 'react';
import {comparisonValues,comparisonDifference} from './compareModel.js';
import {isCalendarDate} from './workspaceState.js';

const columns=[['valuationPrice','估值净价差'],['tradePrice','成交净价差'],['valuationYield','估值收益率差'],['tradeYield','成交收益率差']];
const labels={valuationPrice:'估值净价',tradePrice:'成交净价',valuationYield:'估值收益率',tradeYield:'成交收益率'};
const number=v=>Number.isFinite(v)?Number(v.toFixed(4)).toString():'缺失';
const basisLabel={YTM:'到期收益率（YTM）',YTE:'行权收益率（YTE）'};
const describe=c=>{
 if(!c)return '缺失';
 const sources=[...new Set((c.sourceRefs||[]).map(x=>x?.provider||x?.源||x?.来源).filter(x=>typeof x==='string'&&!/[\\/]|\.json\b/i.test(x)))];
 return [`${number(c.value)} ${c.unit}`,basisLabel[c.basis]||c.basis,c.status==='estimated'?'PCHIP 估算':c.status==='observed'?'原值／中位数':'缺失',
  c.count>0?`${c.count} 笔`:null,c.reason,c.anchorDates?.length?'锚点 '+c.anchorDates.join('、')+' · 间隔 '+c.gapDays+' 日':null,
  sources.length?'来源 '+sources.join(' / '):null].filter(Boolean).join(' · ');
};
function Difference({a,b}) {
 const d=comparisonDifference(a,b), title=`A：${describe(a)}；B：${describe(b)}；A − B`;
 return <div className="bo-compare-cell"><span tabIndex="0" aria-label={title} title={title}>{d.missing?`缺 ${d.missing}`:`${number(d.value)} ${d.unit}${d.estimated?' · 估算':''}`}</span>
   <details><summary>取值明细</summary><table><tbody><tr><th>A</th><td>{describe(a)}</td></tr><tr><th>B</th><td>{describe(b)}</td></tr></tbody></table></details></div>;
}
export default function ComparePanel({adapter,members,active,interpolate,maxGap,defaultDate,stateRef,restoreSignal,onStateChange}){
 const bonds=useMemo(()=>members.filter(x=>x.kind!=='curve'),[members]);
 const [open,setOpen]=useState(true),[date,setDate]=useState(defaultDate||'');
 const controlsId=useId(),resultId=useId();
 const [draft,setDraft]=useState(date);
 useEffect(()=>{if(!date&&defaultDate){setDate(defaultDate);setDraft(defaultDate)}},[defaultDate,date]);
 const [a,setA]=useState(''),[selected,setSelected]=useState([]),[result,setResult]=useState(null);
 const [metric,setMetric]=useState('price'),[left,setLeft]=useState(''),[right,setRight]=useState('');
 const [advancedOpen,setAdvancedOpen]=useState(false);
 const lastRestoreKeyRef=useRef(null);
 const justRestoredRef=useRef(false);
 const compareSnapshot={open,date,a,selected:[...selected],metric,left,right,advancedOpen};
 const compareSnapshotJson=JSON.stringify(compareSnapshot);
 const lastSnapshotJsonRef=useRef(compareSnapshotJson);
 if(stateRef){
  stateRef.current=compareSnapshot;
 }
 useEffect(()=>{
  if(!restoreSignal||restoreSignal.key==null||restoreSignal.key===lastRestoreKeyRef.current)return;
  lastRestoreKeyRef.current=restoreSignal.key;
  justRestoredRef.current=true;
  const value=restoreSignal.value;
  if(value&&typeof value==='object'){
   setOpen(typeof value.open==='boolean'?value.open:true);
   const nextDate=typeof value.date==='string'?value.date:(defaultDate||'');
   setDate(nextDate);
   setDraft(nextDate);
   setA(typeof value.a==='string'?value.a:'');
   setSelected(Array.isArray(value.selected)?[...value.selected]:[]);
   setMetric(value.metric==='yield'?'yield':'price');
   setLeft(typeof value.left==='string'?value.left:'');
   setRight(typeof value.right==='string'?value.right:'');
   setAdvancedOpen(Boolean(value.advancedOpen));
  }else{
   setOpen(true);
   setDate(defaultDate||'');
   setDraft(defaultDate||'');
   setA('');
   setSelected([]);
   setMetric('price');
   setLeft('');
   setRight('');
   setAdvancedOpen(false);
  }
 },[restoreSignal,defaultDate]);
 useEffect(()=>{
  if(lastSnapshotJsonRef.current===compareSnapshotJson)return;
  lastSnapshotJsonRef.current=compareSnapshotJson;
  if(justRestoredRef.current){justRestoredRef.current=false;return;}
  onStateChange?.();
 },[compareSnapshotJson,onStateChange]);
 useEffect(()=>{setA(v=>bonds.some(b=>b.id===v)?v:'');setSelected(v=>v.filter(id=>bonds.some(b=>b.id===id)&&id!==a))},[bonds,a]);
 const ids=useMemo(()=>[...new Set([a,...selected,...(advancedOpen?[left.split('|')[0],right.split('|')[0]]:[])]
  .filter(id=>bonds.some(b=>b.id===id)))],[a,selected,advancedOpen,left,right,bonds]);
 const key=ids.join('|');
 const requestKey=JSON.stringify([key,date,interpolate,maxGap]);
 const current=result?.key===requestKey&&result.adapter===adapter?result:null;
 const loading=!!(active&&open&&ids.length&&!current);
 const error=current?.error;
 useEffect(()=>{
  if(!active||!open||!date||!ids.length)return;
  const controller=new AbortController();let live=true;
  adapter.getSelection({ids,start:date,end:date,warmupDays:interpolate?Math.max(120,(maxGap||30)*2):0,details:false,signal:controller.signal})
   .then(data=>{if(live)setResult({key:requestKey,adapter,data})})
   .catch(()=>{if(live)setResult({key:requestKey,adapter,error:'比较数据读取失败'})});
  return ()=>{live=false;controller.abort()};
 },[adapter,active,open,requestKey]);
 const rows=useMemo(()=>comparisonValues(current?.data||{},bonds.filter(b=>ids.includes(b.id)),date,{interpolate,maxGap}),[current,bonds,key,date,interpolate,maxGap]);
 const byId=new Map(rows.map(row=>[row.id,row])), ref=byId.get(a);
 const options=bonds.flatMap(bond=>['trade','valuation'].map(kind=>({key:bond.id+'|'+kind,label:bond.name+' · '+bond.id+' · '+(kind==='trade'?'成交':'估值')})));
 const advanced=key=>{const [id,kind]=key.split('|');return byId.get(id)?.[kind+(metric==='price'?'Price':'Yield')]};
 return <section className="bo-chart-grid bo-compare-grid" aria-label="同日比较">
 <div className="bo-settings bo-compare-settings">
 <div className="bo-compare-heading"><h3>同日比较</h3>
 <button type="button" aria-label={open?'折叠同日比较':'展开同日比较'} aria-expanded={open} aria-controls={`${controlsId} ${resultId}`} onClick={()=>setOpen(value=>!value)}>{open?'折叠':'展开'}</button></div>
 <div id={controlsId} hidden={!open}>{open&&<div className="bo-controls bo-compare-controls"><form onSubmit={event=>{event.preventDefault();if(isCalendarDate(draft))setDate(draft)}}>
 <label>比较日 <input type="text" inputMode="numeric" placeholder="YYYY-MM-DD" maxLength={10} value={draft} onChange={e=>setDraft(e.target.value)}/></label>
 <button type="submit" disabled={!isCalendarDate(draft)}>应用比较日</button></form><label>参考券 A <select value={a} onChange={e=>{const value=e.target.value;setA(value);setSelected(v=>v.filter(id=>id!==value))}}><option value="">请选择</option>{bonds.map(b=><option value={b.id} key={b.id}>{b.name||b.id} · {b.id}</option>)}</select></label>
 <fieldset><legend>对照券</legend>{bonds.filter(b=>b.id!==a).map(b=><label key={b.id}><input type="checkbox" checked={selected.includes(b.id)} onChange={e=>setSelected(v=>e.target.checked?[...v,b.id]:v.filter(id=>id!==b.id))}/><span>{b.name||b.id}</span></label>)}</fieldset>
 <details open={advancedOpen} onToggle={e=>setAdvancedOpen(e.currentTarget.open)}><summary>高级双序列比较</summary>
 <label>指标 <select value={metric} onChange={e=>setMetric(e.target.value)}><option value="price">净价</option><option value="yield">收益率</option></select></label>
 {[[left,setLeft,'序列 1'],[right,setRight,'序列 2']].map(([value,set,label])=><label key={label}>{label}<select value={value} onChange={e=>set(e.target.value)}><option value="">请选择</option>{options.map(o=><option key={o.key} value={o.key}>{o.label}</option>)}</select></label>)}</details>
 </div>}</div>
 </div>
 <div id={resultId} className="bo-compare-result" hidden={!open}>{open&&<>{loading&&<p>比较数据加载中</p>}{error&&<p role="alert">{error}</p>}
 {!loading&&!error&&<><p>参考券 {ref?.name||'未选择'} · {date} · A − B</p><table className="bo-audit"><thead><tr><th>对照券</th>{columns.map(([key,label])=><th key={key}>{label} A−B</th>)}</tr></thead><tbody>{selected.map(id=>{const row=byId.get(id);return <tr key={id}><td>{row?.name||id}</td>{columns.map(([key])=><td key={key}><Difference a={ref?.[key]} b={row?.[key]}/></td>)}</tr>})}</tbody></table>
 <details><summary>同券成交与估值交叉差</summary>{rows.map(row=><div key={row.id}>{row.name} · 净价 <Difference a={row.tradePrice} b={row.valuationPrice}/> · 收益率 <Difference a={row.tradeYield} b={row.valuationYield}/></div>)}</details>
 {advancedOpen&&<section aria-label="高级双序列结果"><h3>高级双序列结果</h3><Difference a={advanced(left)} b={advanced(right)}/></section>}</>}
 </>}</div>
 </section>;
}
