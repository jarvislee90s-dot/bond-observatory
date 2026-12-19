import React,{useCallback,useEffect,useLayoutEffect,useMemo,useRef,useState} from 'react';
import {ObservatoryFrame,SourceDrawer} from '../../../components/ObservatoryFrame.jsx';
import CoverageBanner from '../../../components/CoverageBanner.jsx';
import {Legend} from './Basket.jsx';
import {legendGroupMembers} from './legendGroups.js';
import {parseDateInput} from './workspaceState.js';
import {ObservationRange} from './ObservationRange.jsx';
import {chartDates} from './tradingAxis.js';
import {dateScale,MarketPane,VolumePane} from './Plots.jsx';
import {Readout} from './Readout.jsx';
import ComparePanel from './ComparePanel.jsx';
import {PaginatedTradeDetails} from './TradeDetails.jsx';
import {marketSeries,priceReadout,priceUnit,rulerAuditRows,volumeLanes,periodVolumeLanes,volumeUnit} from './viewModel.js';
import {serializeSvgWithComputedTheme} from './svgExport.js';
import {volumePeriods} from './volumePeriods.js';
import './observatory.css';

const EMPTY={observations:[],quantities:[],calendar:{},curveNodes:[],sourceRows:[]};
const palette=Array.from({length:8},(_,index)=>`var(--chart-${index+1})`);
const dashes=['','6 2','2 2','7 2 2 2'];
const solidDashes=new Map();
const colorAt=index=>palette[index%palette.length];
const metricLabels={price:'净价',yield:'收益率',spread:'共同基准利差'};

function Check({label,checked,onChange}) {
  return <label><input type="checkbox" checked={checked} onChange={e=>onChange(e.target.checked)}/> {label}</label>;
}
function Select({label,value,onChange,options,aria}) {
  return <label>{label}<select aria-label={aria} value={value} onChange={e=>onChange(e.target.value)}>
    {options.map(([key,label])=><option key={key} value={key}>{label}</option>)}
  </select></label>;
}
function download(blob,name) {
  const url=URL.createObjectURL(blob);
  const link=document.createElement('a');
  link.href=url;link.download=name;link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function exportRows(rows) {
  const fields=[...new Set(rows.flatMap(Object.keys))];
  const cell=value=>{
    const safe=typeof value==='string'&&/^[=+@\-\t\r]/.test(value)?"'"+value:String(value??'');
    return '"'+safe.replaceAll('"','""')+'"';
  };
  const csv=[fields.map(cell).join(','),...rows.map(row=>fields.map(field=>cell(row[field])).join(','))].join('\r\n');
  download(new Blob(['\ufeff',csv],{type:'text/csv;charset=utf-8'}),'交易观察.csv');
}
function exportPlots(node,guide) {
  const original=[...node.querySelectorAll('[data-observatory-plot]')];
  const root=document.createElementNS('http://www.w3.org/2000/svg','svg');
  root.setAttribute('xmlns','http://www.w3.org/2000/svg');
  const width=original[0]?.getAttribute('viewBox').split(' ')[2]||'960';
  root.setAttribute('width',width);
  let y=0;
  for(const originalPlot of original) {
    const plot=originalPlot.cloneNode(true);
    const height=Number(plot.getAttribute('height'));
    plot.setAttribute('width',width);plot.setAttribute('y',String(y));
    // The live volume-date guide is a page-level overlay, so it must be composed back into every
    // exported pane. All panes share one date scale, so the same viewBox x marks the locked date.
    if(guide&&Number.isFinite(guide.x)) {
      const marker=document.createElementNS('http://www.w3.org/2000/svg','line');
      marker.setAttribute('x1',guide.x);marker.setAttribute('x2',guide.x);
      marker.setAttribute('y1','0');marker.setAttribute('y2',height-20);
      marker.setAttribute('stroke','var(--chart-guide)');marker.setAttribute('stroke-width','.8');
      marker.setAttribute('stroke-dasharray','3 4');marker.setAttribute('opacity','.5');
      marker.setAttribute('pointer-events','none');
      plot.appendChild(marker);
    }
    plot.querySelectorAll('text').forEach(text=>text.setAttribute('font-size','12'));
    root.appendChild(plot);y+=height;
  }
  root.setAttribute('height',String(y));
  root.style.position='fixed';root.style.left='-10000px';root.style.top='0';
  document.body.appendChild(root);
  const serialized=serializeSvgWithComputedTheme(root);root.remove();
  download(new Blob([serialized],{type:'image/svg+xml'}),'信用事件行情.svg');
}
export default function Observatory({adapter,meta,selectedMap,shared,active,onRange,onUseDefault,onToggle,defaultStart,onSelectionItems,dataRevision=0,marketRange=null,stateRef,restoreSignal,onStateChange}){
  const {ids,hidden,start,end}=shared;
  const defaultFamily=meta.curveFamilies[0]||'';
  const defaultMarket=()=>({metric:'yield',mode:'median',period:'day',showValues:true,showTrades:true,interpolate:false,maxGap:30,family:defaultFamily});
  const defaultVolume=()=>({metric:'face',stacked:true,faceUnit:'万元',ma5:false,ma10:false,window:20,baselineMode:'strict'});
  // Data bounds drive the default window; the published calendar is the wider selectable
  // envelope so NO_TRADE-only days outside the DM valuation span can still be inspected.
  const {first,last}=meta.observationBounds?.first?meta.observationBounds:meta.calendarBounds;
  const selectableBounds=meta.calendarBounds?.first?meta.calendarBounds:{first,last};
  const [tenorDate,setTenorDate]=useState(start),[tenorDraft,setTenorDraft]=useState(start),[tenorError,setTenorError]=useState('');
  const [tenorBasis,setTenorBasis]=useState('fixed');
  const [priceHoverDate,setPriceHoverDate]=useState(null);
  const prevStartRef=useRef(start);
  useEffect(()=>{
    if(prevStartRef.current===start)return;
    prevStartRef.current=start;
    setTenorDate(start);setTenorDraft(start);setTenorError('');
  },[start]);
  const resetTenor=value=>{setTenorDate(value);setTenorDraft(value);setTenorError('')};
  const applyTenor=()=>{const value=parseDateInput(tenorDraft);if(value)resetTenor(value);else setTenorError('请输入有效日期，格式为 YYYY-MM-DD 或 YYYYMMDD。')};
  const [hover,setHover]=useState(null),[pin,setPin]=useState(null);
  const [pricePinDate,setPricePinDate]=useState(null);
  const [market,setMarket]=useState(defaultMarket);
  const [detailOpen,setDetailOpen]=useState(false);
  const [sourceStatus,setSourceStatus]=useState('');
  const [sourceDrawer,setSourceDrawer]=useState({open:false,rows:[]});
  const sourceRequest=useRef(null);
  const [colorMode,setColorMode]=useState('bond'),[hoverBond,setHoverBond]=useState(null),[focusedBond,setFocusedBond]=useState(null);
  const [legendMode,setLegendMode]=useState('issuer'),[legendDefinitions,setLegendDefinitions]=useState([]);
  const [hoverIssuer,setHoverIssuer]=useState(null),[lockedIssuer,setLockedIssuer]=useState(null);
  const toggleIssuer=issuer=>setLockedIssuer(prev=>prev===issuer?null:issuer);
  const [volumeOrder,setVolumeOrder]=useState({bond:[],issuer:[]});
  const [volumeOpen,setVolumeOpen]=useState(true);
  const [volume,setVolume]=useState(defaultVolume);
  const [periodDraft,setPeriodDraft]=useState({anchor:end,period:'1'});
  const [periodApplied,setPeriodApplied]=useState(null);
  const [periodError,setPeriodError]=useState('');
  const [periodData,setPeriodData]=useState({key:'',data:EMPTY,error:''});
  const compareStateRef=useRef(null);
  const [compareRestoreSignal,setCompareRestoreSignal]=useState(null);
  const lastRestoreKeyRef=useRef(null);
  const skipNextPinResetRef=useRef(false);
  const prevSelectedRangeRef=useRef({selected:'',start,end});
  const justRestoredRef=useRef(false);
  const snapshotJsonRef=useRef('');
  if(stateRef){
    stateRef.current={
      marketRange:marketRange?{...marketRange}:null,
      tenorBasis,
      tenorDate,
      market:{
        metric:market.metric,
        mode:market.mode,
        period:market.period,
        showValues:market.showValues,
        showTrades:market.showTrades,
        interpolate:market.interpolate,
        maxGap:market.maxGap,
        family:market.family,
      },
      colorMode,
      legendMode,
      legendDefinitions:Array.isArray(legendDefinitions)?legendDefinitions.map(d=>({...d})):[],
      volumeOpen,
      volume:{
        metric:volume.metric,
        stacked:volume.stacked,
        faceUnit:volume.faceUnit,
        ma5:volume.ma5,
        ma10:volume.ma10,
        window:volume.window,
        baselineMode:volume.baselineMode,
      },
      volumeOrder:{
        bond:[...(volumeOrder.bond||[])],
        issuer:[...(volumeOrder.issuer||[])],
      },
      periodApplied:periodApplied?{...periodApplied}:null,
      pricePinDate,
      pin,
      get compare(){return compareStateRef.current??null;},
    };
  }
  useEffect(()=>{if(!periodApplied)setPeriodDraft(prev=>({...prev,anchor:end}))},[end,periodApplied]);
  const applyPeriod=()=>{
    const anchor=parseDateInput(periodDraft.anchor), n=Number(periodDraft.period);
    if(!/^[+-]?\d+$/.test(periodDraft.period.trim())||!anchor||anchor<first||anchor>last||!Number.isInteger(n)||n===0||Math.abs(n)>365) {setPeriodError('请输入发布范围内的有效日期和绝对值为 1–365 的整数周期。');return;}
    setPeriodError('');setPeriodApplied({anchor,period:n});
  };
  const resetPeriod=()=>{setPeriodApplied(null);setPeriodDraft({anchor:end,period:'1'});setPeriodError('');setPeriodData({key:'',data:EMPTY,error:''})};
  const [result,setResult]=useState({key:'',source:null,data:EMPTY,loading:false,error:''});
  // Retry reruns the load effect for the current key without changing basket or range inputs.
  // without touching basket/range/family inputs, so a failed selection is recoverable in place.
  const [retryToken,setRetryToken]=useState(0);
  const [width,setWidth]=useState(960);
  const plotRef=useRef(null), marketRef=useRef(null), colors=useRef(new Map()), issuerDashes=useRef(new Map()), issuerShapes=useRef(new Map()), issuerColors=useRef(new Map());
  const marketPlotRef=useRef(null), volumeScrollRef=useRef(null);
  const bondShapes=useRef(new Map()), bondShapeCounts=useRef(new Map());
  const [guideBox,setGuideBox]=useState(null);
  const members=useMemo(()=>ids.map(id=>selectedMap.get(id)).filter(Boolean),[ids,selectedMap]);
  for(const item of members) {
    if(!colors.current.has(item.id)) colors.current.set(item.id,colorAt(colors.current.size));
    const issuer=item.issuer||'基准曲线';
    if(item.issuer&&!issuerColors.current.has(issuer)) issuerColors.current.set(issuer,colorAt(issuerColors.current.size));
    if(!bondShapes.current.has(item.id)){
      const index=bondShapeCounts.current.get(issuer)||0;
      bondShapes.current.set(item.id,index%4);
      bondShapeCounts.current.set(issuer,index+1);
    }
    if(!issuerDashes.current.has(issuer)) issuerDashes.current.set(issuer,dashes[issuerDashes.current.size%dashes.length]);
    if(!issuerShapes.current.has(issuer)) issuerShapes.current.set(issuer,issuerShapes.current.size%4);
  }
  useEffect(()=>{
    const issuer=[...new Set(members.filter(item=>item.kind!=='curve').map(item=>item.issuer))];
    const reconcile=(order,all)=>[...order.filter(id=>all.includes(id)),...all.filter(id=>!order.includes(id))];
    setVolumeOrder(prev=>({bond:reconcile(prev.bond,ids),issuer:reconcile(prev.issuer,issuer)}));
  },[ids,members]);
  const visible=useMemo(()=>members.filter(item=>!hidden.has(item.id)),[members,hidden]);
  const issuers=useMemo(()=>[...new Set(members.filter(x=>x.kind!=='curve').map(x=>x.issuer).filter(Boolean))].sort((a,b)=>a.localeCompare(b,'zh-CN')),[members]);
  const legendCards=useMemo(()=>{
    const bonds=visible.filter(x=>x.kind!=='curve'),curves=visible.filter(x=>x.kind==='curve');
    if(legendMode==='issuer') {
      const groups=new Map();
      for(const item of bonds) {const key=item.issuer||'发行人待核';if(!groups.has(key))groups.set(key,[]);groups.get(key).push(item)}
      return [...groups].map(([name,items])=>({id:'issuer:'+name,name,items})).concat(curves.length?[{id:'curves',name:'基准曲线',items:curves}]:[]);
    }
    const groups=legendGroupMembers(bonds,legendDefinitions,tenorDate).map(g=>({id:g.id,name:g.name||'未命名',items:g.members}));
    const used=new Set(groups.flatMap(g=>g.items.map(item=>item.id)));
    const ungrouped=bonds.filter(item=>!used.has(item.id));
    if(ungrouped.length)groups.push({id:'ungrouped',name:'未分组',items:ungrouped});
    if(curves.length)groups.push({id:'curves',name:'基准曲线',items:curves});
    return groups;
  },[visible,legendMode,legendDefinitions,tenorDate]);
  const validGroups=useMemo(()=>new Set(legendCards.filter(g=>g.items.length).map(g=>g.id)),[legendCards]);
  useEffect(()=>{setHoverIssuer(prev=>prev&&validGroups.has(prev)?prev:null);setLockedIssuer(prev=>prev&&validGroups.has(prev)?prev:null)},[validGroups]);
  const activeGroup=(hoverIssuer&&validGroups.has(hoverIssuer)?hoverIssuer:null)??(lockedIssuer&&validGroups.has(lockedIssuer)?lockedIssuer:null);
  const highlightedBond=hoverBond??focusedBond;
  const activeIds=useMemo(()=>{
    if(highlightedBond&&visible.some(item=>item.id===highlightedBond)) return new Set([highlightedBond]);
    return activeGroup?new Set(legendCards.find(g=>g.id===activeGroup)?.items.map(item=>item.id)||[]):null;
  },[activeGroup,legendCards,highlightedBond,visible]);
  const marketColors=useMemo(()=>new Map(members.map(item=>[item.id,
    colorMode==='issuer'&&item.kind!=='curve'?(issuerColors.current.get(item.issuer)??colors.current.get(item.id)):colors.current.get(item.id)])),[members,colorMode]);
  const marketShapes=colorMode==='issuer'?bondShapes.current:issuerShapes.current;
  const marketDashes=colorMode==='issuer'?solidDashes:issuerDashes.current;
  const requestedIds=visible.map(item=>item.id);
  const selected=requestedIds.join('|');
  useEffect(()=>{
    if(!restoreSignal||restoreSignal.key==null||restoreSignal.key===lastRestoreKeyRef.current)return;
    lastRestoreKeyRef.current=restoreSignal.key;
    justRestoredRef.current=true;
    const value=restoreSignal.value;
    if(value&&typeof value==='object'){
      setTenorBasis(value.tenorBasis==='dynamic'?'dynamic':'fixed');
      if(typeof value.tenorDate==='string'&&value.tenorDate){
        setTenorDate(value.tenorDate);
        setTenorDraft(value.tenorDate);
        setTenorError('');
      }else{
        setTenorDate(start);
        setTenorDraft(start);
        setTenorError('');
      }
      const nextMarket=defaultMarket();
      if(value.market&&typeof value.market==='object'){
        const m=value.market;
        if(['price','yield','spread'].includes(m.metric))nextMarket.metric=m.metric;
        if(['scatter','box','median'].includes(m.mode))nextMarket.mode=m.mode;
        if(['day','week','month'].includes(m.period))nextMarket.period=m.period;
        if(typeof m.showValues==='boolean')nextMarket.showValues=m.showValues;
        if(typeof m.showTrades==='boolean')nextMarket.showTrades=m.showTrades;
        if(typeof m.interpolate==='boolean')nextMarket.interpolate=m.interpolate;
        if(Number.isFinite(Number(m.maxGap))&&Number(m.maxGap)>=1)nextMarket.maxGap=Math.min(250,Math.max(1,Math.trunc(Number(m.maxGap))));
        if(typeof m.family==='string'&&m.family)nextMarket.family=m.family;
      }
      setMarket(nextMarket);
      setColorMode(value.colorMode==='issuer'?'issuer':'bond');
      setLegendMode(value.legendMode==='custom'?'custom':'issuer');
      setLegendDefinitions(Array.isArray(value.legendDefinitions)?value.legendDefinitions.map(d=>({...d})):[]);
      setVolumeOpen(typeof value.volumeOpen==='boolean'?value.volumeOpen:true);
      const nextVolume=defaultVolume();
      if(value.volume&&typeof value.volume==='object'){
        const v=value.volume;
        if(['turnover','face','relative'].includes(v.metric))nextVolume.metric=v.metric;
        if(typeof v.stacked==='boolean')nextVolume.stacked=v.stacked;
        if(v.faceUnit==='亿元'||v.faceUnit==='万元')nextVolume.faceUnit=v.faceUnit;
        if(typeof v.ma5==='boolean')nextVolume.ma5=v.ma5;
        if(typeof v.ma10==='boolean')nextVolume.ma10=v.ma10;
        if(Number.isFinite(Number(v.window))&&Number(v.window)>=1)nextVolume.window=Math.min(60,Math.max(1,Math.trunc(Number(v.window))));
        if(v.baselineMode==='valid'||v.baselineMode==='strict')nextVolume.baselineMode=v.baselineMode;
      }
      setVolume(nextVolume);
      setVolumeOrder({
        bond:Array.isArray(value.volumeOrder?.bond)?[...value.volumeOrder.bond]:[],
        issuer:Array.isArray(value.volumeOrder?.issuer)?[...value.volumeOrder.issuer]:[],
      });
      if(value.periodApplied&&typeof value.periodApplied==='object'&&value.periodApplied.anchor&&Number.isInteger(Number(value.periodApplied.period))){
        const pa={anchor:String(value.periodApplied.anchor),period:Number(value.periodApplied.period)};
        setPeriodApplied(pa);
        setPeriodDraft({anchor:pa.anchor,period:String(pa.period)});
        setPeriodError('');
      }else{
        setPeriodApplied(null);
        setPeriodDraft({anchor:end,period:'1'});
        setPeriodError('');
      }
      setPricePinDate(typeof value.pricePinDate==='string'?value.pricePinDate:null);
      const nextPin=typeof value.pin==='string'&&value.pin?value.pin:null;
      if(nextPin){
        const prevRange=prevSelectedRangeRef.current;
        if(prevRange.selected!==selected||prevRange.start!==start||prevRange.end!==end){
          skipNextPinResetRef.current=true;
        }
      }
      setPin(nextPin);
      setHover(null);
      setCompareRestoreSignal({key:restoreSignal.key,value:value.compare??null});
    }else{
      setTenorBasis('fixed');
      setTenorDate(start);
      setTenorDraft(start);
      setTenorError('');
      setMarket(defaultMarket());
      setColorMode('bond');
      setLegendMode('issuer');
      setLegendDefinitions([]);
      setVolumeOpen(true);
      setVolume(defaultVolume());
      setVolumeOrder({bond:[],issuer:[]});
      setPeriodApplied(null);
      setPeriodDraft({anchor:end,period:'1'});
      setPeriodError('');
      setPricePinDate(null);
      setPin(null);
      setHover(null);
      setCompareRestoreSignal({key:restoreSignal.key,value:null});
    }
  },[restoreSignal,start,end,defaultFamily,selected]);
  // A window is valid when ordered and inside the published calendar, not merely inside the
  // DM valuation span: an explicitly applied NO_TRADE-only window must still load.
  const rangeValid=Boolean(start&&end&&start<=end&&start>=selectableBounds.first&&end<=selectableBounds.last);
  const periodIds=visible.filter(item=>item.kind!=='curve').map(item=>item.id);
  const periodSelected=periodIds.join('|');
  const periodKey=JSON.stringify([periodSelected,first,last,start,end,dataRevision]);
  useEffect(()=>{
    if(!active||!periodApplied||volume.metric==='relative'||!periodIds.length)return;
    let live=true; const controller=new AbortController();
    setPeriodData({key:'',data:EMPTY,error:''});
    adapter.getSelection({ids:periodIds,start:first,end:last,warmupDays:0,details:false,signal:controller.signal}).then(data=>{if(live)setPeriodData({key:periodKey,data:{...data,quantities:(data.quantities||[]).filter(row=>row.date>=start&&row.date<=end)},error:''})}).catch(()=>{if(live)setPeriodData({key:periodKey,data:EMPTY,error:'周期量能读取失败，请重新应用重试。'})});
    return ()=>{live=false;controller.abort()};
  },[adapter,active,periodKey,periodApplied,volume.metric]);
  const benchmark=market.metric==='spread'?market.family||undefined:undefined;
  const details=market.showTrades&&(market.mode!=='median'||market.metric==='spread');
  const baseKey=JSON.stringify([selected,start,end,market.maxGap,volume.window,rangeValid,details,dataRevision]);
  const key=JSON.stringify([baseKey,benchmark]);
  useEffect(()=>{
    setSourceStatus('');
    return ()=>sourceRequest.current?.abort();
  },[adapter,key,active]);
  const loadedRef=useRef(null);
  useEffect(()=>{
    const prev=prevSelectedRangeRef.current;
    const changed=prev.selected!==selected||prev.start!==start||prev.end!==end;
    prevSelectedRangeRef.current={selected,start,end};
    if(!changed)return;
    if(skipNextPinResetRef.current){skipNextPinResetRef.current=false;return;}
    setHover(null);setPin(null);
  },[selected,start,end]);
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
  },[tenorBasis,tenorDate,market,colorMode,legendMode,legendDefinitions,volumeOpen,volume,volumeOrder,periodApplied,pricePinDate,pin,marketRange,onStateChange,stateRef]);
  useEffect(()=>{setPricePinDate(d=>d&&(d<start||d>end)?null:d)},[start,end]);
  useEffect(()=>{
    if(!active) return;
    const loaded=loadedRef.current;
    if(loaded&&loaded.adapter===adapter&&loaded.baseKey===baseKey&&loaded.family===benchmark&&loaded.complete&&!result.loading&&!result.error) return;
    // Only the persistent 共同基准 moved (switching it in yield mode must not move any mark):
    // refresh quietly — no loading skeleton, previous data kept — even when a previous family swap
    // is still in flight (rapid back-and-forth must not flash the skeleton either). Spread marks
    // DEPEND on the family curve, so a spread-mode family switch must stay atomic: full loading
    // state, never a half-mixed display that would read in-flight as missing.
    const quiet=!!(loaded&&loaded.adapter===adapter&&loaded.baseKey===baseKey&&market.metric!=='spread'&&!result.error&&result.data&&result.data!==EMPTY);
    loadedRef.current={baseKey,family:benchmark,adapter,complete:false};
    let live=true;
    const controller=new AbortController();
    if(!rangeValid||!requestedIds.length) {
      setResult({key,source:adapter,family:benchmark,data:EMPTY,loading:false,error:''});
      return ()=>controller.abort();
    }
    // result.family records the family the served data belongs to (quiet keeps the previous
    // family until the swap lands), mirroring the result.source gating pattern.
    setResult(prev=>({key,source:adapter,family:quiet?prev.family:benchmark,data:quiet?prev.data:EMPTY,loading:!quiet,error:''}));
    adapter.getSelection({ids:requestedIds,start,end,warmupDays:Math.max(120,volume.window*3,market.maxGap*2),family:benchmark,details,signal:controller.signal}).then(data=>{
      if(live){
        loadedRef.current.complete=true;
        setResult({key,source:adapter,family:benchmark,data,loading:false,error:''});
        // Publish the richer rows so legend/期限 evidence (term portions and refreshed
        // post-exercise balances) reflects the served window instead of the static catalog.
        if(onSelectionItems&&Array.isArray(data?.selectedItems)&&data.selectedItems.length)onSelectionItems(data.selectedItems);
      }
    }).catch(()=>{
      if(live)setResult({key,source:adapter,family:benchmark,data:EMPTY,loading:false,error:'数据读取失败，请重新选择或调整日期后重试。'});
    });
    return ()=>{live=false;controller.abort()};
  },[adapter,key,active,retryToken,onSelectionItems]);
  useEffect(()=>{
    const clear=event=>{if(event.key==='Escape'){setHover(null);setPin(null);setPricePinDate(null);setHoverIssuer(null);setLockedIssuer(null);setHoverBond(null);setFocusedBond(null)}};
    const clearOnBlank=event=>{
      const target=event.target;
      if(target instanceof Element && target.closest('[data-observatory-plot],.bo-price-readout,.bo-settings,.bo-controls')) return;
      setPricePinDate(null);
      if(!(target instanceof Element)||target.closest('[data-price-mark],button,input,select,a,label,dialog,summary,[role="button"],[role="menu"]')) return;
      setHover(null);setPin(null);
    };
    window.addEventListener('keydown',clear);
    window.addEventListener('click',clearOnBlank);
    return ()=>{
      window.removeEventListener('keydown',clear);
      window.removeEventListener('click',clearOnBlank);
    };
  },[]);
  // While only the persistent 共同基准 differs from the loaded record (same base inputs), keep
  // serving the previous result across the one render before the quiet reload effect runs, so the
  // plotted marks never flash a skeleton.
  const hold=!result.loading&&!result.error&&result.source===adapter&&result.data&&result.data!==EMPTY
    &&active&&rangeValid&&requestedIds.length>0&&loadedRef.current&&loadedRef.current.adapter===adapter
    &&loadedRef.current.baseKey===baseKey;
  // result.family is the family of the served DATA: whenever it lags the selected 共同基准 the
  // spread math would be computed against the wrong curve, so spread mode switches atomically to
  // a full loading state (never partially-missing values) — this also covers a metric flip to
  // spread made while a quiet family swap is still in flight (the effect deps exclude metric).
  const familyStale=(result.key===key&&result.source===adapter||hold)
    &&result.family!==undefined&&result.family!==benchmark;
  const spreadStale=familyStale&&market.metric==='spread';
  const current=result.key===key&&result.source===adapter&&!spreadStale?result
    :hold&&!spreadStale?{key:result.key,source:adapter,data:result.data,loading:false,error:''}
    :{data:EMPTY,loading:active&&rangeValid&&requestedIds.length>0,error:''};
  const series=useMemo(()=>marketSeries(current.data,visible,market,start,end),[current.data,visible,market,start,end]);
  // Re-bind the width observer when the loading/error subtree changes
  // (current.loading/current.error — result.loading stays false across a spreadStale skeleton,
  // which would leave the observer attached to unmounted nodes). Kept after `current` with an
  // unconditional body so hook order stays stable across renders.
  useEffect(()=>{
    const node=marketRef.current;
    if(!node) return;
    const observer=new ResizeObserver(([entry])=>setWidth(Math.max(180,Math.round(entry.contentRect.width))));
    observer.observe(node);
    return ()=>observer.disconnect();
  },[current.loading,current.error]);
  const axisStart=rangeValid?start:first, axisEnd=rangeValid?end:last;
  const legendTenorDate=tenorBasis==='fixed'?tenorDate:priceHoverDate||pricePinDate||axisEnd;
  const axisDates=useMemo(()=>chartDates(axisStart,axisEnd,visible,current.data.closedCalendar),
    [axisStart,axisEnd,visible,current.data.closedCalendar]);
  const scale=useMemo(()=>dateScale(axisStart,axisEnd,width,axisDates),[axisStart,axisEnd,width,axisDates]);
  const periodResult=useMemo(()=>{
    if(!periodApplied||volume.metric==='relative'||periodData.key!==periodKey)return null;
    const markets=[...new Set(visible.filter(x=>x.kind!=='curve').map(x=>x.market||x.code?.split('.').at(-1)))];
    const openDays=markets.flatMap(m=>periodData.data.calendar?.[m]||[]);
    const byId=new Map(visible.map(item=>[item.id,item]));
    const unknownDays=(periodData.data.quantities||[]).filter(row=>{const item=byId.get(row.id),market=item&&(item.market||item.code?.split('.').at(-1));return market&&!(periodData.data.calendar?.[market]||[]).includes(row.date)&&!(periodData.data.closedCalendar?.[market]||[]).includes(row.date)}).map(row=>row.date);
    return volumePeriods({publicStart:first,publicEnd:last,visibleStart:start,visibleEnd:end,...periodApplied,openDays,unknownDays});
  },[periodApplied,periodData,periodKey,volume.metric,visible,first,last,start,end]);
  const lanes=useMemo(()=>{
    if(periodApplied&&volume.metric!=='relative') return periodResult?periodVolumeLanes(periodData.data,visible,volume,periodResult.buckets):[];
    return volumeLanes(current.data,visible,volume,start,end).map(lane=>({...lane,rows:lane.rows.filter(row=>scale.has(row.date))}));
  },[current.data,visible,volume,start,end,scale,periodApplied,periodData,periodResult]);
  const volumeMode=volume.stacked?'issuer':'bond';
  const order=volumeOrder[volumeMode];
  const orderedLanes=useMemo(()=>[...lanes].sort((a,b)=>{const ai=order.indexOf(a.id),bi=order.indexOf(b.id);return (ai<0?999999:ai)-(bi<0?999999:bi)}),[lanes,order]);
  const reorderVolume=(from,to)=>setVolumeOrder(prev=>{
    const next=[...prev[volumeMode]],a=next.indexOf(from),b=next.indexOf(to);
    if(a<0||b<0||a===b)return prev;
    next.splice(a,1);next.splice(b,0,from);
    return {...prev,[volumeMode]:next};
  });
  const activeVolumeUnit=volumeUnit(volume.metric,volume.faceUnit);
  const date=pin||hover;
  // One guide line spans the whole market+volume group: it starts at the price plot's top edge and
  // runs to the bottom of the VISIBLE volume viewport, so its box is measured from live rects
  // (section-relative, since the overlay is absolutely positioned inside the market section).
  // measureGuide stays stable (reads refs only, guarded setState), so the resize listeners below
  // bind once; the value-driven re-measure triggers live in the layout effect's dependency array.
  const measureGuide=useCallback(()=>{
    const section=marketRef.current, plot=marketPlotRef.current, scroll=volumeScrollRef.current;
    if(!section||!plot||!scroll) return;
    const sec=section.getBoundingClientRect(), plotBox=plot.getBoundingClientRect(), scrollBox=scroll.getBoundingClientRect();
    const next=plotBox.width>=10&&scrollBox.height>=10?{left:plotBox.left-sec.left,top:plotBox.top-sec.top,
      width:plotBox.width,height:scrollBox.bottom-sec.top-(plotBox.top-sec.top)}:null;
    setGuideBox(prev=>prev&&next&&Math.abs(prev.left-next.left)<.5&&Math.abs(prev.top-next.top)<.5
      &&Math.abs(prev.width-next.width)<.5&&Math.abs(prev.height-next.height)<.5?prev:next);
  },[]);
  useLayoutEffect(measureGuide,[measureGuide,date,pricePinDate,lanes,scale,active,volumeOpen]);
  useEffect(()=>{
    window.addEventListener('resize',measureGuide);
    return ()=>window.removeEventListener('resize',measureGuide);
  },[measureGuide]);
  useLayoutEffect(()=>{
    // Any layout-size change must re-measure the guide regardless of cause: toggling 独立估值 or
    // 成交及成交日汇总 swaps series and readout rows, which moves the visible volume viewport
    // without touching scale, lanes or pins, so width state alone cannot catch it.
    const nodes=[marketRef.current,marketPlotRef.current,volumeScrollRef.current].filter(Boolean);
    if(!nodes.length) return;
    const observer=new ResizeObserver(measureGuide);
    for(const node of nodes) observer.observe(node);
    return ()=>observer.disconnect();
    // Re-bind only when loading/error state swaps the plot subtree.
    // (remounting the plot svgs) — hover/pin churn must not tear the observer down. The swap is
    // driven by current.loading/current.error (result.loading stays false across a spreadStale
    // skeleton), so a spread-mode family flight re-binds the observer to the fresh nodes.
  },[measureGuide,current.loading,current.error,volumeOpen]);
  const guideX=date&&guideBox?scale.x(date)/scale.width*guideBox.width:0;
  const marketSet=(field,value)=>setMarket(prev=>({...prev,[field]:value}));
  const volumeSet=(field,value)=>setVolume(prev=>({...prev,[field]:value,...(field==='metric'&&value==='relative'?{stacked:false}:{})}));
  const displayRows=useMemo(()=>[
    ...series.flatMap(item=>item.points.map(p=>({代码:item.id,日期:p.date,指标:market.metric,口径:item.label,值:p.value,单位:priceUnit(market.metric),分期还本:item.cashflowFlag,收益率标记:p.yieldFlag,收益率口径:p.yieldBasis,期限:p.tenor,期限来源:p.tenorSource,来源引用:JSON.stringify(p.sourceRefs||[]),状态:p.status||'观测'}))),
    ...series.flatMap(item=>item.boxes.map(p=>({代码:item.id,日期:p.date,指标:market.metric,口径:item.label,值:p.median,下须:p.min,下四分位:p.q1,上四分位:p.q3,上须:p.max,离群值:p.outliers.join(' / '),单位:priceUnit(market.metric),分期还本:item.cashflowFlag,收益率标记:p.yieldFlag,收益率口径:p.yieldBasis,期限:p.tenor,期限来源:p.tenorSource,来源引用:JSON.stringify(p.sourceRefs||[]),状态:p.status||'观测'}))),
    ...series.flatMap(item=>item.lines.flatMap(line=>line.filter(p=>p.estimated).map(p=>({代码:item.id,日期:p.date,指标:market.metric,口径:item.label,值:p.value,状态:'PCHIP 估算',参考段:p.reference?'是':'否',条款状态:p.termLabel,收益率口径:p.yieldBasis,期限来源:p.tenorSource,锚点日期:p.anchorDates?.join(' / '),锚点间隔:p.gapDays,锚点来源:JSON.stringify(p.sourceRefs||[]),单位:priceUnit(market.metric),分期还本:item.cashflowFlag})))),
    ...lanes.flatMap(lane=>lane.rows.flatMap(row=>[
      {代码:lane.label,日期:row.date,桶起日:row.start,桶止日:row.end,交易日数:row.tradingDays,有效天数:row.start?row.parts.map(p=>p.id+':'+p.validDays+'/'+p.totalDays).join('; '):'',边界截短:row.truncated?'是':'',指标:volume.metric,值:row.value,MA5:row.ma5,MA10:row.ma10,单位:activeVolumeUnit,
        ...(lane.stacked&&volume.metric==='turnover'?{口径:'主体换手率',已核成交面额万元:row.groupFace,主体存量万元:row.groupBalance,主体可计算天数:row.validDays,状态:row.reason||(row.partial?'部分覆盖':'')}: {})},
      ...(lane.stacked?row.parts.map(part=>({代码:part.id,日期:row.date,指标:volume.metric,口径:'主体贡献',桶起日:row.start,桶止日:row.end,交易日数:row.tradingDays,有效天数:part.validDays,适用交易日数:part.totalDays,值:part.value,分券值:part.original,单位:activeVolumeUnit})):[]),
    ])),
  ],[series,lanes,market.metric,volume.metric,activeVolumeUnit]);
  const filterSources=useCallback(rows=>{
    const visibleIds=new Set(visible.map(item=>item.id));
    const visibleFamilies=new Set(visible.filter(item=>item.kind==='curve').map(item=>item.family));
    if(market.family) visibleFamilies.add(market.family);
    return rows.filter(row=>(
      row.代码?visibleIds.has(row.代码):visibleFamilies.has(row.曲线)
    )&&((market.interpolate||volume.ma5||volume.ma10||volume.metric==='relative')||row.日期>=start&&row.日期<=end));
  },[visible,market.family,market.interpolate,volume.metric,volume.ma5,volume.ma10,start,end]);
  const sourceRows=useMemo(()=>filterSources(current.data.sourceRows),[filterSources,current.data]);
  async function openSource() {
    if(details&&!current.loading&&!current.error||!requestedIds.length){setSourceDrawer({open:true,rows:sourceRows});return;}
    sourceRequest.current?.abort();
    const controller=new AbortController();sourceRequest.current=controller;setSourceStatus('正在加载来源明细…');
    try {
      const data=await adapter.getSelection({ids:requestedIds,start,end,warmupDays:Math.max(120,volume.window*3,market.maxGap*2),family:benchmark,details:true,signal:controller.signal});
      if(!controller.signal.aborted){setSourceStatus('');setSourceDrawer({open:true,rows:filterSources(data.sourceRows)});}
    } catch {if(!controller.signal.aborted)setSourceStatus('来源明细加载失败，请重试。');}
  }
  const benchmarkRows=useMemo(()=>market.metric==='spread'&&pricePinDate&&!current.loading?
    rulerAuditRows(current.data,visible,market,pricePinDate):[],[market,pricePinDate,current.data,current.loading,visible]);
  return <article className="bond-observatory">
    <CoverageBanner alerts={current.data.coverageAlerts}/>
    <ObservationRange label="行情观察期" value={{start,end}} bounds={{first,last}} selectableBounds={selectableBounds}
      onChange={value=>{resetTenor(value.start);onRange(value)}} onUseDefault={onUseDefault?()=>{resetTenor(defaultStart);onUseDefault()}:undefined}>
      <label>剩余期限基准日<input aria-label="剩余期限基准日" type="text" inputMode="numeric" size="10" maxLength="10" value={tenorDraft} onChange={e=>setTenorDraft(e.target.value)} onBlur={applyTenor} onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();applyTenor()}}}/></label>{tenorError&&<small role="alert">{tenorError}</small>}
    </ObservationRange>
    <div role="group" className="bo-controls" aria-label="行情比较篮">{members.map(item=><label key={item.id}><input type="checkbox" checked={!hidden.has(item.id)} onChange={()=>onToggle(item.id)}/>{item.name} · {item.code}</label>)}</div>
    {members.length>0&&!visible.length&&<p data-empty="market-visible">当前未勾选比较对象。</p>}
    {!members.length&&<p data-empty="market">比较篮为空：请到公共配置的选券筛选中加入债券，再回到本页查看行情。</p>}
    <ObservatoryFrame loading={current.loading} error={current.error||undefined}
      onOpenSource={openSource} sourceStatus={sourceStatus} onRetry={()=>setRetryToken(t=>t+1)}>
      <div ref={plotRef} data-reviewed-rows>
    <div className="bo-chart-grid">
      <section className="bo-settings"><h3>行情设置</h3>
        <Select aria="行情指标" label="指标" value={market.metric} onChange={value=>marketSet('metric',value)} options={[['price','净价'],['yield','收益率'],['spread','共同基准利差']]}/>
        <Select aria="共同基准" label="共同基准" value={market.family} onChange={value=>marketSet('family',value)} options={meta.curveFamilies.map(f=>[f,f])}/>
        {market.family&&meta.curveCoverage?.[market.family]&&<p className="bo-small">曲线截至 {meta.curveCoverage[market.family]}</p>}
        {market.metric==='spread'&&<p className="bo-small">利差使用同日基准及来源期限；日期推算期限会标明。</p>}
        <div className="bo-mode" role="group" aria-label="成交图形">
          {[['scatter','散点'],['box','箱线'],['median','中位数']].map(([mode,label])=>
            <button key={mode} type="button" className="btn small" aria-pressed={market.mode===mode} onClick={()=>marketSet('mode',mode)}>{label}</button>)}
        </div>
        {market.mode==='box'&&<Select label="箱线周期" value={market.period} onChange={value=>marketSet('period',value)} options={[['day','日'],['week','周'],['month','月']]}/>}
        <Check label="成交及成交日汇总" checked={market.showTrades} onChange={v=>marketSet('showTrades',v)}/>
        <Check label="独立估值" checked={market.showValues} onChange={v=>marketSet('showValues',v)}/>
        <Check label="成交中位数插值" checked={market.interpolate} onChange={v=>marketSet('interpolate',v)}/>
        {market.interpolate&&<label>最大缺口（日）<input type="number" min="1" max="250" value={market.maxGap} onChange={e=>marketSet('maxGap',Math.min(250,Math.max(1,Math.trunc(+e.target.value))))}/></label>}
        {market.interpolate&&<p className="bo-small">同口径成交中位数连线。历史条款待核时显示参考线，遇到条款变更或超出最大缺口时断开。</p>}
        <button type="button" className="btn" disabled={current.loading||!!current.error||!rangeValid||!visible.length} onClick={()=>exportPlots(plotRef.current,date?{date,x:scale.x(date)}:null)}>导出 SVG</button>
        <button type="button" className="btn" disabled={!displayRows.length||current.loading||!!current.error} onClick={()=>exportRows(displayRows)}>导出图中数据 CSV</button>
        <button type="button" className="btn" aria-expanded={detailOpen} aria-controls="trade-detail-panel" onClick={()=>setDetailOpen(open=>!open)}>{detailOpen?'收起逐笔明细':'查看逐笔明细'}</button>
        {sourceStatus&&<p role="status">{sourceStatus}</p>}
      </section>
      <section className="bo-chart" ref={marketRef}><Legend colorMode={colorMode} onColorMode={setColorMode} onHoverBond={setHoverBond} onFocusBond={setFocusedBond} groups={legendCards} colors={marketColors} dashes={marketDashes} date={legendTenorDate} series={series} activeGroup={activeGroup} onHoverGroup={setHoverIssuer} onToggleGroup={toggleIssuer} shapes={marketShapes} mode={legendMode} onMode={value=>{setLegendMode(value);setHoverIssuer(null);setLockedIssuer(null);setHoverBond(null);setFocusedBond(null)}} definitions={legendDefinitions} onDefinitions={setLegendDefinitions} issuers={issuers}
        controls={<><Select label="期限显示基准" value={tenorBasis} onChange={setTenorBasis} options={ [['fixed','固定基准'],['dynamic','动态基准']] }/>{tenorBasis==='dynamic'&&<small className="bo-small">卡片期限日期 {legendTenorDate}</small>}</>}/>
        <MarketPane series={series} scale={scale} date={pricePinDate} colors={marketColors} dashes={marketDashes} members={visible} mode={market.mode} unit={priceUnit(market.metric)} onPin={setPricePinDate} onPointDate={tenorBasis==='dynamic'?setPriceHoverDate:undefined} activeIds={activeIds} shapes={marketShapes} colorMode={colorMode} metricName={metricLabels[market.metric]} plotRef={marketPlotRef} fixedTenorDate={tenorBasis==='fixed'?tenorDate:null}/>
        {volumeOpen&&date&&guideBox&&<svg data-guide="volume-date" data-date={date} aria-hidden="true" className="bo-guide-overlay"
          style={{position:'absolute',left:guideBox.left,top:guideBox.top,width:guideBox.width,height:guideBox.height,pointerEvents:'none',zIndex:2}}>
          <line x1={guideX} x2={guideX} y1="0" y2={guideBox.height} stroke="var(--chart-guide)" strokeWidth=".8" strokeDasharray="3 4" opacity=".5"/>
        </svg>}
      </section>
      <section className="bo-volume-toggle"><button type="button" className="btn" aria-expanded={volumeOpen} onClick={()=>setVolumeOpen(open=>!open)}>{volumeOpen?'折叠量能':'展开量能'}</button></section>
      {volumeOpen&&<><section className="bo-settings bo-volume-settings"><h3>量能设置</h3>
        <Select aria="量能指标" label="指标" value={volume.metric} onChange={value=>volumeSet('metric',value)} options={[['turnover','换手率'],['face','成交面额'],['relative','相对放量']]}/>
        {volume.metric!=='relative'&&<><label>基准日<input aria-label="量能基准日" type="text" inputMode="numeric" size="10" maxLength="10" placeholder="YYYY-MM-DD" value={periodDraft.anchor} onChange={e=>setPeriodDraft(p=>({...p,anchor:e.target.value}))}/></label><label>周期（交易日）<input type="number" min="-365" max="365" step="1" value={periodDraft.period} onChange={e=>setPeriodDraft(p=>({...p,period:e.target.value}))}/></label><button type="button" className="btn primary" onClick={applyPeriod}>应用</button><button type="button" className="btn" onClick={resetPeriod}>重置</button>{(periodError||periodData.error||periodResult?.reason)&&<small role="status">{periodError||periodData.error||periodResult?.reason}</small>}</>}
        {volume.metric!=='relative'&&<Select label="分行" value={volume.stacked?'issuer':'bond'} onChange={value=>volumeSet('stacked',value==='issuer')} options={[['bond','按券'],['issuer','按主体堆积']]}/>}
        {volume.metric==='turnover'&&volume.stacked&&<small>各券面额除以主体同日存续规模。多日周期累计每日主体换手率。</small>}
        <small>各卡片按当前区间的最大显示值独立缩放。</small>
        <Select label="面额单位" value={volume.faceUnit} onChange={value=>volumeSet('faceUnit',value)} options={[['万元','万元'],['亿元','亿元']]}/>
        {volume.metric==='relative'&&<Select label="基期模式" value={volume.baselineMode} onChange={v=>volumeSet('baselineMode',v)} options={[["strict","严格基期"],["valid","有效观测"]]}/>}
        {volume.metric==='relative'&&<label>此前交易日<input type="number" min="1" max="60" value={volume.window} onChange={e=>volumeSet('window',Math.min(60,Math.max(1,Math.trunc(+e.target.value))))}/></label>}
        <Check label={periodApplied&&Math.abs(periodApplied.period)!==1&&volume.metric!=='relative'?'MA5（5 期）':'MA5'} checked={volume.ma5} onChange={v=>volumeSet('ma5',v)}/><Check label={periodApplied&&Math.abs(periodApplied.period)!==1&&volume.metric!=='relative'?'MA10（10 期）':'MA10'} checked={volume.ma10} onChange={v=>volumeSet('ma10',v)}/>
        {pin&&<button type="button" className="btn" onClick={()=>{setPin(null);setHover(null)}}>解除日期锁定</button>}
      </section>
      <VolumePane ma5={volume.ma5} ma10={volume.ma10} lanes={orderedLanes} onReorder={reorderVolume} onMove={(id,index)=>{const target=orderedLanes[index];if(target)reorderVolume(id,target.id)}} scale={scale} colors={colors.current} unit={activeVolumeUnit} scrollRef={volumeScrollRef}
        onHover={next=>{if(!pin)setHover(next)}} onLeave={()=>setHover(null)} onScroll={()=>{if(!pin)setHover(null);measureGuide()}}
        onPin={next=>{setPin(next);setHover(null)}}/></>}
    </div>
    {volumeOpen&&<div className="bo-chart-grid bo-volume-readout-grid"><Readout metric={volume.metric} faceUnit={volume.faceUnit} lanes={orderedLanes} date={date} unit={activeVolumeUnit} stacked={volume.stacked} colors={colors.current}/></div>}
    {pricePinDate&&<section className="bo-price-readout" aria-label="价格日期读数">
      <strong>{pricePinDate} · {metricLabels[market.metric]}</strong>
      {priceReadout(series,visible,current.data,market,pricePinDate).map(row=><div key={row.key}>
        {visible.find(item=>item.id===row.id)?.name} · {row.id} · {row.point?.provider||row.label} · {row.status==='missing'?row.reason:
          `${row.value.toFixed(4)} ${priceUnit(market.metric)} · ${row.status==='observed'?'原值':'PCHIP 估算'}`}
        {row.point?.tenorSource?` · ${row.point.tenorSource}`:''}
        {row.point?.tenor!=null?` · 期限 ${Number(row.point.tenor).toFixed(2)}Y`:''}
        {row.anchorDates?.length?` · 锚点 ${row.anchorDates.join('、')} · 相隔 ${row.gapDays} 日`:''}
        {row.termLabel?` · ${row.termLabel}`:''}
      </div>)}
      {benchmarkRows.length>0&&<details><summary>利差计算明细</summary>
        <p>{market.family} · {pricePinDate}。成交按逐笔匹配曲线后取利差中位数。</p>
        <div className="bo-detail-scroll"><table><thead><tr><th>债券</th><th>口径</th><th>类型</th><th>代表匹配期限</th><th>代表基准收益率</th><th>利差</th></tr></thead>
        <tbody>{benchmarkRows.flatMap(row=>[['成交',row.trade],['估值',row.valuation]].map(([label,cell])=><tr key={row.id+'|'+row.basis+'|'+label}>
          <td>{row.name} · {row.id}</td><td>{row.basis}</td><td>{label}</td>
          <td>{Number.isFinite(cell.benchmarkTenor)?cell.benchmarkTenor.toFixed(2)+' 年':'缺失'}</td>
          <td>{Number.isFinite(cell.benchmarkYieldPct)?cell.benchmarkYieldPct.toFixed(4)+'%':'缺同日基准'}</td>
          <td>{Number.isFinite(cell.value)?cell.value.toFixed(4)+' BP'+(cell.status==='estimated'?' · 估算':''):'缺失'}</td>
        </tr>))}</tbody></table></div></details>}
    </section>}
    {detailOpen&&<div id="trade-detail-panel"><PaginatedTradeDetails adapter={adapter} members={visible} start={start} end={end} onExport={exportRows}/></div>}
      </div>
    </ObservatoryFrame>
    <SourceDrawer open={sourceDrawer.open} rows={sourceDrawer.rows} onClose={()=>setSourceDrawer(previous=>({...previous,open:false}))}/>
    <ComparePanel adapter={adapter} members={members} active={active} interpolate={market.interpolate} maxGap={market.maxGap} defaultDate={axisEnd} stateRef={compareStateRef} restoreSignal={compareRestoreSignal} onStateChange={onStateChange}/>
  </article>;
}
