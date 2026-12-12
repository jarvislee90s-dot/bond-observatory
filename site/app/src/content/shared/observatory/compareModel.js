import {dailyMedian,finite} from './calculation.js';
import {marketSeries} from './viewModel.js';

// Four original-value cells per bond; no benchmark data or family is consumed.
export function comparisonValues(data,bonds,date,{interpolate=false,maxGap=30}={}) {
 return bonds.filter(b=>b.kind!=='curve').map(bond=>{
  const basis=bond.callableFlag===true?'YTE':bond.callableFlag===false?'YTM':null;
  const all=(data.observations||[]).filter(r=>r.id===bond.id&&(r.kind==='trade'||r.kind==='valuation'));
  const cell=(kind,metric)=>{
   const field=metric==='price'?'price':'yieldPct', unit=metric==='price'?'元':'%';
   const eligible=all.filter(r=>r.kind===kind).flatMap(r=>{
    if(metric==='price') return [r];
    if(!basis) return [];
    const y=r.yields?.find(y=>y.yieldBasis===basis&&finite(y.yieldPct));
    return y?[{...r,...y}]:r.yieldBasis===basis?[r]:[];
   });
   const records=eligible.filter(r=>r.date===date&&finite(r[field]));
   const refs=rows=>rows.flatMap(r=>{
    const override=r.valuationSources?.[metric==='price'?'price':basis];
    if(override?.provider) return [{provider:override.provider}];
    if(r.kind==='valuation') return [{provider:r.basis?.startsWith('DM')?'DM 中债估值':r.basis?.startsWith('Wind')?'Wind 中债估值':r.basis||'独立估值'}];
    return metric==='price'&&r.source?.net_price?[r.source.net_price]:r.sourceRefs?.length?r.sourceRefs:r.source?[r.source]:[];
   });
   if(records.length) return {value:dailyMedian(records.map(r=>r[field])),unit,basis:metric==='yield'?basis:null,status:'observed',count:records.reduce((sum,row)=>sum+(row.tradeCount||1),0),sourceRefs:refs(records),anchors:[],reason:null};
   if(kind==='trade'&&interpolate&&(metric==='price'||basis)) {
    // All channels contribute to the same daily median before interpolation.
    const normalized=eligible.map(r=>({...r,basis:'比较成交'}));
    const settings={metric,showTrades:true,showValues:false,mode:'median',interpolate:true,maxGap};
    const item=marketSeries({observations:normalized},[bond],settings,date,date).find(s=>s.kind==='trade');
    const estimate=item?.estimateAt?.(date);
    if(estimate&&finite(estimate.value)) return {value:estimate.value,unit,basis:metric==='yield'?basis:null,status:'estimated',count:0,sourceRefs:estimate.sourceRefs||[],anchors:estimate.anchors||[],anchorDates:estimate.anchorDates||[],gapDays:estimate.gapDays,reason:null};
   }
   return {value:null,unit,basis:metric==='yield'?basis:null,status:'missing',count:0,sourceRefs:[],anchors:[],reason:metric==='yield'&&!basis?'收益率口径待核':kind==='trade'?'当日无可用成交':'当日无独立估值'};
  };
  return {id:bond.id,name:bond.name||bond.id,date,tradePrice:cell('trade','price'),valuationPrice:cell('valuation','price'),tradeYield:cell('trade','yield'),valuationYield:cell('valuation','yield')};
 });
}
export function comparisonDifference(a,b) {
 const missing=[!finite(a?.value)&&'A',!finite(b?.value)&&'B'].filter(Boolean).join('、');
 const yieldMetric=a?.unit==='%'||b?.unit==='%';
 return {value:missing?null:(a.value-b.value)*(yieldMetric?100:1),unit:yieldMetric?'BP':'元',missing:missing||null,estimated:a?.status==='estimated'||b?.status==='estimated'};
}
