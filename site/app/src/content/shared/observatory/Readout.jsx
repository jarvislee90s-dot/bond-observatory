import React,{useMemo,useState} from 'react';
import {finite} from './calculation.js';
import {formatVolume,provenanceSummary} from './Plots.jsx';
import {buildReadoutIndex} from './readoutIndex.js';
import {priceUnit,readRuler} from './viewModel.js';
const fmt=(value,unit)=>finite(value)?value.toLocaleString('zh-CN',{maximumFractionDigits:4})+' '+unit:'缺失';
export function Readout({lanes,date,unit,stacked,colors,faceUnit,metric}) {
  const detail=p=>p&&<>{metric!=='face'&&<> · 成交面额 {finite(p.face)?formatVolume(p.face,faceUnit)+' '+faceUnit:'缺失'}</>}{p.relativeInfo?' · 基期 '+p.relativeInfo.count+'/'+p.relativeInfo.window:''}</>;
  const periodInfo=row=>row?.start&&<small> · {row.start} 至 {row.end} · {row.tradingDays} 个交易日{row.truncated?' · 边界截短':''}</small>;
  const coverage=p=>p?.validDays!=null&&<small> · 有效 {p.validDays}/{p.totalDays} 天</small>;
  const readoutIndex=useMemo(()=>buildReadoutIndex(lanes),[lanes]);
  const display=value=>finite(value)?formatVolume(value,unit)+' '+unit:'缺失';
  return <section aria-label="量能日期读数" className="bo-readout">
    <h3>量能读数 {date||''}</h3>
    {!date?<p>悬停查看当日量能，点击量柱锁定日期。</p>:<div className="bo-readout-cards">{lanes.map(lane=>{
      const row=readoutIndex.get(lane.id)?.get(date);
      if(!stacked||!row)return <div key={lane.id}><strong>{lane.label}</strong><span>{finite(row?.value)?display(row.value):row?.parts[0]?.reason||'缺当日成交面额'}{detail(row?.parts[0])}{periodInfo(row)}{coverage(row?.parts[0])}</span></div>;
      const issuerRate=lane.metric==='turnover';
      const partial=issuerRate?row.partial:row.covered<row.totalMembers;
      return <div key={lane.id}><strong>{lane.label} · {partial?'已知小计':'合计'}</strong>
        <span>{row.reason||display(row.value)}{periodInfo(row)} {partial&&<small>覆盖 {row.covered}/{row.totalMembers} 只</small>}
          {issuerRate&&finite(row.groupBalance)&&<small> · 主体存量 {formatVolume(row.groupBalance,'万元')} 万元</small>}
          {issuerRate&&row.validDays!=null&&<small> · 主体可计算 {row.validDays}/{row.totalDays} 天</small>}</span>
        {row.parts.map(p=><span className="bo-volume-member" style={{borderColor:colors?.get(p.id)}} key={p.id}>{p.name} · {p.id} · {finite(p.value)?display(p.value):p.reason||'缺失'}{detail(p)}{coverage(p)}</span>)}</div>;
    })}</div>}
  </section>;
}
// Evidence cell with an OPERABLE source disclosure: a real button (keyboard/touch reachable,
// aria-expanded + aria-label carrying the description) toggles a visible detail line; the native
// title stays as a supplement. Same short provenance style as the mark titles. `detail` carries
// the per-record 期限/基准 lines for cells aggregated over records with differing tenors.
function SourceCell({text,sourceRefs,detail}) {
  const [open,setOpen]=useState(false);
  const description=provenanceSummary(sourceRefs,'来源')||'无来源记录';
  return <div className="bo-audit-evidence">
    <span>{text}</span>
    {(sourceRefs?.length||detail?.length)?<button type="button" className="bo-audit-src" aria-expanded={open} aria-label={detail?.length?`${description}；${detail.join('；')}`:description}
      title={detail?.length?`${description}；${detail.join('；')}`:description} onClick={()=>setOpen(o=>!o)}>源</button>:null}
    {open&&<div className="bo-audit-src-detail" role="note"><div>{description}</div>{detail?.map((line,i)=><div key={i}>{line}</div>)}</div>}
  </div>;
}
export function Ruler({open,onOpen,legs,onLegs,date,onDate,series,members,metric,auditRows,benchmarkLoading}) {
  const eligible=series.filter(item=>item.kind!=='dailySummary'&&(item.kind!=='curve'||metric!=='price'));
  const name=new Map(members.map(item=>[item.id,item.name]));
  const values=legs.map(key=>readRuler(series,key,date,metric));
  const both=values.every(x=>finite(x.value));
  const spread=metric==='yield', unit=spread?'BP':priceUnit(metric);
  const delta=both?(values[0].value-values[1].value)*(spread?100:1):null;
  const evidence=x=>finite(x.value)?x.value.toLocaleString('zh-CN',{maximumFractionDigits:4})+' '+x.unit+(x.status==='estimated'?' · PCHIP':''):'缺失';
  // Trade/valuation cells carry their own matched tenor and same-day benchmark; while a 共同基准
  // swap is in flight the previous benchmark's value AND provenance are hidden everywhere (the
  // in-flight numbers belong to the old curve), leaving 基准加载中 in the benchmark column.
  const benchOf=cell=>!benchmarkLoading&&finite(cell.benchmarkYieldPct)?cell.benchmarkYieldPct:null;
  const tenorOf=cell=>{
    if(benchmarkLoading||!finite(cell.benchmarkTenor)) return null;
    const tenors=new Set((cell.records||[]).map(r=>r.tenor).filter(finite));
    return tenors.size>1?'多期限':cell.benchmarkTenor.toFixed(2)+'Y';
  };
  const detailOf=cell=>{
    if(benchmarkLoading) return [];
    return (cell.records||[]).filter(r=>finite(r.tenor)||r.sourceRefs?.length).map(r=>{
      const parts=[finite(r.tenor)?`期限 ${r.tenor.toFixed(2)}Y`:'期限待核',
        `基准 ${finite(r.benchmarkYieldPct)?r.benchmarkYieldPct.toFixed(4)+' %':'缺失'}`];
      const source=provenanceSummary(r.sourceRefs,'来源');
      if(source) parts.push(source);
      return parts.join(' · ');
    });
  };
  const cellText=cell=>{
    const parts=[evidence(cell)];
    const tenor=tenorOf(cell);
    if(tenor) parts.push(tenor);
    const bench=benchOf(cell);
    if(bench!=null) parts.push('基准 '+bench.toFixed(4)+' %');
    return parts.join(' · ');
  };
  // 基准覆盖率：行级合并成交与估值两列的逐笔统计，部分可用时在基准列标注有效数。
  const coverage=row=>{
    const usable=(row.trade.benchmarkUsable||0)+(row.valuation.benchmarkUsable||0);
    const tenorCount=(row.trade.benchmarkTenorCount||0)+(row.valuation.benchmarkTenorCount||0);
    return usable>0&&tenorCount>usable?`（有效 ${usable}/${tenorCount}）`:'';
  };
  return <section className="bo-ruler">
    <label><input type="checkbox" checked={open} onChange={e=>onOpen(e.target.checked)}/> 同日双序列量尺</label>
    {open&&<div className="bo-controls">
      <label>比较日<input type="date" value={date} onChange={e=>onDate(e.target.value)}/></label>
      {legs.map((key,i)=><label key={i}>序列 {i+1}<select value={key} onChange={e=>onLegs(legs.map((leg,j)=>i===j?e.target.value:leg))}>
        <option value="">请选择</option>
        {key&&!eligible.some(s=>s.key===key)&&<option value={key}>原绑定 · 未显示</option>}
        {eligible.map(s=><option key={s.key} value={s.key}>{name.get(s.id)} · {s.label}</option>)}
      </select><span>{finite(values[i].value)?fmt(values[i].value,values[i].unit)+(values[i].status==='estimated'?' · 估算':''):key?values[i].reason:''}</span>
      {values[i].yieldFlag&&<small>{values[i].yieldFlag}</small>}</label>)}
      <output>序列 1 减序列 2 · {fmt(delta,unit)}</output>
    </div>}
    {open&&auditRows?.length>0&&<table className="bo-audit">
      <caption>同日核对表 · {date}</caption>
      <thead><tr><th>债券</th><th>期限</th><th>口径</th><th>笔数</th><th>成交</th><th>估值</th><th>基准</th><th>状态</th></tr></thead>
      <tbody>{auditRows.map(row=>{
        const reason=benchmarkLoading&&row.reason?row.reason.replace(/；?同日基准缺失$/,''):row.reason;
        return <tr key={row.id+'|'+row.basis}>
        <td>{row.name}</td>
        <td>{finite(row.remainingYears)?row.remainingYears.toFixed(2)+'Y':'待核'}</td>
        <td>{row.basis}</td>
        <td>{row.tradeCount}</td>
        <td><SourceCell text={cellText(row.trade)} sourceRefs={row.trade.sourceRefs} detail={detailOf(row.trade)}/></td>
        <td><SourceCell text={cellText(row.valuation)} sourceRefs={row.valuation.sourceRefs} detail={detailOf(row.valuation)}/></td>
        <td><SourceCell text={benchmarkLoading?'基准加载中':finite(row.benchmarkYieldPct)?row.benchmarkYieldPct.toFixed(4)+' %'+coverage(row):'缺失'} sourceRefs={benchmarkLoading?[]:row.benchmarkSources}/></td>
        <td>{row.status}{reason?<small> · {reason}</small>:null}</td>
      </tr>;})}
      </tbody>
    </table>}
  </section>;
}
