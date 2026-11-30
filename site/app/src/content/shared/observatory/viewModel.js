import {boxSummary,dailyMedian,finite,observable,pchipSeries,referenceYield,spreadBP,time} from './calculation.js';
import {remainingAt} from './selection.js';
import {valuationPaths} from './valuationLines.js';
import {issuerContributions,movingAverage,relativeVolumeDetails,turnover} from './quantity.js';
import {aggregatePeriod} from './volumePeriods.js';
const by = (rows,key) => {
  const groups=new Map();
  for(const row of rows) {
    const id=key(row);
    if(!groups.has(id)) groups.set(id,[]);
    groups.get(id).push(row);
  }
  return groups;
};
const quantityUnits={turnover:'%',face:'百万元',relative:'倍'};
export const priceUnit=metric=>metric==='price'?'元':metric==='yield'?'%':'BP';
export const volumeUnit=(metric,faceUnit)=>metric==='face'&&faceUnit?faceUnit:quantityUnits[metric];
const inside=(date,start,end)=>date>=start&&date<=end;
// Same-day reference yield over the family's COMPLETE node grid: observed-but-missing grid tenors
// block interpolation through them, exactly like the market series. Shared by chart and audit;
// the curve-object branch also needs the per-family dates and raw node sources from this index.
const curveIndex=data=>{
  const refs=by(data.curveNodes||[],r=>r.family+'|'+r.date);
  const grids=new Map();
  const reference=(family,date,tenor)=>{
    const key=family+'|'+date;
    const actual=refs.get(key);
    if(!actual) return null;
    if(!grids.has(key)) {
      const values=new Map(actual.map(node=>[node.tenor,node.value]));
      const grid=data.curveTenors?.[family]||[...values.keys()];
      grids.set(key,grid.map(t=>({date,tenor:t,value:values.get(t)??null})));
    }
    return referenceYield(grids.get(key),date,tenor);
  };
  return {reference,
    dates:family=>[...refs.keys()].filter(key=>key.startsWith(family+'|')).map(key=>key.slice(family.length+1)),
    sources:(family,date)=>refs.get(family+'|'+date)?.map(r=>r.source)||[]};
};
function valueFor(row,metric,reference,family) {
  if(metric==='price') return row.price;
  if(metric==='yield') return row.yieldPct;
  if(row.spreadEligible!==true) return null;
  return spreadBP(row.yieldPct,reference(family,row.date,row.tenor));
}
function discontinuous(points,maxGap=4) {
  const paths=[];
  for(const point of points) {
    const previous=paths.at(-1)?.at(-1);
    if(!previous||time(point.date)-time(previous.date)>maxGap) paths.push([]);
    paths.at(-1).push(point);
  }
  return paths;
}
export function marketSeries(data,objects,settings,start,end) {
  const curve=curveIndex(data);
  const reference=curve.reference;
  const rowsById=by(data.observations||[],row=>row.id);
  const output=[];
  for(const object of objects) {
    if(object.kind==='curve') {
      const points=settings.metric==='price'?[]:curve.dates(object.family).map(date=>{
        const yieldPct=reference(object.family,date,object.tenor);
        const value=settings.metric==='yield'?yieldPct:spreadBP(yieldPct,reference(settings.family,date,object.tenor));
        return {date,value,source:curve.sources(object.family,date)};
      }).filter(p=>finite(p.value)).sort((a,b)=>a.date.localeCompare(b.date));
      const visible=points.filter(p=>inside(p.date,start,end));
      output.push({id:object.id,key:object.id,kind:'curve',label:'基准曲线',points:visible,boxes:[],lines:discontinuous(visible),daily:points});
      continue;
    }
    const original=(rowsById.get(object.id)||[]).filter(row=>!row.summaryMetric||row.summaryMetric===settings.metric).map(row=>{
      if(settings.metric==='price'||row.kind!=='valuation'||!row.valuationSources) return row;
      const basis=object.callableFlag===true?'YTE':object.callableFlag===false?'YTM':row.yieldBasis;
      const preferred=row.yields?.find(y=>y.yieldBasis===basis&&finite(y.yieldPct));
      return preferred?{...row,...preferred}:basis&&basis!==row.yieldBasis?
        {...row,yieldPct:null,yieldBasis:basis,spreadEligible:false}:row;
    }).map(row=>
      settings.metric!=='price'&&row.yieldBasis?{
        ...row,basis:(row.kind==='valuation'
          ?(row.basis?.startsWith('DM ') ? row.basis.replace(/ · (YTM|YTE)$/,'') : 'Wind 独立估值')
          :'DM 来源')+' · '+row.yieldBasis,
      }:row
    );
    // Price rows keep their participating 口径 under `yieldBases` (the display `yieldBasis` stays
    // stripped — the price chart groups by source), so daily medians can attribute interpolations
    // to the bases that ACTUALLY entered each group's median.
    const rowsForMetric=original.filter(row=>settings.metric==='price'||row.kind!=='dailySummary').map(row=>({...row,...(settings.metric==='price'?{yieldBasis:undefined,tenor:undefined,tenorSource:undefined}:{}),yieldBases:row.summaryBases||[row.yieldBasis||'待核'],sourceRefs:settings.metric==='price'?(row.source?.net_price?[row.source.net_price]:row.source?[row.source]:[]):row.sourceRefs?.length?row.sourceRefs:row.source?[row.source]:[],yieldFlag:row.summaryYieldFlag??row.source?.收益率标记?.[row.yieldBasis?.toLowerCase()]}));
    const groups=by(rowsForMetric,row=>row.kind+'|'+(settings.metric==='price'?
      (row.kind==='valuation'?'独立估值':row.basis):(row.yieldBasis||row.basis)));
    for(const [group,rows] of groups) {
      const kind=rows[0].kind;
      if(kind==='valuation'&&!settings.showValues || kind!=='valuation'&&!settings.showTrades) continue;
      const observations=rows.map(row=>({...row,value:valueFor(row,settings.metric,reference,settings.family)})).filter(row=>finite(row.value));
      const daily=[...by(observations,row=>row.date)].map(([date,dayRows])=>{
        // 参与该组当日中位的记录口径集合记入 `yieldBases`；展示字段 `yieldBasis` 在净价模式保持
        // 剥离（图表按来源分组），收益率/利差模式取唯一口径。
        const bases=[...new Set(dayRows.flatMap(r=>r.yieldBases||[r.yieldBasis||'待核']))];
        return {
        date,summaryCount:dayRows[0].summaryMetric?dayRows[0].tradeCount:undefined,value:dailyMedian(dayRows),yieldValue:dailyMedian(dayRows.map(r=>({...r,value:r.yieldPct}))),sources:dayRows.map(r=>r.source),yieldFlag:dayRows.find(r=>r.yieldFlag)?.yieldFlag,
        termPortion:dayRows.every(row=>row.termPortion===dayRows[0].termPortion)?dayRows[0].termPortion:undefined,
        termRegimeId:dayRows.every(r=>r.termRegimeId===dayRows[0].termRegimeId)?(dayRows[0].termRegimeId==='reference'?null:dayRows[0].termRegimeId||null):'mixed:'+date,
        yieldBases:bases, yieldBasis:settings.metric==='price'?undefined:bases.length===1&&bases[0]!=='待核'?bases[0]:undefined, tenor:dayRows[0].tenor, tenorSource:dayRows[0].tenorSource, sourceRefs:dayRows.flatMap(r=>r.sourceRefs||[]), status:dayRows[0].status,
        provider:dayRows[0].valuationSources?.[settings.metric==='price'?'price':dayRows[0].yieldBasis]?.provider||
          (dayRows[0].basis==='DM 中债独立估值'?'DM':dayRows[0].basis==='Wind 独立估值'?'Wind':dayRows[0].basis),
        valuationNetBasis:dayRows[0].valuationNetBasis||(dayRows[0].basis==='DM 中债独立估值'&&dayRows[0].source?.file?.endsWith('/dm_cnbd.json')?'cnbd-dm-net':
          dayRows[0].basis==='Wind 独立估值'&&dayRows[0].source?.net_price?.字段==='net_price'&&dayRows[0].source.net_price.rawStatus==='valid'?'cnbd-wind-net':null),
      };}).sort((a,b)=>a.date.localeCompare(b.date));
      const nextDay=d=>d?new Date((time(d)+1)*86400000).toISOString().slice(0,10):null;
      const conflict=object.maturityConflict;
      const boundaries=[...(object.historicalTerms||[]),...(object.terms||[])].flatMap(t=>[t.validFrom,nextDay(t.validTo)]).concat([object.activeFrom,object.exitDate,nextDay(object.exitBy),nextDay(object.firstExerciseDate),nextDay(object.referenceDate),object.termPortions?.validFrom]).concat(conflict?[conflict.uncertainFrom,nextDay(conflict.uncertainThrough)]:[]).filter(Boolean).sort();
      for(const point of daily) {
        const unversioned=!point.termRegimeId||point.termRegimeId==='reference';
        const start=object.interestStart||object.issueDate||object.activeFrom;
        const validStart=start&&start<=point.date;
        const noOption=object.referenceBasis==='wind_no_option_template'&&object.callableFlag===false&&object.maturityDate&&object.referenceDate===object.maturityDate;
        const callable=object.referenceBasis==='wind_carry_plus_first_years'&&object.callableFlag===true&&object.firstExerciseDate&&object.referenceDate===object.firstExerciseDate&&(!object.maturityDate||object.firstExerciseDate<=object.maturityDate);
        const outOfLife=(start&&point.date<start)||(object.exitDate&&point.date>=object.exitDate)||(object.exitBy&&point.date>object.exitBy);
        const inConflict=conflict&&point.date>=conflict.uncertainFrom&&point.date<=conflict.uncertainThrough;
        const history=(object.historicalTerms||[]).filter(t=>t.validFrom&&t.validFrom<=point.date&&t.knownAt&&t.knownAt<=point.date&&(!t.validTo||point.date<=t.validTo)).at(-1);
        const postCall=object.firstExerciseDate&&point.date>object.firstExerciseDate;
        const supportedHistory=history&&(!postCall||(history.nextExerciseDate&&history.nextExerciseDate>=point.date)||(history.noFurtherOptions===true&&(history.referenceDate||history.maturityDate)&&(history.referenceDate||history.maturityDate)>=point.date));
        const staleHistory=String(point.termRegimeId).startsWith('history:')&&(!supportedHistory||point.termRegimeId!=='history:'+history.validFrom);
        const staticUsable=unversioned&&validStart&&(noOption||callable)&&point.date<=object.referenceDate&&!outOfLife&&!inConflict;
        point.outOfLife=!!outOfLife;
        if(staleHistory) point.termRegimeId='reference';
        point.referenceGrade=(unversioned&&!staticUsable)||staleHistory||String(point.termRegimeId).startsWith('mixed:');
        point.termLabel=staticUsable?'按静态条款':unversioned||staleHistory||String(point.termRegimeId).startsWith('mixed:')?'历史条款待核':'已核条款';
        const index=boundaries.filter(d=>d<=point.date).length;
        if(conflict&&point.date>=conflict.uncertainFrom&&point.date<=conflict.uncertainThrough) { point.termRegimeId='uncertain:'+point.date; point.termLabel='历史条款待核'; point.referenceGrade=true; }
        else point.termRegimeId=(unversioned?(point.termLabel==='按静态条款'?'static':'reference'):point.termRegimeId)+'|boundary:'+index;
      }
      const eligibleDaily=daily.filter(p=>!p.outOfLife);
      const pchip=kind==='trade'&&settings.interpolate?pchipSeries(settings.metric==='spread'?eligibleDaily.map(p=>({...p,value:p.yieldValue})):eligibleDaily,settings.maxGap):null;
      const observedDates=new Set(daily.map(p=>p.date));
      let points=(kind==='trade'&&settings.mode==='scatter'?observations:daily).filter(p=>inside(p.date,start,end));
      const boxes=[];
      if(kind==='trade'&&settings.mode==='box') {
        const candidates=by(observations.filter(p=>inside(p.date,start,end)),p=>{
          if(settings.period==='month')return p.date.slice(0,7);
          if(settings.period==='week')return Math.floor((time(p.date)+3)/7);
          return p.date;
        });
        points=[];
        for(const groupRows of candidates.values()) {
          const date=groupRows.map(r=>r.date).sort().at(-1), box=boxSummary(groupRows);
          const yieldFlag=groupRows.find(r=>r.yieldFlag)?.yieldFlag;
          const termPortion=groupRows.every(row=>row.termPortion===groupRows[0].termPortion)?groupRows[0].termPortion:undefined;
          if(box) boxes.push({date,...box,yieldFlag,termPortion});
          else points.push({date,value:dailyMedian(groupRows),yieldFlag,termPortion});
        }
      }
      const estimateAt=date=>{
        const segment=pchip?.segments.find(part=>part.length>1&&date>part[0].date&&date<part.at(-1).date);
        if(!segment||observedDates.has(date)) return null;
        const anchors=localAnchors(segment,date);
        const adjacent=segment.filter(p=>p.date<date).slice(-1).concat(segment.filter(p=>p.date>date).slice(0,1));
        let value=pchip.evaluate(date), tenorSource=anchors[0]?.tenorSource;
        // 插值口径取自实际参与计算的两个锚点（各自的 `yieldBases` 集合）：仅当全部锚点口径一致
        // 且非空时才归属；混合口径不设，核对表相应行留空。
        const anchorBases=anchors.flatMap(p=>p.yieldBases||[p.yieldBasis||'待核']);
        const anchorBasis=anchorBases.length&&anchorBases.every(b=>b!=='待核'&&b===anchorBases[0])?anchorBases[0]:undefined;
        if(settings.metric==='spread') {
          const left=anchors.findLast(p=>p.date<date),right=anchors.find(p=>p.date>date);
          if(!left||!right||!finite(left.tenor)||!finite(right.tenor)||Math.abs((left.tenor-right.tenor)-(time(right.date)-time(left.date))/365.25)>=0.02) return null;
          const tenor=left.tenor-(time(date)-time(left.date))/365.25;
          value=spreadBP(value,reference(settings.family,date,tenor));
          tenorSource='期限推算';
        }
        return finite(value)?{date,value,estimated:true,reference:segment[0].referenceGrade,yieldBasis:anchorBasis,tenorSource,sourceRefs:anchors.flatMap(p=>p.sourceRefs||[]),anchorDates:adjacent.map(p=>p.date),gapDays:time(adjacent[1].date)-time(adjacent[0].date),termLabel:segment[0].termLabel,anchors}:null;
      };
      const market=object.market||object.code?.split('.').at(-1);
      const lines=kind==='valuation'?(settings.metric==='price'?
        valuationPaths(points,data.calendar?.[market]||[],data.closedCalendar?.[market]||[],boundaries):discontinuous(points)):pchip?pchip.segments.flatMap(segment=>{
        const a=Math.max(time(start),segment[0].day),b=Math.min(time(end),segment.at(-1).day), paths=[];
        for(let day=a;day<=b;day++) {
          const date=new Date(day*86400000).toISOString().slice(0,10);
          const observed=daily.find(p=>p.date===date);
          const point=observed?{...observed,reference:observed.referenceGrade}:estimateAt(date);
          if(!point||!finite(point.value)) {if(paths.at(-1)?.length)paths.push([]);continue;}
          if(!paths.length)paths.push([]); paths.at(-1).push(point);
        }
        return paths.filter(path=>path.length>1);
      }):[];
      const label=kind==='valuation'?[...new Set(rows.map(row=>row.basis))].join(' / '):rows[0].basis;
      output.push({id:object.id,key:object.id+'|'+group,kind,basis:group.slice(kind.length+1),label,points,boxes,lines,daily,pchip,estimateAt,cashflowFlag:object.cashflowFlag});
    }
  }
  return output;
}
function issuerTurnover(members,facts,date) {
  const active=members.map((item,index)=>{
    const start=item.interestStart||item.activeFrom||item.issueDate;
    return (!start||date>=start)&&(!item.exitDate||date<item.exitDate)&&(!item.exitBy||date<=item.exitBy)
      ?facts[index]:null;
  });
  const included=active.filter(Boolean);
  const balance=included.every(row=>finite(row.balance)&&row.balance>0)
    ?included.reduce((sum,row)=>sum+row.balance,0):null;
  const faces=active.map(row=>finite(row?.face)&&row.face>=0?row.face:null);
  const reported=faces.filter(finite);
  const face=reported.length?reported.reduce((sum,value)=>sum+value,0):null;
  const total=turnover(face,balance);
  return {total,segments:faces.map(value=>turnover(value,balance)),covered:reported.length,
    totalMembers:included.length,groupBalance:balance,groupFace:face,
    partial:reported.length<included.length,
    reason:!included.length?'无适用存续券':balance===null?'缺主体存量':face===null?'缺当日成交面额':null};
}

export function volumeLanes(data,objects,settings,start,end) {
  // Face math runs in the source unit (万元); the display boundary converts to 百万元 so lane
  // values, stacked parts, per-bond originals and moving averages all read in millions.
  const divisor=settings.faceUnit==='亿元'?10000:settings.faceUnit==='万元'?1:100;
  const toFace=value=>finite(value)?value/divisor:null;
  const toDisplay=settings.metric==='face'?toFace:value=>value;
  const eligible=objects.filter(x=>x.kind!=='curve'), facts=by(data.quantities||[],r=>r.id), perBond=new Map();
  const closed=new Map(Object.entries(data.closedCalendar||{}).map(([market,days])=>[market,new Set(days)]));
  const marketOf=item=>item.market||item.code?.split('.').at(-1);
  const activeBounds=new Map();
  for(const item of eligible) {
    const calendar=data.calendar?.[marketOf(item)]||[];
    const map=new Map((facts.get(item.id)||[]).map(r=>[r.date,r]));
    const closedDays=closed.get(marketOf(item))||new Set();
    const dates=[...new Set([...calendar,...[...map.keys()].filter(date=>!closedDays.has(date))])].sort();
    const calendarDays=[...new Set(calendar)].sort();
    const ratioRows=relativeVolumeDetails(calendarDays.map(day=>map.get(day)?.face??null),settings.window,settings.baselineMode);
    const ratios=new Map(calendarDays.map((date,i)=>[date,ratioRows[i]]));
    const knownActive=dates.filter(date=>map.get(date)?.balance>0||map.get(date)?.face>0);
    activeBounds.set(item.id,[knownActive[0],knownActive.at(-1)]);
    perBond.set(item.id,new Map(dates.map((date,i)=>{
      const raw=map.get(date)||{};
      const value=settings.metric==='turnover'?turnover(raw.face,raw.balance):settings.metric==='relative'?ratios.get(date)?.value:raw.face??null;
      return [date,{...raw,date,value,relativeInfo:ratios.get(date)}];
    })));
  }
  function memberFact(item,date) {
    const found=perBond.get(item.id).get(date);
    if(found) return found;
    const [a,b]=activeBounds.get(item.id);
    if(closed.get(marketOf(item))?.has(date)&&date>=a&&date<=b) return {face:0,closed:true};
    return {};
  }
  const issuerRate=settings.stacked&&settings.metric==='turnover';
  const stacked=settings.stacked&&settings.metric!=='relative';
  const groups=stacked?by(eligible,x=>x.issuer):by(eligible,x=>x.id);
  return [...groups].map(([id,members])=>{
    const dates=[...new Set(members.flatMap(item=>[...perBond.get(item.id).keys()]))].sort();
    const calendarKnown=members.every(item=>data.calendar?.[marketOf(item)]?.length);
    const rows=dates.map(date=>{
      const facts=members.map(item=>memberFact(item,date));
      const combined=issuerRate?issuerTurnover(members,facts.map((fact,index)=>
        closed.get(marketOf(members[index]))?.has(date)?{...fact,face:0}:fact),date)
        :stacked?issuerContributions(facts,settings.metric):null;
      const value=stacked?combined?.total??null:facts[0].value??null;
      return {date,start:date,end:date,tradingDays:members.some(item=>(data.calendar?.[marketOf(item)]||[]).includes(date))?1:0,value,
        covered:combined?.covered,totalMembers:combined?.totalMembers??members.length,groupBalance:combined?.groupBalance,
        groupFace:combined?.groupFace,partial:combined?.partial,reason:combined?.reason,parts:members.map((item,i)=>({id:item.id,name:item.name,
        value:stacked?combined?.segments[i]??null:value,original:facts[i].value??null,validDays:finite(issuerRate?combined.segments[i]:facts[i].value)?1:0,totalDays:!facts[i].closed&&((data.calendar?.[marketOf(item)]||[]).includes(date)||finite(facts[i].face))?1:0,
        face:toFace(facts[i].face),balance:facts[i].balance,relativeInfo:settings.metric==='relative'?facts[i].relativeInfo:null,reason:!finite(facts[i].face)?'缺当日成交面额':settings.metric==='turnover'&&!(facts[i].balance>0)?'缺存量':settings.metric==='relative'?facts[i].relativeInfo?.reason:null,sourceRefs:facts[i].sourceRefs||[]}))};
    });
    const values=rows.map(r=>r.value), ma5=calendarKnown?movingAverage(values,5):[], ma10=calendarKnown?movingAverage(values,10):[];
    return {id,metric:settings.metric,stacked,members,label:stacked?members[0].issuer:members[0].name+' · '+members[0].id,rows:rows.map((r,i)=>({...r,
      ma5:settings.ma5?ma5[i]??null:null,ma10:settings.ma10?ma10[i]??null:null})).filter(r=>inside(r.date,start,end))
      .map(r=>({...r,value:toDisplay(r.value),ma5:toDisplay(r.ma5),ma10:toDisplay(r.ma10),
        parts:r.parts.map(part=>({...part,value:toDisplay(part.value),original:toDisplay(part.original)}))}))};
  });
}
export function readRuler(series,key,date,metric) {
  const item=series.find(s=>s.key===key);
  if(!item) return observable(null,priceUnit(metric),'',[],'序列未显示');
  if(item.kind==='dailySummary'||item.kind==='curve'&&metric==='price')
    return observable(null,priceUnit(metric),item.label,[],'当前量尺不适用此序列');
  const point=item.daily.find(p=>p.date===date);
  if(point) return {...observable(point.value,priceUnit(metric),item.label,point.sources||point.source),yieldFlag:point.yieldFlag};
  const estimate=item.estimateAt?.(date);
  return {...observable(estimate?.value,priceUnit(metric),item.label,estimate?.sourceRefs,undefined,estimate?'estimated':undefined),tenorSource:estimate?.tenorSource};
}

export function localAnchors(segment,date) {
  const right=segment.findIndex(p=>p.date>=date);
  if(right<=0) return [];
  return segment.slice(Math.max(0,right-2),Math.min(segment.length,right+2));
}
export function priceReadout(series,objects,data,settings,date) {
  if(!date) return [];
  const audit=()=>rulerAuditRows(data,objects,settings,date);
  let spreadAudit;
  const spreadReason=(id,kind,basis)=>{
    spreadAudit??=audit();
    const rows=spreadAudit.filter(row=>row.id===id&&(!basis||row.basis===basis));
    if(rows.some(row=>row.reason?.includes('同日基准缺失'))) return '同日基准缺失，无法计算利差';
    if(rows.some(row=>row.reason?.includes('期限'))) return '缺少对应期限，无法计算利差';
    const yields=(data.observations||[]).filter(row=>row.id===id&&row.date===date&&row.kind===kind);
    return yields.some(row=>finite(row.yieldPct))?'当日收益率或期限口径待核，无法计算利差':'当日无可用收益率，无法计算利差';
  };
  // Uniform row contract: every row carries {value,point,anchors,tenorSource} even when nothing
  // applies (no displayed series / no interpolation anchors) — the readout renderer reads them
  // unconditionally, so a missing field here crashes the whole page on a blank-chart click.
  return objects.flatMap(object=>{
    const items=series.filter(s=>s.id===object.id);
    if(object.kind==='curve'&&settings.metric==='price') return [{id:object.id,key:object.id,label:'基准曲线',status:'missing',value:null,point:null,anchors:[],tenorSource:null,reason:'基准曲线不提供净价'}];
    const rows=items.map(s=>{
      const point=s.daily.find(p=>p.date===date&&finite(p.value));
      const estimate=s.estimateAt?.(date);
      const value=point?.value??estimate?.value;
      const left=s.daily.filter(p=>p.date<date).at(-1), right=s.daily.find(p=>p.date>date);
      const reason=finite(value)?null:s.kind==='curve'?'当日缺少可用曲线节点':
        settings.metric==='spread'?spreadReason(s.id,s.kind,s.basis):
        s.kind==='valuation'?'当日无独立估值原值':s.kind==='dailySummary'?'当日无日成交均价':
        !settings.interpolate?'当日无可用逐笔':!left||!right?'缺前后成交锚点':
        left.termRegimeId!==right.termRegimeId?'跨条款变更，未插值':
        time(right.date)-time(left.date)>settings.maxGap?'锚点间隔超过上限':'当日无可用逐笔';
      return {id:s.id,key:s.key,kind:s.kind,label:s.label,value:value??null,status:point?'observed':estimate?'estimated':'missing',reason:finite(value)?null:reason,point:point??null,anchors:estimate?.anchors||[],anchorDates:estimate?.anchorDates||[],gapDays:estimate?.gapDays??null,termLabel:estimate?.termLabel??point?.termLabel??null,tenorSource:estimate?.tenorSource??null};
    });
    const result=[...new Set(rows.map(row=>row.kind))].flatMap(kind=>{const group=rows.filter(row=>row.kind===kind), available=group.filter(row=>row.status!=='missing'); return available.length?available:group.slice(0,1);});
    if(object.kind!=='curve') for(const [kind,enabled,label,reason] of [['trade',settings.showTrades,'逐笔成交','当日无可用逐笔'],['dailySummary',settings.showTrades&&settings.metric==='price','日成交均价','当日无日成交均价'],['valuation',settings.showValues,'独立估值','当日无独立估值原值']]) {
      if(enabled&&!result.some(row=>row.kind===kind)) result.push({id:object.id,key:object.id+'|missing:'+kind,kind,label,status:'missing',value:null,point:null,anchors:[],tenorSource:null,reason});
    }
    return result.length?result:[{id:object.id,key:object.id,label:'当前指标',status:'missing',value:null,point:null,anchors:[],tenorSource:null,reason:'无适用来源序列'}];
  });
}
// Same-day evidence table under the ruler: one row per visible bond per displayed yield basis.
// Trade/valuation columns read the current metric (元/%/BP) but stay independent of the chart
// source toggles; the benchmark column always uses the currently selected family curve.
export function rulerAuditRows(data,objects,settings,date) {
  if(!date) return [];
  const bonds=objects.filter(object=>object.kind!=='curve');
  if(!bonds.length) return [];
  const metric=settings.metric;
  const curve=curveIndex(data);
  const reference=curve.reference;
  const unit=priceUnit(metric);
  // Metric conversion reuses the shared valueFor helper (price/yield/spread semantics identical
  // to the chart), so audit cells can never drift from what the plot draws.
  const metricValue=row=>valueFor(row,metric,reference,settings.family);
  const sourceRefsOf=row=>metric==='price'?(row.source?.net_price?[row.source.net_price]:row.source?[row.source]:[]):row.sourceRefs?.length?row.sourceRefs:row.source?[row.source]:[];
  const rowsById=by(data.observations||[],row=>row.id);
  // PCHIP estimation is NOT reimplemented: the trade series built by marketSeries carries the
  // same estimateAt (and its explicit basis field) the chart draws, so audit 估算 values match
  // the plot exactly.
  const estimates=new Map();
  for(const item of marketSeries(data,bonds,{...settings,showTrades:true,showValues:true},date,date)) {
    if(item.kind!=='trade') continue;
    if(!estimates.has(item.id)) estimates.set(item.id,[]);
    estimates.get(item.id).push({basis:item.basis,estimate:item.estimateAt?item.estimateAt(date):null});
  }
  const basisOrder=basis=>basis==='YTM'?0:basis==='YTE'?1:basis==='待核'?9:2;
  // Trade and valuation each carry their own matched tenor and same-day benchmark (yield %, any
  // metric), and every aggregated record exposes its own tenor/basis/benchmark so a multi-tenor
  // median cell stays auditable. The cell benchmark follows the records that ACTUALLY
  // participate: the first record with a usable same-day node wins; when some tenor-bearing
  // records lack a benchmark but others have one, the cell is flagged partial so the row can
  // say 部分记录缺同日基准 instead of claiming an all-missing day.
  const benchmarkOf=records=>{
    // 逐笔覆盖统计：有期限、有有效同日基准、缺同日基准分别计数（第二笔及后续有效记录同样计入
    // 有效数）；利差模式的代表基准只从实际参与利差计算的记录（spreadEligible 且有可用同日节点）
    // 中选取。
    let tenor=null,value=null,sources=[],usable=0,tenorCount=0;
    for(const row of records){
      if(!finite(row.tenor)) continue;
      // 利差覆盖率分母同样只含实际参与利差计算的记录：spreadEligible:false 不得计为「缺同日基准」。
      if(metric==='spread'&&row.spreadEligible!==true) continue;
      tenorCount++;
      const candidate=reference(settings.family,date,row.tenor);
      if(candidate==null){ if(tenor==null) tenor=row.tenor; continue; }
      usable++;
      if(usable===1){ tenor=row.tenor; value=candidate; sources=curve.sources(settings.family,date); }
    }
    return {tenor,value,sources,usable,tenorCount};
  };
  // 插值口径由 marketSeries 直接给出（锚点实际参与计算的记录口径，混合时不设）——核对表只按
  // 该口径归属，无匹配行留空；不再按整只券回查锚点日期的全部成交。
  const cellOf=(bondId,records,kind,basis)=>{
    const values=records.map(metricValue).filter(finite);
    const benchmark=benchmarkOf(records);
    const shape={benchmarkTenor:benchmark.tenor,benchmarkYieldPct:benchmark.value,benchmarkSources:benchmark.sources,benchmarkUsable:benchmark.usable,benchmarkTenorCount:benchmark.tenorCount,
      records:records.map(row=>({tenor:finite(row.tenor)?row.tenor:null,basis:!row.yieldBasis?'待核':row.yieldBasis,
        benchmarkYieldPct:finite(row.tenor)?reference(settings.family,date,row.tenor):null,sourceRefs:sourceRefsOf(row)}))};
    if(values.length) return {value:dailyMedian(values),status:'observed',unit,sourceRefs:records.flatMap(sourceRefsOf),reason:null,...shape};
    if(kind==='trade') {
      const list=estimates.get(bondId)||[];
      const estimate=list.map(entry=>entry.estimate).find(est=>est&&finite(est.value)&&est.yieldBasis===basis)||null;
      if(estimate) return {value:estimate.value,status:'estimated',unit,sourceRefs:estimate.sourceRefs||[],reason:null,...shape};
      return {value:null,status:'missing',unit,sourceRefs:[],reason:'当日无逐笔成交'+(settings.interpolate?'，且无可用 PCHIP 估算':''),...shape};
    }
    return {value:null,status:'missing',unit,sourceRefs:[],reason:'当日无独立估值',...shape};
  };
  const output=[];
  for(const object of bonds) {
    const rows=(rowsById.get(object.id)||[]).filter(row=>row.kind==='trade'||row.kind==='valuation');
    // Known YTM/YTE bases stay visible in price mode too; only truly unknown bases read 待核.
    const basisOf=row=>!row.yieldBasis?'待核':row.yieldBasis;
    // The basis union intentionally runs over ALL of the bond's rows, before any date filter, so
    // the row set stays stable across dates: an empty day still lists every 口径 with explicit
    // missing cells instead of dropping the row.
    const bases=[...new Set(rows.map(basisOf))].sort((a,b)=>basisOrder(a)-basisOrder(b)||String(a).localeCompare(String(b)));
    for(const basis of bases.length?bases:['待核']) {
      const dayRows=rows.filter(row=>row.date===date&&basisOf(row)===basis);
      const trade=cellOf(object.id,dayRows.filter(row=>row.kind==='trade'),'trade',basis);
      const valuation=cellOf(object.id,dayRows.filter(row=>row.kind==='valuation'),'valuation',basis);
      const benchmarkYieldPct=trade.benchmarkYieldPct??valuation.benchmarkYieldPct;
      const benchmarkSources=trade.benchmarkYieldPct!=null?trade.benchmarkSources:valuation.benchmarkSources;
      const hasTenor=trade.benchmarkTenor!=null||valuation.benchmarkTenor!=null;
      const benchmarkUsable=(trade.benchmarkUsable||0)+(valuation.benchmarkUsable||0);
      const benchmarkTenorCount=(trade.benchmarkTenorCount||0)+(valuation.benchmarkTenorCount||0);
      const benchmarkPartial=benchmarkUsable>0&&benchmarkTenorCount>benchmarkUsable;
      const benchmarkReason=!hasTenor?'期限待核':benchmarkYieldPct==null&&benchmarkTenorCount>0?'同日基准缺失':benchmarkPartial?'部分记录缺同日基准':null;
      const status=trade.status==='estimated'?'PCHIP 估算':trade.status==='observed'||valuation.status==='observed'?'观测':'缺失';
      const reason=status==='缺失'?[trade.reason,valuation.reason].filter(Boolean).join('，')+(benchmarkReason?'；'+benchmarkReason:'')
        :benchmarkReason;
      output.push({id:object.id,name:object.name||object.code||object.id,date,remainingYears:remainingAt(object,date),
        basis,tradeCount:dayRows.filter(row=>row.kind==='trade').length,trade,valuation,benchmarkYieldPct,benchmarkSources,status,reason});
    }
  }
  return output;
}

export function periodVolumeLanes(data,objects,settings,buckets) {
  if(settings.stacked&&settings.metric==='turnover') {
    if(!buckets.length) return [];
    const sum=values=>values.some(finite)?values.reduce((total,value)=>total+(value??0),0):null;
    return volumeLanes(data,objects,settings,buckets[0].start,buckets.at(-1).end).map(lane=>{
      const rows=buckets.map(bucket=>{
        const days=lane.rows.filter(row=>inside(row.date,bucket.start,bucket.end)&&row.totalMembers>0);
        const coveredDays=days.filter(row=>finite(row.value));
        const parts=lane.members.map((item,index)=>{
          const facts=days.map(day=>day.parts[index]);
          return {id:item.id,name:item.name,value:sum(facts.map(fact=>fact.value)),
            original:sum(facts.map(fact=>fact.original)),face:sum(coveredDays.map(day=>day.parts[index].value===null?null:day.parts[index].face)),
            validDays:facts.reduce((n,fact)=>n+fact.validDays,0),totalDays:facts.reduce((n,fact)=>n+fact.totalDays,0),
            sourceRefs:facts.flatMap(fact=>fact.sourceRefs)};
        });
        return {date:bucket.date,start:bucket.start,end:bucket.end,tradingDays:bucket.days.length,truncated:bucket.truncated,
          value:sum(coveredDays.map(day=>day.value)),parts,covered:parts.filter(part=>finite(part.value)).length,
          totalMembers:lane.members.length,groupFace:sum(coveredDays.map(day=>day.groupFace)),
          groupBalance:bucket.start===bucket.end?days[0]?.groupBalance:undefined,
          validDays:coveredDays.length,totalDays:days.length,partial:coveredDays.length<days.length||days.some(day=>day.partial),
          reason:coveredDays.length?null:'缺可计算的主体日换手率'};
      });
      const ma5=movingAverage(rows.map(row=>row.value),5),ma10=movingAverage(rows.map(row=>row.value),10);
      return {...lane,rows:rows.map((row,index)=>({...row,ma5:settings.ma5?ma5[index]:null,ma10:settings.ma10?ma10[index]:null}))};
    });
  }
  const bonds=objects.filter(x=>x.kind!=='curve');
  const divisor=settings.faceUnit==='亿元'?10000:settings.faceUnit==='万元'?1:100;
  const groups=settings.stacked&&settings.metric==='face'?by(bonds,x=>x.issuer):by(bonds,x=>x.id);
  return [...groups].map(([id,members])=>{
    const rows=buckets.map(bucket=>{
      const parts=members.map(item=>{
        const market=item.market||item.code?.split('.').at(-1);
        const open=new Set(data.calendar?.[market]||[]), closed=new Set(data.closedCalendar?.[market]||[]);
        const facts=(data.quantities||[]).filter(row=>row.id===item.id&&row.date>=bucket.start&&row.date<=bucket.end&&!closed.has(row.date));
        const applicable=[...new Set([...bucket.days.filter(day=>open.has(day)),...facts.filter(row=>!open.has(row.date)).map(row=>row.date)])].sort();
        const result=aggregatePeriod({...bucket,days:applicable},facts,applicable,settings.metric);
        const value=settings.metric==='face'&&finite(result.value)?result.value/divisor:result.value;
        return {id:item.id,name:item.name,value,original:value,face:settings.metric==='face'?value:null,
          validDays:result.validDays,totalDays:result.totalDays,sourceRefs:result.sourceRefs,
          reason:result.value===null?'缺少有效日数据':result.partial?'部分覆盖':null};
      });
      const values=parts.map(p=>p.value).filter(finite);
      return {date:bucket.date,start:bucket.start,end:bucket.end,tradingDays:bucket.days.length,truncated:bucket.truncated,
        value:values.length?values.reduce((a,b)=>a+b,0):null,parts,covered:values.length,totalMembers:members.length};
    });
    const ma5=movingAverage(rows.map(r=>r.value),5),ma10=movingAverage(rows.map(r=>r.value),10);
    return {id,metric:settings.metric,stacked:settings.stacked&&settings.metric==='face',members,
      label:settings.stacked&&settings.metric==='face'?members[0].issuer:members[0].name+' · '+members[0].id,
      rows:rows.map((r,i)=>({...r,ma5:settings.ma5?ma5[i]:null,ma10:settings.ma10?ma10[i]:null}))};
  });
}

