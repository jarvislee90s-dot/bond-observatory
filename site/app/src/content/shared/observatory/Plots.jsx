import {volumeLaneMax,volumePosition} from './volumeScale.js';
import React,{useLayoutEffect,useMemo,useRef,useState} from 'react';
import {dateAt,finite,time,pickObservation} from './calculation.js';
import {remainingLabel} from './selection.js';
export const WIDTH=960, LEFT=56;
// Above this many points a series switches to the batch dense path; those series get the
// mouse-position picker instead of per-mark titles (DENSE_POINTS and DENSE_POINTS+1 behave
// differently by design, both sides are covered by tests).
export const DENSE_POINTS=1500;
export function dateScale(start,end,width=WIDTH,dates) {
  const a=time(start), b=time(end), span=Math.max(1,dates?dates.length-1:b-a);
  const right=width-20;
  const positions=dates?new Map(dates.map((date,i)=>[date,i])):null;
  return {a,b,span,width,right,dates,has:date=>positions?positions.has(date):time(date)>=a&&time(date)<=b,
    x:date=>LEFT+(positions?positions.get(date):time(date)-a)/span*(right-LEFT),
    at:position=>positions?dates[Math.min(dates.length-1,Math.max(0,Math.round((position-LEFT)/(right-LEFT)*span)))]
      :dateAt(Math.min(b,Math.max(a,Math.round(a+(position-LEFT)/(right-LEFT)*span))))};
}
function Axis({scale,height}) {
  const intervals=Math.max(1,Math.min(5,Math.floor((scale.right-LEFT)/96)));
  return <g>{[...new Set(Array.from({length:intervals+1},(_,i)=>scale.at(LEFT+i*(scale.right-LEFT)/intervals)).filter(Boolean))].map((date,i,dates)=><text key={date}
    x={scale.x(date)} y={height-5} textAnchor={i===0?'start':i===dates.length-1?'end':'middle'}>{date}</text>)}</g>;
}
export function DateGuide({scale,date,height}) {
  return date&&scale.has(date)?<line x1={scale.x(date)} x2={scale.x(date)} y1="0" y2={height-20}
    stroke="var(--chart-guide)" strokeWidth=".8" strokeDasharray="3 4" opacity=".5" pointerEvents="none"/>:null;
}
export function provenanceSummary(refs,label) {
  if(!refs?.length) return '';
  const names=[...new Set(refs.map(ref=>ref?.源||ref?.来源||ref?.source).filter(v=>
    typeof v==='string'&&!/[\\/]|\.json\b/i.test(v)))];
  const provider=names.join(' / ')||(label?.includes('Wind')?'Wind':label?.includes('DM')?'DM':'原始记录');
  return `${provider} · ${refs.length} 条`;
}
function pointSource(point,series) {
  if(point.estimated) return '';
  return point.summaryCount? `成交日中位数 · ${point.summaryCount} 笔汇总` :
    provenanceSummary(point.sourceRefs,series.label);
}
function MarketTooltip({picked,fixedTenorDate,metricName,unit,scale,height}) {
  const ref=useRef(null);
  const {item,s,p,value,statistic}=picked;
  const term=item?.kind==='curve'?`节点期限 ${item.tenor}Y`:item?remainingLabel(item,fixedTenorDate||p.date,p.termPortion):'期限待核';
  const source=pointSource(p,s);
  const detail=[metricName,`${statistic?statistic+' ':''}${value.toFixed(4)} ${unit}`,
    p.provider||s.label,p.estimated?'PCHIP 估算':'原值',p.yieldFlag,source&&`来源 ${source}`,
    p.anchorDates?.length?`锚点 ${p.anchorDates.join(' / ')} · ${p.gapDays} 日`:''].filter(Boolean).join(' · ');
  useLayoutEffect(()=>{
    const node=ref.current, plot=node.parentElement;
    const position=()=>{
      const width=plot.clientWidth;
      const x=picked.x/scale.width*width, y=picked.y/height*plot.clientHeight;
      const left=x+12+node.offsetWidth<=width-4?x+12:x-12-node.offsetWidth;
      const top=y+12+node.offsetHeight<=plot.clientHeight-4?y+12:y-12-node.offsetHeight;
      node.style.left=Math.max(4,left)+'px';
      node.style.top=Math.max(4,top)+'px';
    };
    position();
    const observer=new ResizeObserver(position);
    observer.observe(plot);
    observer.observe(node);
    return ()=>observer.disconnect();
  },[picked,scale.width,height]);
  return <div ref={ref} role="tooltip" className="bo-market-tooltip" data-picked-point>
    <div>{item?.name||s.id} · {item?.code||s.id} · {p.date} · <strong>{term}</strong></div>
    <div>{detail}</div>
  </div>;
}
export function Mark({cx,cy,shape,color,size=3,filled=true,children,...rest}) {
  const style={fill:filled?color:'none',stroke:color,strokeWidth:1,...rest};
  if(shape===1) return <rect x={cx-size} y={cy-size} width={size*2} height={size*2} rx=".5" {...style}>{children}</rect>;
  if(shape===2||shape===3) return <polygon points={shape===2
    ?`${cx},${cy-size*1.3} ${cx-size*1.15},${cy+size} ${cx+size*1.15},${cy+size}`
    :`${cx},${cy-size*1.3} ${cx-size*1.2},${cy} ${cx},${cy+size*1.3} ${cx+size*1.2},${cy}`} {...style}>{children}</polygon>;
  return <circle cx={cx} cy={cy} r={size} {...style}>{children}</circle>;
}
export function MarketPane({series:inputSeries,scale,date,colors,dashes,members,mode,unit,onPin,onPointDate,activeIds,shapes,colorMode,metricName,plotRef,fixedTenorDate}) {
  const series=useMemo(()=>inputSeries.map(item=>({...item,
    points:item.points.filter(point=>scale.has(point.date)),boxes:item.boxes.filter(box=>scale.has(box.date)),
    lines:item.lines.map(line=>line.filter(point=>scale.has(point.date))).filter(line=>line.length),
  })),[inputSeries,scale]);
  const height=420, RIGHT=scale.right;
  const bounds=useMemo(()=>{
    const all=series.flatMap(s=>[...s.points.map(p=>p.value),...s.lines.flatMap(line=>line.map(p=>p.value)),...s.boxes.flatMap(b=>[b.min,b.max,...b.outliers])]);
    let min=all.reduce((a,b)=>Math.min(a,b),Infinity), max=all.reduce((a,b)=>Math.max(a,b),-Infinity);
    if (!all.length) {min=0;max=1;}
    const pad=Math.max((max-min)*.08,Math.abs(max)*.005,.001);
    return {min:min-pad,max:max+pad,count:all.length};
  },[series]);
  const y=value=>height-30-(value-bounds.min)/(bounds.max-bounds.min)*(height-48);
  const objects=useMemo(()=>new Map(members.map(item=>[item.id,item])),[members]);
  // All visible observations, box medians, and interpolated estimates use proximity picking so
  // hovering near a sparse point or curve segment always reveals its tooltip effortlessly.
  const pickables=useMemo(()=>series.flatMap(s=>{
    const item=objects.get(s.id);
    const points=s.points.map(p=>({s,p,item,value:p.value,x:scale.x(p.date),y:y(p.value)}));
    const boxes=mode==='box'?s.boxes.map(b=>({s,p:b,item,value:b.median,statistic:'成交中位数',x:scale.x(b.date),y:y(b.median)})):[];
    const estimates=s.lines.flatMap(line=>line.filter(p=>p.estimated)).map(p=>({s,p,item,value:p.value,x:scale.x(p.date),y:y(p.value)}));
    return [...points,...boxes,...estimates];
  }),[series,scale,objects,bounds,mode]);
  const [hit,setHit]=useState(null);
  const picked=hit?.series===series?hit.point:null;
  const pointDate=picked?.p.date??null;
  useLayoutEffect(()=>{onPointDate?.(pointDate)},[onPointDate,pointDate]);
  const marks=useMemo(()=>{
  const line=points=>points.map((p,i)=>(i?'L':'M')+scale.x(p.date)+' '+y(p.value)).join(' ');
  const denseMarks=(points,shape)=>{
    const glyph=['h.01','m-2.2 -2.2h4.4v4.4h-4.4Z','m0 -2.86l-2.53 5.06h5.06Z',
      'm0 -2.86l-2.64 2.86 2.64 2.86 2.64-2.86Z'][shape];
    return points.map(p=>`M${scale.x(p.date).toFixed(2)} ${y(p.value).toFixed(2)}${glyph}`).join('');
  };
  const hover=(s,p,value=p.value,statistic)=>event=>{
    event.stopPropagation();
    setHit(previous=>previous?.series===series&&previous.point?.s===s&&previous.point.p===p&&
      previous.point.value===value&&previous.point.statistic===statistic?previous:
      {series,point:{s,p,item:objects.get(s.id),value,statistic,x:scale.x(p.date),y:y(value)}});
  };
  return <>
    {Array.from({length:5},(_,i)=>{
      const value=bounds.min+i*(bounds.max-bounds.min)/4, yy=y(value);
      return <g key={i}><line x1={LEFT} x2={RIGHT} y1={yy} y2={yy} className="bo-gridline"/><text x={LEFT-7} y={yy+4} textAnchor="end">{value.toFixed(2)}</text></g>;
    })}
    {series.map(s=>{
      const color=colors.get(s.id), issuer=objects.get(s.id)?.issuer||'基准曲线', dash=dashes.get(issuer);
      const dimmed=activeIds&&!activeIds.has(s.id), shape=shapes?.get(colorMode==='issuer'?s.id:issuer)??0;
      return <g key={s.key} data-issuer={issuer} data-bond-id={s.id} className={dimmed?'bo-dim':undefined}>
        {s.lines.map((points,i)=>points[0]?.sourceSwitch?
          <path key={i} data-price-mark data-source-switch d={line(points)} stroke={color} strokeWidth="2.4" strokeDasharray="2 3" fill="none" pointerEvents="stroke"><title>来源切换 · {points[0].provider} → {points.at(-1).provider}</title></path>:
          <path key={i} data-price-mark d={line(points)} stroke={color} strokeWidth="1.8" strokeDasharray={s.kind==='valuation'?'6 3':points.some(p=>p.reference)?'3 3':dash} fill="none" pointerEvents="none"/>)}
        {s.points.length>DENSE_POINTS?
          // 批量密集路径与非交互装饰线不接收指针事件：稀疏成交/估值等单点标记保持可直接命中，
          // 未命中单点时由 SVG 根节点的邻近拾取兜底。
          <path data-price-mark data-dense-count={s.points.length} d={denseMarks(s.points,colorMode==='issuer'?shape:0)} stroke={color} strokeWidth={shape&&colorMode==='issuer'?1:3} strokeLinecap="round" fill={shape&&colorMode==='issuer'?color:'none'} pointerEvents="none"/>:
          s.points.map((p,i)=><Mark key={i} data-price-mark data-issuer={issuer} data-kind={s.kind} data-date={p.date} data-value={p.value}
            onMouseMove={hover(s,p)} cx={scale.x(p.date)} cy={y(p.value)} shape={shape}
            size={s.kind==='trade'?2.2:1.8} color={color}/>)}
        {mode==='box'&&s.boxes.map(b=><g key={b.date} data-price-mark data-box-date={b.date} stroke={color} onMouseMove={hover(s,b,b.median,'成交中位数')}><line x1={scale.x(b.date)} x2={scale.x(b.date)} y1={y(b.min)} y2={y(b.max)}/>
          <rect x={scale.x(b.date)-4} y={y(b.q3)} width="8" height={Math.max(1,y(b.q1)-y(b.q3))} fill={color} fillOpacity=".25"/>
          <line x1={scale.x(b.date)-4} x2={scale.x(b.date)+4} y1={y(b.median)} y2={y(b.median)}/>
          {colorMode==='issuer'&&<Mark data-box-median cx={scale.x(b.date)} cy={y(b.median)} shape={shape} size={2.5} color={color} onMouseMove={hover(s,b,b.median,'成交中位数')}/>}
          {b.outliers.map((value,i)=><Mark key={i} data-box-outlier cx={scale.x(b.date)} cy={y(value)} shape={colorMode==='issuer'?shape:0} size={2.5} color={color} filled={false} pointerEvents="all" onMouseMove={hover(s,b,value,'离群值')}/>)}
        </g>)}
      </g>;
    })}
    {!bounds.count&&<text x={(LEFT+RIGHT)/2} y={height/2} textAnchor="middle">当前范围没有可显示的行情</text>}
  </>;
  },[series,scale,colors,dashes,objects,mode,activeIds,shapes,colorMode,bounds]);
  const locate=e=>{
    const box=e.currentTarget.getBoundingClientRect();
    return {vx:(e.clientX-box.left)/box.width*scale.width, vy:(e.clientY-box.top)/box.height*height};
  };
  return <div className="bo-market-plot"><svg ref={plotRef} data-observatory-plot="market" viewBox={'0 0 '+scale.width+' '+height} width="100%" height={height} preserveAspectRatio="none" role="img" aria-label={'行情 · '+unit}
    onClick={e=>{const box=e.currentTarget.getBoundingClientRect(); const x=(e.clientX-box.left)/box.width*scale.width; if(x>=LEFT&&x<=RIGHT) onPin(scale.at(x));}}
    onMouseMove={e=>{
      const {vx,vy}=locate(e);
      const point=pickObservation(pickables,vx,vy,18);
      setHit(previous=>previous?.series===series&&previous.point===point?previous:{series,point});
    }}
    onMouseLeave={()=>setHit(null)}>
    {marks}
    {pointDate&&pointDate!==date&&<DateGuide scale={scale} date={pointDate} height={height}/>}
    <DateGuide scale={scale} date={date} height={height}/><Axis scale={scale} height={height}/>
  </svg>{picked&&<MarketTooltip picked={picked} fixedTenorDate={fixedTenorDate} metricName={metricName} unit={unit} scale={scale} height={height}/>}</div>;
}
export function formatVolume(value,unit) {
  if(!finite(value)) return '缺失';
  const digits=unit==='万元'?0:unit==='亿元'?2:4;
  return value.toLocaleString('zh-CN',{minimumFractionDigits:unit==='亿元'?2:0,maximumFractionDigits:digits});
}
function VolumeTooltip({lane,row,unit,scale,height,ma5,ma10,leftPx,topPx,cardWidth,cardHeight}) {
  const ref=useRef(null);
  useLayoutEffect(()=>{
    const node=ref.current;
    if(!node) return;
    const x=leftPx, y=topPx;
    const left=x+12+node.offsetWidth<=cardWidth-4?x+12:Math.max(4,x-12-node.offsetWidth);
    const top=y+10+node.offsetHeight<=cardHeight-4?y+10:Math.max(4,y-10-node.offsetHeight);
    node.style.left=left+'px';
    node.style.top=top+'px';
  },[leftPx,topPx,cardWidth,cardHeight,row,lane]);
  return <div ref={ref} role="tooltip" className="bo-volume-tooltip" data-volume-tooltip>
    <div><strong>{row.date}</strong> · {lane.label}</div>
    <span>{finite(row.value)?`${formatVolume(row.value,unit)} ${unit}`:row.parts?.[0]?.reason||'缺当日数据'}</span>
    {ma5&&finite(row.ma5)&&<span>MA5：{formatVolume(row.ma5,unit)} {unit}</span>}
    {ma10&&finite(row.ma10)&&<span>MA10：{formatVolume(row.ma10,unit)} {unit}</span>}
    {row.start&&<small>{row.start} 至 {row.end} · {row.tradingDays} 个交易日{row.truncated?' · 边界截短':''}{row.partial?' · 部分覆盖':''}</small>}
    {lane.stacked&&row.parts?.length>0&&row.parts.map(p=><span key={p.id}><small>{p.name||p.id}：{finite(p.value)?`${formatVolume(p.value,unit)} ${unit}`:p.reason||'缺失'}</small></span>)}
  </div>;
}
export function VolumePane({lanes,scale,colors,onHover,onPin,onLeave,onScroll,unit,scrollRef,onMove,onReorder,ma5,ma10}) {
  const RIGHT=scale.right;
  const [volTip,setVolTip]=useState(null);
  return <div className="bo-volume-scroll" ref={scrollRef} onScroll={onScroll} onMouseLeave={()=>{setVolTip(null);onLeave();}}>
    {!lanes.length&&<p className="bo-empty">当前选择没有适用的量能序列。</p>}
    {lanes.map((lane,index)=>{
      const height=96;
      const laneMax=volumeLaneMax(lane.rows,{ma5,ma10});
      const y=value=>height-22-volumePosition(value,laneMax)*(height-39), base=y(0);
      const barWidth=Math.max(.6,Math.min(16,(RIGHT-LEFT)/scale.span*.78));
      const rowByDate=new Map(lane.rows.map(r=>[r.date,r]));
      const locate=e=>{
        const box=e.currentTarget.getBoundingClientRect();
        const x=(e.clientX-box.left)/box.width*scale.width;
        return x>=LEFT&&x<=RIGHT ? scale.at(x):null;
      };
      const handleMove=e=>{
        const day=locate(e);
        onHover(day);
        const cardBox=e.currentTarget.parentElement?.getBoundingClientRect();
        const row=day?rowByDate.get(day):null;
        if(row&&cardBox){
          setVolTip({laneId:lane.id,row,leftPx:e.clientX-cardBox.left,topPx:e.clientY-cardBox.top,cardWidth:cardBox.width,cardHeight:cardBox.height});
        } else {
          setVolTip(previous=>previous?.laneId===lane.id?null:previous);
        }
      };
      const activeTip=volTip?.laneId===lane.id?volTip:null;
      return <div className="bo-volume-card" key={lane.id} style={lane.stacked?undefined:{borderColor:colors.get(lane.id)}} onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();onReorder(e.dataTransfer.getData('text/plain'),lane.id)}}>
      <div className="bo-volume-heading">
        <button type="button" draggable title="拖动排序" aria-label={lane.label+'拖拽排序'} onDragStart={e=>e.dataTransfer.setData('text/plain',lane.id)}>⋮⋮ 拖动</button>
        {[[0,'置顶','⇈'],[index-1,'上移','↑'],[index+1,'下移','↓'],[lanes.length-1,'置底','⇊']].map(([to,label,symbol])=>
          <button key={label} type="button" title={label} aria-label={lane.label+label} disabled={to<0||to>=lanes.length||to===index} onClick={()=>onMove(lane.id,to)}>{symbol}</button>)}
        <strong>{lane.label} · {unit}</strong>
        {lane.stacked&&lane.members.map(member=><span className="bo-volume-member" key={member.id} style={{borderColor:colors.get(member.id)}}>{member.name} · {member.id}</span>)}
      </div><svg data-observatory-plot="volume" viewBox={'0 0 '+scale.width+' '+height} width="100%" height={height}
        preserveAspectRatio="none" role="img" aria-label={lane.label+' · '+unit}
        onMouseMove={handleMove} onMouseLeave={()=>{setVolTip(null);onLeave();}} onClick={()=>onPin(null)}>
        <line x1={LEFT} x2={RIGHT} y1={base} y2={base} className="bo-gridline"/>
        <text x={LEFT-5} y={y(laneMax)+4} textAnchor="end">{laneMax>0?(formatVolume(laneMax,unit)==='0'?laneMax.toPrecision(2):formatVolume(laneMax,unit)):'0'}</text>
        {lane.rows.map(row=>{
          if (!finite(row.value)) return null;
          let total=0;
          return row.parts.map((part,i)=>{
            if(!finite(part.value)) return null;
            const previous=total; total+=part.value;
            return <rect key={row.date+'-'+i} x={scale.x(row.date)-barWidth/2} y={part.value===0?base-1:y(total)} width={barWidth}
              height={part.value===0?1:Math.max(.5,y(previous)-y(total))} fill={colors.get(part.id)||'var(--chart-1)'}
              tabIndex={0} role="button" aria-label={lane.label+' '+row.date+' '+formatVolume(row.value,unit)+' '+unit} onFocus={()=>onHover(row.date)} onBlur={onLeave} onKeyDown={event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();onPin(row.date)}}} onClick={event=>{event.stopPropagation();onPin(row.date)}}><title>{row.start?`${row.start} 至 ${row.end} · 绘图日 ${row.date} · ${row.tradingDays} 个交易日${part.validDays!=null?` · 有效 ${part.validDays}/${part.totalDays} 天`:''}${row.truncated?' · 边界截短':''}${row.partial?' · 部分覆盖':''}`:row.date}</title></rect>;
          });
        })}
        {['ma5','ma10'].map((field,i)=>{
          let active=false;
          const d=lane.rows.map(row=>{
            if(!finite(row[field])) {active=false;return '';}
            const cmd=active?'L':'M';active=true;
            return cmd+scale.x(row.date)+' '+y(row[field]);
          }).join(' ');
          if(!d.trim()) return null;
          return <g key={field}>
            <path d={d} fill="none" stroke={i?'var(--chart-2)':'var(--chart-1)'} strokeWidth="1.4"/>
            <path d={d} fill="none" stroke="transparent" strokeWidth="8" onClick={event=>{
              const plot=event.currentTarget.ownerSVGElement;
              const box=plot.getBoundingClientRect();
              const day=scale.at((event.clientX-box.left)/box.width*scale.width);
              if(lane.rows.some(row=>row.date===day&&finite(row[field]))) {
                event.stopPropagation();onPin(day);
              }
            }}/>
          </g>;
        })}
        {!lane.rows.some(row=>finite(row.value))&&<text x={(LEFT+RIGHT)/2} y="46" textAnchor="middle">{lane.metric==='relative'?'当前范围基期不足或缺当日成交面额':lane.metric==='face'?'区间成交面额无覆盖':'当前范围缺当日成交面额或缺存量'}</text>}
        <Axis scale={scale} height={height}/>
      </svg>{activeTip&&<VolumeTooltip lane={lane} row={activeTip.row} unit={unit} scale={scale} height={height} ma5={ma5} ma10={ma10} leftPx={activeTip.leftPx} topPx={activeTip.topPx} cardWidth={activeTip.cardWidth} cardHeight={activeTip.cardHeight}/>}</div>;
    })}
  </div>;
}
