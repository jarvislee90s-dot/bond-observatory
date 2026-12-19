import React,{useEffect,useMemo,useRef,useState} from 'react';
import {
  pairChipDays,
  chipBins,
  clampChipWindow,
  chipExtent,
  chooseNiceBinWidth,
  buildNicePriceAxis,
  formatPriceTick,
  computeChipStats,
  computeFocusedPriceBounds,
  bucketChipAge,
} from './chipsModel.js';
import {ObservationRange} from './ObservationRange.jsx';
import {chartDates} from './tradingAxis.js';
import {PaginatedTradeDetails} from './TradeDetails.jsx';

const DAY=86400000;
const day=date=>Math.round(Date.parse(date)/DAY);
/** A range input needs a numeric value even while the text draft is incomplete or invalid. */
function sliderValue(value,bounds) {
  const parsed=parseDraft(value);
  const first=Date.parse(bounds.first), last=Date.parse(bounds.last);
  if(parsed===null||!Number.isFinite(first)||!Number.isFinite(last))return day(bounds.first);
  return Math.round(Math.min(Math.max(parsed,first),last)/DAY);
}
const date=value=>new Date(Number(value)*DAY).toISOString().slice(0,10);
const colors=Array.from({length:8},(_,index)=>`var(--chart-${index+1})`);
const AGE_COLORS={long:'var(--chart-8)',medium:'var(--chart-5)',short:'var(--terracotta)'};

function ChipDetails({rows,members,start,end,adapter}) {
  const [open,setOpen]=useState(false);
  const names=new Map(members.map(item=>[item.id,item.name]));
  return <>
    <details><summary>查看券日明细</summary><div className="bo-detail-scroll">
      {rows.length?<table><thead><tr><th>债券简称</th><th>债券代码</th><th>日期</th><th>日成交均价</th><th>成交面额（万元）</th><th>来源</th></tr></thead>
        <tbody>{rows.map(row=><tr key={row.id+'|'+row.date}><td>{names.get(row.id)}</td><td>{row.id}</td><td>{row.date}</td><td>{row.price.toFixed(4)}</td><td>{row.face.toLocaleString()}</td><td>{row.label}</td></tr>)}</tbody></table>:<p>当前范围无可配对的券日。</p>}
    </div></details>
    <details onToggle={event=>setOpen(event.currentTarget.open)}><summary>查看逐笔成交</summary>
      {open&&<PaginatedTradeDetails adapter={adapter} members={members} start={start} end={end}/>}
      {open&&rows.length>0&&<p>筹码分档沿用同源券日均价和面额。</p>}
    </details>
  </>;
}

function ChipStatsCards({stats,referencePrice,step}) {
  const fmt=v=>v!==null&&Number.isFinite(v)?v.toFixed(2):'—';
  return <div className="bo-chip-stats" data-chip-stats>
    <div><span>总成交面额</span><strong>{stats.totalFaceWan.toLocaleString('zh-CN',{maximumFractionDigits:2})} 万元</strong></div>
    <div><span>VWAP 加权成本</span><strong>{stats.vwap!==null?`${stats.vwap.toFixed(3)} 元`:'—'}</strong></div>
    <div><span>筹码主峰</span><strong>{stats.peakBin?`${formatPriceTick(stats.peakBin.low,step)}–${formatPriceTick(stats.peakBin.high,step)} 元`:'—'}</strong><small>{stats.peakBin?`占比 ${stats.peakBin.sharePct.toFixed(1)}%`:''}</small></div>
    <div><span>90% 集中区间</span><strong>{stats.range90?`${fmt(stats.range90[0])} – ${fmt(stats.range90[1])} 元`:'—'}</strong><small>{stats.concentration90!==null?`集中度 ${stats.concentration90.toFixed(2)}%`:''}</small></div>
    <div><span>参考价下方占比</span><strong>{stats.profitSharePct!==null?`${stats.profitSharePct.toFixed(1)}%`:'—'}</strong><small>{referencePrice!==null&&Number.isFinite(referencePrice)?`参考价 ${Number(referencePrice).toFixed(3)} 元`:'无有效参考价'}</small></div>
  </div>;
}

function SingleChart({rows,bins,dates,axis,stats,colorMode,ageSummary}) {
  const [pointDate,setPointDate]=useState(null);
  const [hoverBin,setHoverBin]=useState(null);
  const [hoverFace,setHoverFace]=useState(null);
  const point=rows.find(row=>row.date===pointDate);
  const maxFace=chipExtent(rows,'face').max||1;
  const floor=axis.axisMin, ceiling=axis.axisMax, span=ceiling-floor||1;
  const y=v=>195-Math.max(0,Math.min(1,(v-floor)/span))*165;
  const positions=new Map(dates.map((d,index)=>[d,index]));
  const x=d=>58+(positions.get(d)??0)/Math.max(1,dates.length-1)*500;
  const maxBin=chipExtent(bins,'total').max||1;
  const visibleRows=rows.filter(r=>r.price>=floor-axis.step&&r.price<=ceiling+axis.step);
  const line=visibleRows.map(r=>`${x(r.date)},${y(r.price)}`).join(' ');
  function readPoint(event) {
    const box=event.currentTarget.getBoundingClientRect();
    const vx=(event.clientX-box.left)*840/box.width, vy=(event.clientY-box.top)*340/box.height;
    let nearest=null, distance=18;
    for(const row of visibleRows) {
      const offset=Math.hypot(x(row.date)-vx,y(row.price)-vy);
      if(offset<distance) {nearest=row;distance=offset;}
    }
    setPointDate(nearest?.date??null);
  }
  const sources=[...new Set(rows.map(row=>row.label))].join(' / ');
  const inAxis=v=>v!==null&&Number.isFinite(v)&&v>=floor&&v<=ceiling;
  return <>
    <p className="bo-small">当期成交面额合计：{stats.totalFaceWan.toLocaleString('zh-CN')} 万元 · {sources} · 步长 {axis.step}</p>
    {colorMode==='age'&&<div className="bo-chip-age-legend" data-chip-age-legend>
      <span><i style={{background:AGE_COLORS.long}}/>长线 (&gt;20日) {ageSummary.longPct.toFixed(1)}%</span>
      <span><i style={{background:AGE_COLORS.medium}}/>中线 (6–20日) {ageSummary.mediumPct.toFixed(1)}%</span>
      <span><i style={{background:AGE_COLORS.short}}/>短线 (≤5日) {ageSummary.shortPct.toFixed(1)}%</span>
    </div>}
    <div className="bo-chip-chart" onPointerLeave={()=>{setPointDate(null);setHoverBin(null);setHoverFace(null);}}>
      {point&&<div className="bo-chip-tooltip" role="tooltip"><strong>{point.date}</strong><span>日成交均价 <b>{point.price.toFixed(4)} 元</b></span><span>成交面额 <b>{point.face.toLocaleString()} 万元</b></span><small>{point.label}</small></div>}
      {!point&&hoverBin&&<div className="bo-chip-tooltip" role="tooltip"><strong>{formatPriceTick(hoverBin.low,axis.step)} – {formatPriceTick(hoverBin.high,axis.step)} 元</strong><span>总面额 <b>{hoverBin.total.toLocaleString()} 万元</b></span>{colorMode==='age'&&<small>长线 {hoverBin.long.toLocaleString()} · 中线 {hoverBin.medium.toLocaleString()} · 短线 {hoverBin.short.toLocaleString()}</small>}</div>}
      {!point&&!hoverBin&&hoverFace&&<div className="bo-chip-tooltip" role="tooltip"><strong>{hoverFace.date}</strong><span>日成交面额 <b>{hoverFace.face.toLocaleString()} 万元</b></span><small>均价 {hoverFace.price.toFixed(4)} 元 · {hoverFace.label}</small></div>}
      <div className="bo-chip-scroll"><svg viewBox="0 0 840 340" role="img" aria-label="日成交均价、日成交面额与价格分档" onPointerMove={readPoint} onPointerDown={readPoint} style={{width:'100%',minWidth:650,height:'auto'}}>
        <text x="58" y="16" fontSize="12">日成交均价（元）</text><text x="588" y="16" fontSize="12">筹码分布（万元）</text>
        {axis.ticks.map(v=><g key={v}><line x1="58" x2="790" y1={y(v)} y2={y(v)} className="bo-gridline"/><text x="52" y={y(v)+4} textAnchor="end" fontSize="10">{formatPriceTick(v,axis.step)}</text></g>)}
        {stats.range90&&stats.range90.map((bound,idx)=>inAxis(bound)&&<line key={idx} x1="58" x2="790" y1={y(bound)} y2={y(bound)} stroke="var(--secondary)" strokeDasharray="4 3" strokeWidth="1"/>)}
        {inAxis(stats.peakPrice)&&<g><line x1="58" x2="790" y1={y(stats.peakPrice)} y2={y(stats.peakPrice)} stroke="var(--chart-2)" strokeDasharray="6 3 2 3" strokeWidth="1.2"/><text x="794" y={y(stats.peakPrice)+3} fontSize="10" fill="var(--chart-2)">峰 {formatPriceTick(stats.peakPrice,axis.step)}</text></g>}
        {inAxis(stats.vwap)&&<g><line x1="58" x2="790" y1={y(stats.vwap)} y2={y(stats.vwap)} stroke="var(--terracotta)" strokeWidth="1.5"/><text x="794" y={y(stats.vwap)+3} fontSize="10" fill="var(--terracotta)">VWAP {stats.vwap.toFixed(2)}</text></g>}
        {visibleRows.length>1&&<polyline points={line} fill="none" stroke="var(--chart-1)" strokeWidth="2"/>}
        {visibleRows.map(r=><circle key={r.date} data-chip-price-date={r.date} cx={x(r.date)} cy={y(r.price)} r="2.2" fill="var(--chart-1)"/>)}
        {point&&<g pointerEvents="none"><line x1={x(point.date)} x2={x(point.date)} y1="30" y2="300" stroke="var(--chart-guide)" strokeDasharray="4 4"/><circle cx={x(point.date)} cy={y(point.price)} r="4" fill="var(--slate)"/></g>}
        {bins.map(b=>{
          const top=Math.max(30,y(Math.min(ceiling,b.high)));
          const bottom=Math.min(195,y(Math.max(floor,b.low)));
          const h=Math.max(2,bottom-top-1);
          if(b.high<floor||b.low>ceiling)return null;
          if(colorMode==='age'&&b.total>0){
            const wLong=195*b.long/maxBin, wMed=195*b.medium/maxBin, wShort=195*b.short/maxBin;
            return <g key={b.low} onPointerEnter={()=>setHoverBin(b)}>
              <rect x="588" y={top} width={wLong} height={h} fill={AGE_COLORS.long}/>
              <rect x={588+wLong} y={top} width={wMed} height={h} fill={AGE_COLORS.medium}/>
              <rect x={588+wLong+wMed} y={top} width={wShort} height={h} fill={AGE_COLORS.short}/>
            </g>;
          }
          return <rect key={b.low} x="588" y={top} width={195*b.total/maxBin} height={h} fill="var(--chart-6)" onPointerEnter={()=>setHoverBin(b)}><title>{formatPriceTick(b.low,axis.step)} – {formatPriceTick(b.high,axis.step)}：{b.total.toLocaleString()} 万元</title></rect>;
        })}
        <text x="58" y="220" fontSize="12">日成交面额（万元）</text><text x="52" y="235" textAnchor="end" fontSize="10">{maxFace.toLocaleString()}</text>
        <line x1="58" x2="558" y1="300" y2="300" className="bo-axis"/>{rows.map(r=><rect key={r.date} x={x(r.date)-1.5} y={300-65*r.face/maxFace} width="3" height={65*r.face/maxFace} fill="var(--chart-6)" onPointerEnter={()=>setHoverFace(r)} onPointerLeave={()=>setHoverFace(null)}><title>{r.date}：{r.face.toLocaleString()} 万元</title></rect>)}
        <text x="58" y="320" fontSize="10">{dates[0]}</text><text x="558" y="320" textAnchor="end" fontSize="10">{dates.at(-1)}</text>
      </svg></div>
    </div>
  </>;
}

function GroupSvgChart({bins,axis,bonds,groupMax,stats}) {
  const [hoverBin,setHoverBin]=useState(null);
  const floor=axis.axisMin, ceiling=axis.axisMax, span=ceiling-floor||1;
  const y=v=>230-Math.max(0,Math.min(1,(v-floor)/span))*205;
  const plotLeft=58, plotWidth=320;
  return <div className="bo-chip-chart" data-reviewed-rows onPointerLeave={()=>setHoverBin(null)}>
    <p className="bo-small">
      总面额 {stats.totalFaceWan.toLocaleString('zh-CN',{maximumFractionDigits:2})} 万元
      {stats.vwap!==null?` · VWAP ${stats.vwap.toFixed(3)}`:''}
      {stats.peakPrice!==null?` · 主峰 ${formatPriceTick(stats.peakPrice,axis.step)}`:''}
      {stats.range90?` · 90% 区间 ${stats.range90[0].toFixed(2)}–${stats.range90[1].toFixed(2)}`:''}
    </p>
    {hoverBin&&<div className="bo-chip-tooltip" role="tooltip">
      <strong>{formatPriceTick(hoverBin.low,axis.step)} – {formatPriceTick(hoverBin.high,axis.step)} 元</strong>
      <span>合计 <b>{hoverBin.total.toLocaleString()} 万元</b></span>
      {bonds.map(b=>hoverBin.byId[b.id]?<span key={b.id}>{b.name}：{hoverBin.byId[b.id].toLocaleString()} 万元</span>:null)}
    </div>}
    <svg viewBox="0 0 410 262" role="img" aria-label="分组筹码分布峰图" style={{width:'100%',height:'auto'}}>
      {axis.ticks.map(v=><g key={v}><line x1={plotLeft} x2={plotLeft+plotWidth} y1={y(v)} y2={y(v)} className="bo-gridline"/><text x={plotLeft-6} y={y(v)+4} textAnchor="end" fontSize="10">{formatPriceTick(v,axis.step)}</text></g>)}
      <line x1={plotLeft} x2={plotLeft} y1="25" y2="230" className="bo-axis"/>
      <line x1={plotLeft} x2={plotLeft+plotWidth} y1="230" y2="230" className="bo-axis"/>
      {bins.map(bin=>{
        if(bin.high<floor||bin.low>ceiling)return null;
        const top=Math.max(25,y(Math.min(ceiling,bin.high)));
        const bottom=Math.min(230,y(Math.max(floor,bin.low)));
        const h=Math.max(2,bottom-top-1);
        let cursor=plotLeft;
        return <g key={bin.low} onPointerEnter={()=>setHoverBin(bin)}>
          {bonds.map((b,i)=>{
            const amount=bin.byId[b.id]||0;
            if(amount<=0)return null;
            const w=groupMax>0?plotWidth*amount/groupMax:0;
            const seg=<rect key={b.id} x={cursor} y={top} width={w} height={h} fill={colors[i%colors.length]}><title>{b.name}: {amount.toLocaleString()} 万元</title></rect>;
            cursor+=w;
            return seg;
          })}
        </g>;
      })}
      <text x={plotLeft} y="248" fontSize="10">0</text>
      <text x={plotLeft+plotWidth/2} y="248" textAnchor="middle" fontSize="10">{(groupMax/2).toLocaleString()}</text>
      <text x={plotLeft+plotWidth} y="248" textAnchor="end" fontSize="10">{groupMax.toLocaleString()} 万元</text>
    </svg>
  </div>;
}

/** Dates and sliders are two views of ONE draft: typing a start then dragging the end
 *  slider must not overwrite the typed start (spec §4 "与日期草稿同步"). The applied
 *  value only changes when the user submits. */
function parseDraft(value) {
  const text = String(value ?? '').trim();
  if (!text) return null;
  const iso = /^\d{8}$/.test(text) ? `${text.slice(0,4)}-${text.slice(4,6)}-${text.slice(6)}` : text;
  if (!/^\d{4}-\d{2}-\d{2}$/.test(iso)) return null;
  const parsed = new Date(`${iso}T00:00:00Z`);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0,10) === iso ? parsed.getTime() : null;
}

function WindowControl({value,bounds,onChange,onUseDefault,label}) {
  const {start,end}=value;
  const [draft,setDraft]=useState({start,end});
  useEffect(()=>{setDraft({start,end})},[start,end]);
  const clamp=next=>{
    const a=parseDraft(next.start), b=parseDraft(next.end);
    if(a===null&&b===null)return next;
    if(a===null)return {start:next.end,end:next.end};
    if(b===null)return {start:next.start,end:next.start};
    return {start:a<=b?next.start:next.end,end:b>=a?next.end:next.start};
  };
  return <fieldset className="bo-chip-window"><legend>{label}</legend>
    <ObservationRange label={label} value={value} bounds={bounds} onChange={onChange} onUseDefault={onUseDefault} draftOverride={{value:draft,onChange:setDraft}}/>
    <div className="bo-chip-window-controls">
      <label>开始 {draft.start}<input aria-label={`${label}开始滑块`} type="range" min={day(bounds.first)} max={day(bounds.last)} value={sliderValue(draft.start,bounds)} onChange={e=>setDraft(previous=>{const endDay=sliderValue(previous.end,bounds);return clamp({...previous,start:date(Math.min(Number(e.target.value),endDay))})})}/></label>
      <label>结束 {draft.end}<input aria-label={`${label}结束滑块`} type="range" min={day(bounds.first)} max={day(bounds.last)} value={sliderValue(draft.end,bounds)} onChange={e=>setDraft(previous=>{const startDay=sliderValue(previous.start,bounds);return clamp({...previous,end:date(Math.max(Number(e.target.value),startDay))})})}/></label>
    </div>
  </fieldset>;
}

export function ChipsPanel({adapter,meta,selectedMap,shared,active:panelActive=true,dataRevision=0,stateRef,restoreSignal,onStateChange}){
  const rawBounds=meta.observationBounds?.first?meta.observationBounds:meta.calendarBounds;
  const bounds=rawBounds.first&&rawBounds.last?rawBounds:{first:'2000-01-01',last:'2000-01-01'};
  const sharedWindow=shared.start&&shared.end?shared:{start:bounds.first,end:bounds.last};
  const bonds=shared.ids.map(id=>selectedMap.get(id)).filter(item=>item&&item.kind!=='curve');
  const [loaded,setLoaded]=useState(null),[selected,setSelected]=useState(''),[width,setWidth]=useState(''),[mode,setMode]=useState('single');
  const [colorMode,setColorMode]=useState('standard'),[focusMode,setFocusMode]=useState('full');
  const [singleWindow,setSingleWindow]=useState(null);
  const [groups,setGroups]=useState([{key:1,ids:shared.ids,window:null}]);
  const [comparisonWindow,setComparisonWindow]=useState(null);
  const [nextKey,setNextKey]=useState(2);
  const lastRestoreKeyRef=useRef(null);
  const justRestoredRef=useRef(false);
  const snapshotJsonRef=useRef('');
  if(stateRef){
    stateRef.current={
      mode,
      selected,
      width,
      colorMode,
      focusMode,
      singleWindow:singleWindow?{...singleWindow}:null,
      groups:groups.map(g=>({
        key:g.key,
        ids:Array.isArray(g.ids)?[...g.ids]:[],
        window:g.window?{...g.window}:null,
      })),
      comparisonWindow:comparisonWindow?{...comparisonWindow}:null,
    };
  }
  useEffect(()=>{
    if(!restoreSignal||restoreSignal.key==null||restoreSignal.key===lastRestoreKeyRef.current)return;
    lastRestoreKeyRef.current=restoreSignal.key;
    justRestoredRef.current=true;
    const value=restoreSignal.value;
    if(value&&typeof value==='object'){
      setMode(value.mode==='groups'?'groups':'single');
      setSelected(typeof value.selected==='string'?value.selected:'');
      setWidth(value.width===undefined||value.width===null?'':String(value.width));
      setColorMode(value.colorMode==='age'?'age':'standard');
      setFocusMode(value.focusMode==='focused'?'focused':'full');
      setSingleWindow(value.singleWindow&&typeof value.singleWindow==='object'&&value.singleWindow.start&&value.singleWindow.end
        ?{start:String(value.singleWindow.start),end:String(value.singleWindow.end)}
        :null);
      if(Array.isArray(value.groups)&&value.groups.length){
        let maxKey=0;
        const cloned=value.groups.map((g,idx)=>{
          const key=Number.isFinite(Number(g?.key))?Number(g.key):idx+1;
          if(key>maxKey)maxKey=key;
          const win=g?.window&&typeof g.window==='object'&&g.window.start&&g.window.end
            ?{start:String(g.window.start),end:String(g.window.end)}
            :null;
          return {key,ids:Array.isArray(g?.ids)?[...g.ids]:[],window:win};
        });
        setGroups(cloned);
        setNextKey(maxKey+1);
      }else{
        setGroups([{key:1,ids:[...shared.ids],window:null}]);
        setNextKey(2);
      }
      setComparisonWindow(value.comparisonWindow&&typeof value.comparisonWindow==='object'&&value.comparisonWindow.start&&value.comparisonWindow.end
        ?{start:String(value.comparisonWindow.start),end:String(value.comparisonWindow.end)}
        :null);
    }else{
      setMode('single');
      setSelected('');
      setWidth('');
      setColorMode('standard');
      setFocusMode('full');
      setSingleWindow(null);
      setGroups([{key:1,ids:[...shared.ids],window:null}]);
      setComparisonWindow(null);
      setNextKey(2);
    }
  },[restoreSignal,shared.ids]);
  useEffect(()=>{
    const nextJson=stateRef?.current?JSON.stringify(stateRef.current):'';
    if(justRestoredRef.current){
      justRestoredRef.current=false;
      snapshotJsonRef.current=nextJson;
      return;
    }
    if(snapshotJsonRef.current&&nextJson&&snapshotJsonRef.current!==nextJson){
      snapshotJsonRef.current=nextJson;
      onStateChange?.();
    }else{
      snapshotJsonRef.current=nextJson;
    }
  },[mode,selected,width,colorMode,focusMode,singleWindow,groups,comparisonWindow,onStateChange,stateRef]);
  const active=bonds.some(b=>b.id===selected)?selected:bonds[0]?.id;
  const groupIds=new Set(groups.flatMap(g=>g.ids));
  const ids=JSON.stringify(bonds.filter(b=>mode==='single'?b.id===active:groupIds.has(b.id)).map(b=>b.id));
  const w=clampChipWindow(singleWindow||sharedWindow,bounds.first,bounds.last);
  const groupWindows=groups.map(group=>({...group,...clampChipWindow(group.window||sharedWindow,bounds.first,bounds.last)}));
  const visibleWindows=mode==='groups'&&groupWindows.length?groupWindows:[w];
  const loadStart=visibleWindows.map(window=>window.start).sort()[0];
  const loadEnd=visibleWindows.map(window=>window.end).sort().at(-1);
  const requestKey=JSON.stringify([ids,loadStart,loadEnd,dataRevision]);
  const current=loaded?.adapter===adapter&&loaded.key===requestKey?loaded:null;
  const data=current?.data, error=current?.error;
  useEffect(()=>{
    if(!panelActive||ids==='[]') return;
    const controller=new AbortController();
    adapter.getSelection({ids:JSON.parse(ids),start:loadStart,end:loadEnd,warmupDays:0,details:false,signal:controller.signal})
      .then(result=>{if(!controller.signal.aborted)setLoaded({adapter,key:requestKey,data:result});})
      .catch(e=>{if(!controller.signal.aborted)setLoaded({adapter,key:requestKey,error:e.message||'数据加载失败'});});
    return ()=>controller.abort();
  },[adapter,ids,loadStart,loadEnd,panelActive,requestKey]);
  const days=useMemo(()=>data?pairChipDays(data,JSON.parse(ids),loadStart,loadEnd):[],[data,ids,loadStart,loadEnd]);
  const dates=chartDates(w.start,w.end,bonds.filter(bond=>bond.id===active),data?.closedCalendar);
  const displayedDates=new Set(dates);
  const rows=days.filter(row=>row.id===active&&displayedDates.has(row.date));
  const groupData=groupWindows.map(g=>({...g,rows:days.filter(r=>g.ids.includes(r.id)&&r.date>=g.start&&r.date<=g.end)}));
  const allRows=mode==='single'?rows:groupData.flatMap(g=>g.rows);
  const fullExtent=chipExtent(allRows,'price');
  const focusedBounds=mode==='single'&&focusMode==='focused'&&allRows.length?computeFocusedPriceBounds(allRows):fullExtent;
  const axisMinInput=Number.isFinite(focusedBounds.min)?focusedBounds.min:fullExtent.min;
  const axisMaxInput=Number.isFinite(focusedBounds.max)?focusedBounds.max:fullExtent.max;
  const binWidth=chooseNiceBinWidth(axisMinInput,axisMaxInput,width);
  const axis=buildNicePriceAxis(axisMinInput,axisMaxInput,binWidth);
  const bins=chipBins(rows,binWidth,w.end);
  const referencePrice=rows.length?rows[rows.length-1].price:null;
  const singleStats=computeChipStats(rows,bins,referencePrice);
  const ageSummary=bucketChipAge(rows,w.end);
  const groupBins=groupData.map(g=>chipBins(g.rows,binWidth,g.end));
  const updateGroup=(key,patch)=>setGroups(gs=>gs.map(g=>g.key===key?{...g,...patch}:g));
  return <section className="bo-chips" aria-label="筹码分布"><section className="bo-block"><h3>筹码分布</h3>
    <p>按同源的日成交均价和成交面额分档。DM 逐笔汇总与 Wind 日度近似各自标注来源。</p>
    <ul className="bo-chip-list">{bonds.map(b=><li key={b.id} data-chip-id={b.id}><button type="button" className="btn small" aria-pressed={active===b.id} onClick={()=>{setSelected(b.id);setMode('single')}}>{b.name} <small>{b.code}</small></button></li>)}</ul>
    {!bonds.length&&<p data-empty="chips">比较篮中没有债券；请在公共配置中移入债券。</p>}
    {ids!=='[]'&&!data&&!error&&<p>正在加载筹码数据…</p>}{error&&<p role="alert">数据加载失败：{error}</p>}
    {bonds.length>0&&<>{data&&<p>已加载区间：{loadStart} 至 {loadEnd}（含两端）；可配对 {days.length} 个券日。</p>}
      <p>收益率模式暂不可用：当前日成交均价和面额数据未提供可配对的成交收益率，独立估值不能替代成交收益率。</p>
      <div className="bo-controls">
        <div className="seg" role="group" aria-label="筹码比较模式"><button type="button" aria-pressed={mode==='single'} onClick={()=>setMode('single')}>单券</button><button type="button" aria-pressed={mode==='groups'} onClick={()=>setMode('groups')}>分组比较</button></div>
        {mode==='single'&&<>
          <div className="seg" role="group" aria-label="筹码着色模式"><button type="button" aria-pressed={colorMode==='standard'} onClick={()=>setColorMode('standard')}>标准</button><button type="button" aria-pressed={colorMode==='age'} onClick={()=>setColorMode('age')}>筹码龄（新旧分层）</button></div>
          <div className="seg" role="group" aria-label="价格纵轴范围"><button type="button" aria-pressed={focusMode==='full'} onClick={()=>setFocusMode('full')}>完整区间</button><button type="button" aria-pressed={focusMode==='focused'} onClick={()=>setFocusMode('focused')}>聚焦 95% 主区间</button></div>
        </>}
        <label>手动档宽（留空自动） <input type="number" min="0.001" step="any" value={width} onChange={e=>setWidth(e.target.value)}/></label>
      </div>
      {width!==''&&!(Number(width)>0)&&<p role="alert">档宽必须大于零。</p>}
      {mode==='single'?<><WindowControl label="单券分析窗口" value={w} bounds={bounds} onChange={setSingleWindow}
        onUseDefault={singleWindow?()=>setSingleWindow(null):undefined}/>
        {data&&(!rows.length?<p>该券在当前区间没有同源且有效的日均价和正成交面额。</p>:<div data-reviewed-rows>
          <h4>{active} · 债券筹码分布图</h4>
          <ChipStatsCards stats={singleStats} referencePrice={referencePrice} step={axis.step}/>
          <SingleChart rows={rows} bins={bins} dates={dates} axis={axis} stats={singleStats} colorMode={colorMode} ageSummary={ageSummary}/>
        </div>)}
        {data&&<ChipDetails rows={rows} members={bonds.filter(b=>b.id===active)} start={w.start} end={w.end} adapter={adapter}/>}
      </>:<>
        <button type="button" className="btn" onClick={()=>{setGroups(gs=>[...gs,{key:nextKey,ids:[],window:comparisonWindow}]);setNextKey(n=>n+1)}}>增加组</button>
        <fieldset className="bo-chip-window"><legend>多图比较观察期</legend>
          <ObservationRange label="多图比较观察期" value={comparisonWindow||shared} bounds={bounds} applyLabel="应用到所有分组"
            onChange={window=>{setComparisonWindow(window);setGroups(gs=>gs.map(group=>({...group,window})));}}/>
        </fieldset>
        <p>各组共用规整价格 Y 轴（步长 {axis.step}），面额按各组自身刻度显示；同档按债券堆积，单位：万元。</p>
        <div style={{display:'flex',flexWrap:'wrap',gap:16,alignItems:'start'}}>{groupData.map((g,index)=>{
          const max=chipExtent(groupBins[index],'total').max, groupMax=Number.isFinite(max)?max:0;
          const gStats=computeChipStats(g.rows,groupBins[index],null);
          return <section key={g.key} className="bo-block" style={{flex:'1 1 480px',minWidth:0,overflowX:'auto'}} data-chip-group={g.key}><h4>组 {index+1} <button type="button" className="btn small danger" onClick={()=>setGroups(gs=>gs.filter(x=>x.key!==g.key))}>删除组</button></h4>
            <WindowControl label={`组 ${index+1}窗口`} value={g} bounds={bounds} onChange={window=>updateGroup(g.key,{window})}
              onUseDefault={g.window?()=>updateGroup(g.key,{window:null}):undefined}/>
            <div>{bonds.map((b,i)=><label key={b.id} style={{marginRight:12}}><input type="checkbox" checked={g.ids.includes(b.id)} onChange={e=>updateGroup(g.key,{ids:e.target.checked?[...g.ids,b.id]:g.ids.filter(id=>id!==b.id)})}/><span style={{color:colors[i%colors.length]}}>■</span> {b.name} {b.code}</label>)}</div>
            {data&&!g.rows.length?<p>当前组没有可配对的券日。</p>:<GroupSvgChart bins={groupBins[index]} axis={axis} bonds={bonds} groupMax={groupMax} stats={gStats}/>}
            {data&&<ChipDetails rows={g.rows} members={bonds.filter(b=>g.ids.includes(b.id))} start={g.start} end={g.end} adapter={adapter}/>}
          </section>;
        })}</div>
      </>}
    </>}
  </section></section>;
}
