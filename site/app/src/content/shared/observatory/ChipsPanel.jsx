import React,{useEffect,useMemo,useState} from 'react';
import {pairChipDays,chipBins,clampChipWindow,chipExtent} from './chipsModel.js';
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
function SingleChart({rows,bins,dates}) {
  const [pointDate,setPointDate]=useState(null);
  const point=rows.find(row=>row.date===pointDate);
  const price=chipExtent(rows,'price'), maxFace=chipExtent(rows,'face').max;
  const floor=bins.length?Math.min(price.min,bins[0].low):price.min;
  const ceiling=bins.length?Math.max(price.max,bins[bins.length-1].high):price.max;
  const span=ceiling-floor||1, y=v=>190-(v-floor)/span*160;
  const positions=new Map(dates.map((date,index)=>[date,index]));
  const x=d=>55+positions.get(d)/Math.max(1,dates.length-1)*515;
  const maxBin=chipExtent(bins,'total').max||1;
  const line=rows.map(r=>`${x(r.date)},${y(r.price)}`).join(' ');
  const total=rows.reduce((sum,r)=>sum+r.face,0);
  function readPoint(event) {
    const box=event.currentTarget.getBoundingClientRect();
    const vx=(event.clientX-box.left)*820/box.width, vy=(event.clientY-box.top)*330/box.height;
    let nearest=null, distance=9;
    for(const row of rows) {
      const offset=Math.hypot(x(row.date)-vx,y(row.price)-vy);
      if(offset<distance) {nearest=row;distance=offset;}
    }
    setPointDate(nearest?.date??null);
  }
  const sources=[...new Set(rows.map(row=>row.label))].join(' / ');
  return <><p>当期成交面额合计：{total.toLocaleString()} 万元 · {sources}</p>
    <div className="bo-chip-chart" onPointerLeave={()=>setPointDate(null)}>
    {point&&<div className="bo-chip-tooltip" role="tooltip"><strong>{point.date}</strong><span>日成交均价 <b>{point.price.toFixed(4)} 元</b></span><span>成交面额 <b>{point.face.toLocaleString()} 万元</b></span><small>{point.label}</small></div>}
    <div className="bo-chip-scroll"><svg viewBox="0 0 820 330" role="img" aria-label="日成交均价、日成交面额与价格分档" onPointerMove={readPoint} onPointerDown={readPoint} style={{width:'100%',minWidth:650,height:'auto'}}>
      <text x="55" y="16" fontSize="12">日成交均价（元）</text><text x="600" y="16" fontSize="12">价格分档面额（万元）</text>
      {[0,0.5,1].map(t=>{const v=floor+span*t;return <g key={t}><line x1="55" x2="810" y1={y(v)} y2={y(v)} stroke="var(--chart-grid)"/><text x="2" y={y(v)+4} fontSize="10">{v.toFixed(3)}</text></g>})}
      <polyline points={line} fill="none" stroke="var(--chart-1)" strokeWidth="2"/>{rows.map(r=><circle key={r.date} data-chip-price-date={r.date} cx={x(r.date)} cy={y(r.price)} r="2" fill="var(--chart-1)"/>)}
      {point&&<g pointerEvents="none"><line x1={x(point.date)} x2={x(point.date)} y1="30" y2="295" stroke="var(--chart-guide)" strokeDasharray="4 4"/><circle cx={x(point.date)} cy={y(point.price)} r="4" fill="var(--slate)"/></g>}
      {bins.map(b=><rect key={b.low} x="600" y={y(b.high)} width={200*b.total/maxBin} height={Math.max(1,y(b.low)-y(b.high))} fill="var(--chart-6)"><title>{b.low.toFixed(4)} – {b.high.toFixed(4)}：{b.total.toLocaleString()} 万元</title></rect>)}
      <text x="55" y="215" fontSize="12">日成交面额（万元）</text><text x="3" y="230" fontSize="10">{maxFace.toLocaleString()}</text>
      <line x1="55" x2="570" y1="295" y2="295" stroke="var(--chart-axis)"/>{rows.map(r=><rect key={r.date} x={x(r.date)-1.5} y={295-65*r.face/maxFace} width="3" height={65*r.face/maxFace} fill="var(--chart-6)"><title>{r.date}：{r.face.toLocaleString()} 万元</title></rect>)}
      <text x="55" y="315" fontSize="10">{dates[0]}</text><text x="570" y="315" textAnchor="end" fontSize="10">{dates.at(-1)}</text>
    </svg></div></div></>;
}
/** Dates and sliders are two views of ONE draft: typing a start then dragging the end
 *  slider must not overwrite the typed start (spec §4 "与日期草稿同步"). The applied
 *  value only changes when the user submits. */
/** Accepts YYYY-MM-DD and YYYYMMDD (the input parser in workspaceState does the same);
 *  returns null for empty or in-progress text instead of throwing. */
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
  // Mid-edit drafts can be empty or malformed (e.g. "2026102"); dragging a slider must not
  // produce an invalid Date, so a non-parsable side falls back to the other side's day.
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
export function ChipsPanel({adapter,meta,selectedMap,shared,active:panelActive=true,dataRevision=0}){
  const rawBounds=meta.observationBounds?.first?meta.observationBounds:meta.calendarBounds;
  const bounds=rawBounds.first&&rawBounds.last?rawBounds:{first:'2000-01-01',last:'2000-01-01'};
  const sharedWindow=shared.start&&shared.end?shared:{start:bounds.first,end:bounds.last};
  const bonds=shared.ids.map(id=>selectedMap.get(id)).filter(item=>item&&item.kind!=='curve');
  const [loaded,setLoaded]=useState(null),[selected,setSelected]=useState(''),[width,setWidth]=useState(''),[mode,setMode]=useState('single');
  const [singleWindow,setSingleWindow]=useState(null);
  const [groups,setGroups]=useState([{key:1,ids:shared.ids,window:null}]);
  const [comparisonWindow,setComparisonWindow]=useState(null);
  const [nextKey,setNextKey]=useState(2);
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
  const extent=chipExtent(allRows,'price'), auto=allRows.length?Math.max(0.01,(extent.max-extent.min)/20):1;
  const binWidth=width===''?auto:Number(width), bins=chipBins(rows,binWidth);
  const groupBins=groupData.map(g=>chipBins(g.rows,binWidth));
  const occupied=[...new Set(groupBins.flatMap(bs=>bs.map(b=>b.low)))].sort((a,b)=>a-b);
  const count=occupied.length&&binWidth>0?Math.round((occupied[occupied.length-1]-occupied[0])/binWidth)+1:0;
  const levels=count<=1000?Array.from({length:count},(_,i)=>occupied[occupied.length-1]-i*binWidth):[];
  const updateGroup=(key,patch)=>setGroups(gs=>gs.map(g=>g.key===key?{...g,...patch}:g));
  return <section className="bo-chips" aria-label="筹码分布"><section className="bo-block"><h3>筹码分布</h3>
    <p>按同源的日成交均价和成交面额分档。DM 逐笔汇总与 Wind 日度近似各自标注来源。</p>
    <ul className="bo-chip-list">{bonds.map(b=><li key={b.id} data-chip-id={b.id}><button type="button" className="btn small" aria-pressed={active===b.id} onClick={()=>{setSelected(b.id);setMode('single')}}>{b.name} <small>{b.code}</small></button></li>)}</ul>
    {!bonds.length&&<p data-empty="chips">比较篮中没有债券；请在公共配置中移入债券。</p>}
    {ids!=='[]'&&!data&&!error&&<p>正在加载筹码数据…</p>}{error&&<p role="alert">数据加载失败：{error}</p>}
    {bonds.length>0&&<>{data&&<p>已加载区间：{loadStart} 至 {loadEnd}（含两端）；可配对 {days.length} 个券日。</p>}
      <p>收益率模式暂不可用：当前日成交均价和面额数据未提供可配对的成交收益率，独立估值不能替代成交收益率。</p>
      <div className="bo-controls"><div className="seg" role="group" aria-label="筹码比较模式"><button type="button" aria-pressed={mode==='single'} onClick={()=>setMode('single')}>单券</button><button type="button" aria-pressed={mode==='groups'} onClick={()=>setMode('groups')}>分组比较</button></div>
      <label>手动档宽（留空自动） <input type="number" min="0.001" step="any" value={width} onChange={e=>setWidth(e.target.value)}/></label></div>
      {width!==''&&!(binWidth>0)&&<p role="alert">档宽必须大于零。</p>}
      {mode==='single'?<><WindowControl label="单券分析窗口" value={w} bounds={bounds} onChange={setSingleWindow}
        onUseDefault={singleWindow?()=>setSingleWindow(null):undefined}/>
        {data&&(!rows.length?<p>该券在当前区间没有同源且有效的日均价和正成交面额。</p>:<div data-reviewed-rows>
          <h4>{active} · 日成交均价与成交面额</h4>
          <SingleChart rows={rows} bins={bins} dates={dates}/>
        </div>)}
        {data&&<ChipDetails rows={rows} members={bonds.filter(b=>b.id===active)} start={w.start} end={w.end} adapter={adapter}/>}
      </>:<>
        <button type="button" className="btn" onClick={()=>{setGroups(gs=>[...gs,{key:nextKey,ids:[],window:comparisonWindow}]);setNextKey(n=>n+1)}}>增加组</button>
        <fieldset className="bo-chip-window"><legend>多图比较观察期</legend>
          <ObservationRange label="多图比较观察期" value={comparisonWindow||shared} bounds={bounds} applyLabel="应用到所有分组"
            onChange={window=>{setComparisonWindow(window);setGroups(gs=>gs.map(group=>({...group,window})));}}/>
        </fieldset>
        <p>各组共用价格档位，面额按各组自身刻度显示；同档按债券堆积，单位：万元。</p>
        {count>1000&&<p role="alert">档位超过 1000 个，请增大手动档宽。</p>}
        <div style={{display:'flex',flexWrap:'wrap',gap:16,alignItems:'start'}}>{groupData.map((g,index)=>{const max=chipExtent(groupBins[index],'total').max, groupMax=Number.isFinite(max)?max:0; return <section key={g.key} className="bo-block" style={{flex:'1 1 480px',minWidth:0,overflowX:'auto'}} data-chip-group={g.key}><h4>组 {index+1} <button type="button" className="btn small danger" onClick={()=>setGroups(gs=>gs.filter(x=>x.key!==g.key))}>删除组</button></h4>
          <WindowControl label={`组 ${index+1}窗口`} value={g} bounds={bounds} onChange={window=>updateGroup(g.key,{window})}
            onUseDefault={g.window?()=>updateGroup(g.key,{window:null}):undefined}/>
          <div>{bonds.map((b,i)=><label key={b.id} style={{marginRight:12}}><input type="checkbox" checked={g.ids.includes(b.id)} onChange={e=>updateGroup(g.key,{ids:e.target.checked?[...g.ids,b.id]:g.ids.filter(id=>id!==b.id)})}/><span style={{color:colors[i%colors.length]}}>■</span> {b.name} {b.code}</label>)}</div>
          {data&&!g.rows.length&&<p>当前组没有可配对的券日。</p>}<div data-reviewed-rows><div className="bo-chip-axis"><span>成交面额（万元）</span><span className="bo-chip-ticks"><span>0</span><span>{(groupMax/2).toLocaleString()}</span><span>{groupMax.toLocaleString()}</span></span></div>{levels.map(level=>{const bin=groupBins[index].find(b=>Math.abs(b.low-level)<binWidth*1e-6);return <div key={level} style={{display:'flex',alignItems:'center',gap:4}}><span style={{width:145,flex:'0 0 145px'}}>{level.toFixed(4)} – {(level+binWidth).toFixed(4)}</span><span style={{display:'flex',width:300,flex:'0 0 300px',height:14}}>{bonds.map((b,i)=>{const amount=bin?.byId[b.id]||0;return <span key={b.id} title={`${b.name}: ${amount} 万元`} style={{width:`${groupMax?100*amount/groupMax:0}%`,background:colors[i%colors.length]}}/>})}</span><span>{(bin?.total||0).toLocaleString()}</span></div>})}</div>
          {data&&<ChipDetails rows={g.rows} members={bonds.filter(b=>g.ids.includes(b.id))} start={g.start} end={g.end} adapter={adapter}/>}
        </section>})}</div>
      </>}
    </>}
  </section></section>;
}
