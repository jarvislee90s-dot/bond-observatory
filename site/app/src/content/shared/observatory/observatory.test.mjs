import {remainingAt} from './selection.js';
import test from 'node:test';
import assert from 'node:assert/strict';
import {boxSummary,finite,pchipSeries,pickObservation,referenceYield,spreadBP} from './calculation.js';
import {issuerContributions,movingAverage,relativeVolume,turnover} from './quantity.js';
import {localAnchors,marketSeries,priceReadout,readRuler,rulerAuditRows,volumeLanes,volumeUnit} from './viewModel.js';
import {shardAdapter} from './shardAdapter.js';
import {createHash} from 'node:crypto';

test('unknown quantities interrupt rolling windows and zero remains a value',()=>{
  assert.deepEqual(movingAverage([10,0,20,30,null,50],2),[null,5,10,25,null,null]);
  assert.deepEqual(relativeVolume([10,0,20,30],2),[null,null,4,3]);
  assert.equal(relativeVolume([0,0,10],2)[2],null);
  assert.equal(turnover(10,1000),1);
  assert.equal(turnover(10,null),null);
  assert.deepEqual(issuerContributions([{face:10,balance:100},{face:20,balance:900}],'turnover'),{total:3,segments:[1,2]});
});

test('valuation and curve interpolation respect quote day and tenor range',()=>{
  const date='2020-11-11';
  const nodes=[{date,tenor:1,value:2},{date,tenor:5,value:4}];
  assert.equal(referenceYield(nodes,date,3),3);
  assert.equal(referenceYield(nodes,date,6),null);
  assert.equal(referenceYield(nodes,'2020-11-12',3),null);
  assert.ok(Math.abs(spreadBP(3.20,2.85)-35)<1e-9);
  assert.equal(boxSummary([1,2,3]),null);
  assert.equal(boxSummary([1,2,3,4]).median,2.5);
  assert.deepEqual(boxSummary([1,1,1,2,100]).outliers,[100]);
  assert.equal(boxSummary([1,1,1,2,100]).max,2);
});

test('PCHIP divides gaps and regime breaks before calculating slopes',()=>{
  const p=pchipSeries([{date:'2025-01-01',value:0,termRegimeId:'a'},{date:'2025-01-11',value:10,termRegimeId:'a'},
    {date:'2025-04-11',value:1000,termRegimeId:'a'},{date:'2025-04-12',value:20,termRegimeId:'b'}],30);
  assert.equal(p.evaluate('2025-01-06'),5);
  assert.equal(p.evaluate('2025-02-01'),null);
  assert.equal(p.segments.length,3);
});

test('ruler uses the daily trade median and leaves absent valuations missing',()=>{
  const rows=[1,3].map(price=>({id:'A',date:'2020-11-11',kind:'trade',price,basis:'成交',termRegimeId:'a'}));
  rows.push({id:'A',date:'2020-11-10',kind:'valuation',price:4,basis:'独立估值'});
  const result=marketSeries({observations:rows},[{id:'A'}],
    {metric:'price',showTrades:true,showValues:true,mode:'scatter'},'2020-11-09','2020-11-12');
  assert.equal(readRuler(result,'A|trade|成交','2020-11-11','price').value,2);
  assert.equal(readRuler(result,'A|valuation|独立估值','2020-11-11','price').value,null);
});

test('a numeric source yield and tenor do not imply eligibility for spreads',()=>{
  const date='2020-11-11';
  const observations=[{id:'A',date,kind:'trade',basis:'成交',yieldPct:5,tenor:3}];
  const curveNodes=[{family:'ref',date,tenor:3,value:3}];
  const settings={metric:'spread',family:'ref',showTrades:true,mode:'scatter'};
  const read=()=>marketSeries({observations,curveNodes},[{id:'A'}],settings,date,date)[0].points;
  assert.deepEqual(read(),[]);
  observations[0].spreadEligible=true;
  assert.equal(read()[0].value,200);
});

test('a missing open day is retained in the visible volume lane',()=>{
  const data={calendar:{IB:['2020-11-09','2020-11-10','2020-11-11']},
    quantities:[{id:'A',date:'2020-11-09',face:0,balance:100},{id:'A',date:'2020-11-11',face:2,balance:100}]};
  const lanes=volumeLanes(data,[{id:'A',market:'IB'}],{metric:'turnover',window:2},'2020-11-09','2020-11-11');
  assert.deepEqual(lanes[0].rows.map(r=>r.value),[0,null,2]);
});

test('face lanes display in millions of yuan while turnover keeps its ratio',()=>{
  const days=['2025-02-03','2025-02-04','2025-02-05','2025-02-06','2025-02-07'];
  const faces=[100,200,0,300,400];
  const objects=[{id:'A',market:'IB'}];
  const settings={metric:'face',window:5,ma5:true};
  const quantities=days.map((date,i)=>({id:'A',date,face:faces[i],balance:10000}));
  const build=rows=>volumeLanes({calendar:{IB:days},quantities:rows},objects,settings,days[0],days.at(-1))[0];
  const lanes=build(quantities);
  assert.deepEqual(lanes.rows.map(r=>r.value),[1,2,0,3,4]);
  assert.deepEqual(lanes.rows.map(r=>r.parts[0].original),[1,2,0,3,4]);
  assert.deepEqual(lanes.rows.map(r=>r.parts[0].value),[1,2,0,3,4]);
  assert.equal(lanes.rows.at(-1).ma5,2);
  const gap=build(quantities.filter(row=>row.date!==days[2]));
  assert.equal(gap.rows[2].value,null);
  assert.equal(gap.rows.at(-1).ma5,null);
  assert.equal(volumeUnit('face'),'百万元');
  assert.equal(volumeLanes({calendar:{IB:days},quantities},objects,{metric:'turnover',window:5},days[0],days.at(-1))[0].rows[0].value,1);
});

test('versioned loader reads the selected group only and rejects altered bytes',async()=>{
  const date='2020-11-11';
  const body=JSON.stringify({version:'v1',observations:[{id:'A',date,price:25.8116},{id:'B',date,price:7}]});
  const checksum=createHash('sha256').update(body).digest('hex');
  const manifest={version:'v1',catalog:[{id:'A',shardKey:'a'},{id:'B',shardKey:'b'}],families:[],
    shards:[{year:2020,group:'a',path:'data/a.json',sha256:checksum},{year:2020,group:'b',path:'data/b.json',sha256:checksum}]};
  const calls=[];
  const adapter=shardAdapter(manifest,async path=>{calls.push(path);return new Response(body)});
  const request={ids:['A'],start:date,end:date,warmupDays:0};
  assert.deepEqual((await adapter.loadSelection(request)).observations,[{id:'A',date,price:25.8116}]);
  assert.deepEqual(calls,['./data/a.json']);
  await assert.rejects(shardAdapter(manifest,async()=>new Response(body+' ')).loadSelection(request),/hash mismatch/);
});

test('relative volume remains per bond when stacked is requested',()=>{
  const days=['2024-09-23','2024-09-24','2024-09-25'];
  const objects=[{id:'A',market:'IB',issuer:'同一主体'},{id:'B',market:'IB',issuer:'同一主体'}];
  const quantities=objects.flatMap(item=>days.map((date,i)=>({id:item.id,date,face:[100,200,300][i]})));
  const lanes=volumeLanes({calendar:{IB:days},quantities},objects,{metric:'relative',window:2,stacked:true},days[0],days.at(-1));
  assert.equal(lanes.length,2);
  assert.equal(lanes[0].rows[2].value,2);
});

test('a known missing curve node blocks interpolation across that node',()=>{
  const date='2025-02-05';
  const data={curveTenors:{gov:[1,3,5]},curveNodes:[{date,family:'gov',tenor:1,value:1},{date,family:'gov',tenor:5,value:2}],
    observations:[{id:'A',date,kind:'trade',basis:'已核口径',yieldPct:3,tenor:2,spreadEligible:true}]};
  assert.deepEqual(marketSeries(data,[{id:'A'}],{metric:'spread',family:'gov',showTrades:true,mode:'scatter'},date,date)[0].points,[]);
});

test('only selected candidate yield is shown, without raw fallback',()=>{
  const date='2025-02-05';
  const point={id:'A',date,kind:'trade',source:{来源YTM:0,字段状态:{ytm:'valid'}}};
  const read=()=>marketSeries({observations:[point]},[{id:'A'}],{metric:'yield',showTrades:true,mode:'scatter'},date,date);
  assert.equal(read()[0].points.length,0);
  point.yieldBasis='YTM'; point.yieldPct=0;
  assert.equal(read()[0].points[0].value,0);
});

 test('candidate reference dates respect issuance and exits',()=>{ assert.ok(remainingAt({activeFrom:'2020-01-01',referenceDate:'2030-01-01'},'2025-12-31')>0); assert.equal(remainingAt({activeFrom:'2026-01-01',referenceDate:'2030-01-01'},'2025-12-31'),null); assert.equal(remainingAt({activeFrom:'2020-01-01',referenceDate:'2030-01-01',exitBy:'2024-12-31'},'2025-12-31'),null); });

test('conflicting maturity is unavailable during uncertain interval',()=>{ const o={activeFrom:'2020-01-01',referenceDate:'2026-12-15',maturityConflict:{uncertainFrom:'2025-12-15',uncertainThrough:'2026-01-26'}}; assert.equal(remainingAt(o,'2025-12-31'),null); assert.ok(remainingAt(o,'2026-01-27')>0); });
test('dated maturity revision respects known date and exit date',()=>{ const o={activeFrom:'2022-01-01',referenceDate:'2025-12-15',maturityConflict:{uncertainFrom:'2025-12-15',uncertainThrough:'2026-01-26'},historicalTerms:[{validFrom:'2026-01-27',knownAt:'2026-01-27',maturityDate:'2026-12-15'}]}; assert.equal(remainingAt(o,'2026-01-26'),null); assert.ok(remainingAt(o,'2026-01-27')>0); assert.equal(remainingAt({...o,exitDate:'2026-02-01'},'2026-02-01'),null); });

test('珠华成交未知条款参考段在 30 日内连接并保留估值独立',()=>{
  const dates=['2025-02-11','2025-02-25','2025-02-27','2025-03-10','2025-03-11','2025-03-12','2025-03-25','2025-04-22'];
  const observations=dates.map((date,i)=>({id:'珠华',date,kind:'trade',basis:'DM YTE',price:100+i}));
  observations.push({id:'珠华',date:dates[0],kind:'valuation',basis:'Wind',price:99});
  const series=marketSeries({observations,curveNodes:[]},[{id:'珠华'}],{metric:'price',showTrades:true,showValues:true,interpolate:true,maxGap:30,mode:'median'},dates[0],dates.at(-1));
  const trade=series.find(s=>s.kind==='trade'), valuation=series.find(s=>s.kind==='valuation');
  assert.equal(trade.pchip.segments.length,1);
  assert.equal(trade.pchip.evaluate('2025-04-01')!==null,true);
  assert.equal(valuation.daily[0].value,99);
  assert.equal(valuation.pchip,null);
  assert.equal(trade.lines[0].some(p=>p.reference&&p.estimated),true);
});

test('local spline provenance contains only adjacent slope anchors',()=>{const points=Array.from({length:20},(_,i)=>({date:`2025-01-${String(i+1).padStart(2,'0')}`})); assert.deepEqual(localAnchors(points,'2025-01-10T12').map(p=>p.date),['2025-01-09','2025-01-10','2025-01-11','2025-01-12']);});
test('post exercise reference requires same day confirmed activity and known term',()=>{const o={activeFrom:'2023-08-23',referenceDate:'2026-08-25',maturityDate:'2028-08-25',activeAfterExerciseDates:['2026-09-23'],historicalTerms:[{validFrom:'2026-08-26',knownAt:'2026-09-23',referenceDate:'2028-08-25',noFurtherOptions:true}]}; assert.ok(remainingAt(o,'2026-09-23')>1);assert.equal(remainingAt(o,'2026-09-24'),null);assert.equal(remainingAt(o,'2026-09-22'),null);});

test('spread estimate requires same-day curve and ruler shares result',()=>{
 const dates=['2025-01-01','2025-01-03'];
 const observations=dates.map((date,i)=>({id:'A',date,kind:'trade',basis:'DM',yieldBasis:'YTM',yieldPct:3,tenor:2-i*2/365.25,spreadEligible:true}));
 const curveNodes=dates.concat('2025-01-02').flatMap(date=>[1,3].map(tenor=>({family:'F',date,tenor,value:2})));
 const settings={metric:'spread',family:'F',showTrades:true,interpolate:true,maxGap:30,mode:'median'};
 const build=nodes=>marketSeries({observations,curveNodes:nodes,curveTenors:{F:[1,3]}},[{id:'A'}],settings,...dates)[0];
 let s=build(curveNodes); assert.ok(Math.abs(s.estimateAt('2025-01-02').value-100)<1e-8); assert.equal(readRuler([s],s.key,'2025-01-02','spread').value,100);
 s=build(curveNodes.filter(n=>n.date!=='2025-01-02')); assert.equal(s.estimateAt('2025-01-02'),null); assert.equal(readRuler([s],s.key,'2025-01-02','spread').value,null); assert.equal(s.lines.flat().some(p=>p.date==='2025-01-02'),false);
});
test('price uses net price source rather than selected yield source',()=>{
 const date='2025-01-01', net={field:'net'}, yieldRef={field:'yte'};
 const s=marketSeries({observations:[{id:'A',date,kind:'valuation',basis:'Wind',price:101,yieldBasis:'YTE',sourceRefs:[yieldRef],source:{net_price:net}}]},[{id:'A'}],{metric:'price',showValues:true},date,date)[0];
 assert.deepEqual(s.daily[0].sourceRefs,[net]); assert.equal(s.daily[0].yieldBasis,undefined);
});

test('ruler audit row uses same-day trade median, valuation and same-day benchmark',()=>{
 const date='2025-03-21';
 const observations=[
  {id:'A',date,kind:'trade',basis:'DM 来源 · YTM',yieldBasis:'YTM',yieldPct:3.2,tenor:3,spreadEligible:true,sourceRefs:[{字段:'a'}]},
  {id:'A',date,kind:'trade',basis:'DM 来源 · YTM',yieldBasis:'YTM',yieldPct:3.6,tenor:3,spreadEligible:true,sourceRefs:[{字段:'b'}]},
  {id:'A',date,kind:'dailySummary',basis:'Wind 日成交均价',price:3.4},
  {id:'A',date,kind:'valuation',basis:'Wind 独立估值 · YTM',yieldBasis:'YTM',yieldPct:3.5,tenor:3,sourceRefs:[{字段:'v'}]},
 ];
 const data={observations,curveNodes:[1,3,5].map(tenor=>({family:'F',date,tenor,value:tenor===3?2.5:tenor/10+2,source:{file:'c.json',row:7+tenor}})),curveTenors:{F:[1,3,5]}};
 const objects=[{id:'A',name:'甲债',activeFrom:'2022-03-21',referenceDate:'2028-03-21'}];
 const [row]=rulerAuditRows(data,objects,{metric:'yield',family:'F',showTrades:true,showValues:true,mode:'scatter'},date);
 assert.equal(row.id,'A');
 assert.equal(row.name,'甲债');
 assert.equal(row.date,date);
 assert.ok(Math.abs(row.remainingYears-3)<0.01);
 assert.equal(row.basis,'YTM');
 assert.equal(row.tradeCount,2);
 assert.ok(Math.abs(row.trade.value-3.4)<1e-9);
 assert.equal(row.trade.status,'observed');
 assert.equal(row.trade.unit,'%');
 assert.deepEqual(row.trade.sourceRefs,[{字段:'a'},{字段:'b'}]);
 assert.ok(Math.abs(row.valuation.value-3.5)<1e-9);
 assert.equal(row.valuation.status,'observed');
 assert.equal(row.valuation.unit,'%');
 assert.equal(row.benchmarkYieldPct,2.5);
 assert.deepEqual(row.benchmarkSources,[{file:'c.json',row:8},{file:'c.json',row:10},{file:'c.json',row:12}]);
 assert.equal(row.status,'观测');
});

test('ruler audit keeps a daily-summary-only day empty with null benchmark',()=>{
 const rows=[{id:'A',date:'2025-03-24',kind:'dailySummary',basis:'Wind 日成交均价',price:3.3}];
 const [row]=rulerAuditRows({observations:rows},[{id:'A',name:'甲债',activeFrom:'2022-03-21',referenceDate:'2028-03-21'}],
  {metric:'yield',family:'F',showTrades:true,showValues:true},'2025-03-24');
 assert.equal(row.tradeCount,0);
 assert.deepEqual(row.trade,{value:null,status:'missing',unit:'%',sourceRefs:[],reason:'当日无逐笔成交',benchmarkTenor:null,benchmarkYieldPct:null,benchmarkSources:[],benchmarkUsable:0,benchmarkTenorCount:0,records:[]});
 assert.deepEqual(row.valuation,{value:null,status:'missing',unit:'%',sourceRefs:[],reason:'当日无独立估值',benchmarkTenor:null,benchmarkYieldPct:null,benchmarkSources:[],benchmarkUsable:0,benchmarkTenorCount:0,records:[]});
 assert.equal(row.benchmarkYieldPct,null);
 assert.deepEqual(row.benchmarkSources,[]);
 assert.equal(row.status,'缺失');
});

test('ruler audit benchmark stays null when a curve grid node is missing that day',()=>{
 const date='2025-03-21';
 const data={curveTenors:{F:[1,3,5]},curveNodes:[{family:'F',date,tenor:1,value:2},{family:'F',date,tenor:5,value:2.6}],
  observations:[{id:'A',date,kind:'trade',basis:'DM 来源 · YTM',yieldBasis:'YTM',yieldPct:3.2,tenor:3,spreadEligible:true}]};
 const [row]=rulerAuditRows(data,[{id:'A',name:'甲债'}],{metric:'yield',family:'F',showTrades:true,showValues:true},date);
 assert.equal(row.tradeCount,1);
 assert.equal(row.benchmarkYieldPct,null);
});

test('ruler audit splits rows per yield basis with per-basis counts',()=>{
 const date='2025-03-21';
 const observations=[
  {id:'A',date,kind:'trade',basis:'DM 来源 · YTM',yieldBasis:'YTM',yieldPct:3.2,tenor:3},
  {id:'A',date,kind:'trade',basis:'DM 来源 · YTM',yieldBasis:'YTM',yieldPct:3.4,tenor:3},
  {id:'A',date,kind:'trade',basis:'DM 来源 · YTE',yieldBasis:'YTE',yieldPct:2.9,tenor:1},
  {id:'A',date,kind:'valuation',basis:'Wind 独立估值 · YTM',yieldBasis:'YTM',yieldPct:3.3,tenor:3},
 ];
 const data={observations,curveNodes:[1,3,5].map(tenor=>({family:'F',date,tenor,value:2.5})),curveTenors:{F:[1,3,5]}};
 const rows=rulerAuditRows(data,[{id:'A',name:'甲债'}],{metric:'yield',family:'F',showTrades:true,showValues:true},date);
 assert.deepEqual(rows.map(row=>row.basis),['YTM','YTE']);
 const [ytm,yte]=rows;
 assert.equal(ytm.tradeCount,2);
 assert.equal(yte.tradeCount,1);
 assert.ok(Math.abs(ytm.trade.value-3.3)<1e-9);
 assert.ok(Math.abs(yte.trade.value-2.9)<1e-9);
 assert.ok(Math.abs(ytm.valuation.value-3.3)<1e-9);
 assert.equal(yte.valuation.value,null);
 assert.equal(ytm.benchmarkYieldPct,2.5);
 assert.equal(yte.benchmarkYieldPct,2.5);
});

test('ruler audit marks a PCHIP-estimated trade while the valuation stays missing',()=>{
 const dates=['2025-03-10','2025-03-20'];
 const observations=dates.map((d,i)=>({id:'A',date:d,kind:'trade',basis:'DM 来源 · YTE',yieldBasis:'YTE',yieldPct:2+i,tenor:1,spreadEligible:true}));
 const curveNodes=['2025-03-10','2025-03-15','2025-03-20'].flatMap(d=>[1,3].map(tenor=>({family:'F',date:d,tenor,value:2})));
 const [row]=rulerAuditRows({observations,curveNodes,curveTenors:{F:[1,3]}},[{id:'A',name:'甲债'}],
  {metric:'yield',family:'F',showTrades:true,showValues:true,interpolate:true,maxGap:30},'2025-03-15');
 assert.equal(row.trade.status,'estimated');
 assert.ok(row.trade.value>2&&row.trade.value<3);
 assert.equal(row.valuation.status,'missing');
 assert.deepEqual(row.valuation.sourceRefs,[]);
 assert.equal(row.status,'PCHIP 估算');
});

test('visible curve objects render series in every metric without reference errors',()=>{
 const date='2025-03-21';
 const data={curveTenors:{F:[1,3]},curveNodes:[{family:'F',date,tenor:1,value:2,source:{file:'c.json',row:7}},{family:'F',date,tenor:3,value:2.5,source:{file:'c.json',row:8}}],
  observations:[{id:'A',date,kind:'trade',basis:'DM 来源 · YTM',yieldBasis:'YTM',yieldPct:3,tenor:3,spreadEligible:true}]};
 const objects=[{id:'A',name:'甲债'},{id:'curve-F-1',kind:'curve',family:'F',tenor:1}];
 const findCurve=settings=>marketSeries(data,objects,{family:'F',showTrades:true,mode:'scatter',...settings},date,date).find(s=>s.kind==='curve');
 const yieldCurve=findCurve({metric:'yield'});
 assert.equal(yieldCurve.points.length,1);
 assert.equal(yieldCurve.points[0].value,2);
 assert.deepEqual(yieldCurve.points[0].source,[{file:'c.json',row:7},{file:'c.json',row:8}]);
 const spreadCurve=findCurve({metric:'spread'});
 assert.equal(spreadCurve.points.length,1);
 assert.equal(spreadCurve.points[0].value,0);
 const priceCurve=findCurve({metric:'price'});
 assert.deepEqual(priceCurve.points,[]);
});

test('price readout keeps a uniform field contract when no series applies',()=>{
 // With both sources off (or a curve member in price mode) no series exists at all; the readout
 // must still render "missing" rows carrying the same field shape as observed rows — the chart
 // renderer reads row.point/row.anchors unconditionally, so a missing field crashes the page.
 const settings={metric:'yield',showTrades:false,showValues:false};
 const [row]=priceReadout([],[{id:'A',name:'甲债'}],{observations:[]},settings,'2025-04-22');
 assert.equal(row.status,'missing');
 assert.ok(row.reason);
 assert.equal(row.value,null);
 assert.equal(row.point,null);
 assert.deepEqual(row.anchors,[]);
 assert.equal(row.tenorSource,null);
 const [curveRow]=priceReadout([],[{id:'C',kind:'curve',name:'曲线'}],{observations:[]},{metric:'price',showTrades:false,showValues:false},'2025-04-22');
 assert.equal(curveRow.status,'missing');
 assert.equal(curveRow.value,null);
 assert.equal(curveRow.point,null);
 assert.deepEqual(curveRow.anchors,[]);
});

test('ruler audit keeps known bases and same-day benchmarks in price mode',()=>{
 const date='2025-04-22';
 const observations=[
  {id:'A',date,kind:'trade',basis:'DM 来源 · YTE',yieldBasis:'YTE',yieldPct:2.9,price:99.2,tenor:1,spreadEligible:true},
  {id:'A',date,kind:'valuation',basis:'Wind 独立估值 · YTE',yieldBasis:'YTE',yieldPct:3.1,price:98.8,tenor:3},
 ];
 const data={observations,curveNodes:[{family:'F',date,tenor:1,value:2.62,source:{file:'c.json',row:8}},{family:'F',date,tenor:3,value:2.72,source:{file:'c.json',row:9}}],curveTenors:{F:[1,3]}};
 const [row]=rulerAuditRows(data,[{id:'A',name:'甲债'}],{metric:'price',family:'F',showTrades:true,showValues:true},date);
 assert.equal(row.basis,'YTE');
 assert.ok(Math.abs(row.trade.value-99.2)<1e-9);
 assert.equal(row.trade.unit,'元');
 assert.ok(Math.abs(row.trade.benchmarkYieldPct-2.62)<1e-9);
 assert.equal(row.trade.benchmarkTenor,1);
 assert.deepEqual(row.trade.benchmarkSources,[{file:'c.json',row:8},{file:'c.json',row:9}]);
 assert.ok(Math.abs(row.valuation.benchmarkYieldPct-2.72)<1e-9);
 assert.equal(row.valuation.benchmarkTenor,3);
 assert.ok(Math.abs(row.benchmarkYieldPct-2.62)<1e-9);
 const noNode=rulerAuditRows({observations,curveNodes:[],curveTenors:{F:[1,3]}},[{id:'A',name:'甲债'}],{metric:'price',family:'F',showTrades:true,showValues:true},date)[0];
 assert.equal(noNode.trade.benchmarkYieldPct,null);
 assert.equal(noNode.benchmarkYieldPct,null);
 assert.ok(noNode.reason.includes('同日基准缺失'));
});

test('ruler audit exposes per-record tenor and benchmark for aggregated cells',()=>{
 const date='2025-03-07';
 const observations=[
  {id:'A',date,kind:'trade',basis:'DM 来源 · YTM',yieldBasis:'YTM',yieldPct:3.2,tenor:2,spreadEligible:true},
  {id:'A',date,kind:'trade',basis:'DM 来源 · YTM',yieldBasis:'YTM',yieldPct:3.6,tenor:5,spreadEligible:true},
  {id:'A',date,kind:'valuation',basis:'Wind 独立估值 · YTM',yieldBasis:'YTM',yieldPct:3.4,tenor:2},
 ];
 const data={observations,curveNodes:[{family:'F',date,tenor:2,value:2.2},{family:'F',date,tenor:5,value:3.1}],curveTenors:{F:[2,5]}};
 const objects=[{id:'A',name:'甲债'}];
 const [row]=rulerAuditRows(data,objects,{metric:'yield',family:'F',showTrades:true,showValues:true},date);
 assert.equal(row.tradeCount,2);
 assert.ok(Math.abs(row.trade.value-3.4)<1e-9);
 assert.deepEqual(row.trade.records.map(r=>r.tenor),[2,5]);
 assert.deepEqual(row.trade.records.map(r=>r.basis),['YTM','YTM']);
 assert.ok(Math.abs(row.trade.records[0].benchmarkYieldPct-2.2)<1e-9);
 assert.ok(Math.abs(row.trade.records[1].benchmarkYieldPct-3.1)<1e-9);
 assert.ok(Math.abs(row.valuation.records[0].benchmarkYieldPct-2.2)<1e-9);
 // 同一套记录沿用现有利差计算：逐笔利差 (3.2−2.2)×100=100、(3.6−3.1)×100=50，中位数 75
 const [spreadRow]=rulerAuditRows(data,objects,{metric:'spread',family:'F',showTrades:true,showValues:true},date);
 assert.ok(Math.abs(spreadRow.trade.value-75)<1e-9);
 assert.ok(Math.abs((3.2-spreadRow.trade.records[0].benchmarkYieldPct)*100-100)<1e-9);
 assert.ok(Math.abs((3.6-spreadRow.trade.records[1].benchmarkYieldPct)*100-50)<1e-9);
});

test('dense scatter picking finds the nearest observation on both sides of the dense threshold',()=>{
 // 1500 points stay on the plain-mark side, 1501 cross into the dense batch path — the mouse
 // picker must resolve the actual observation in either regime and return null off-data.
 const build=length=>Array.from({length},(_,i)=>{
   const p={id:'A',date:new Date(Date.UTC(2025,2,1+i%28)).toISOString().slice(0,10),value:i};
   return {p,x:100+i*0.5,y:200-(i%50)*2};
 });
 const sparse=build(1500), dense=build(1501);
 assert.equal(pickObservation(sparse,100,200)?.p,sparse[0].p);
 assert.equal(pickObservation(dense,100,200)?.p,dense[0].p);
 const middle=pickObservation(dense,150,103);
 assert.equal(middle?.p,dense[99].p);
 assert.ok(Math.abs(middle.x-149.5)<1e-9);
 assert.equal(pickObservation(dense,100+dense.length*0.5+50,200),null);
 assert.equal(pickObservation(dense,100,9999),null);
});

test('PCHIP estimates stay on their anchor basis and leave unmatched rows empty',()=>{
 const dates=['2025-03-10','2025-03-20'];
 const observations=dates.map((d,i)=>({id:'A',date:d,kind:'trade',basis:'DM 来源 · YTM',yieldBasis:'YTM',yieldPct:4+i,price:100-i,tenor:3,spreadEligible:true}));
 observations.push({id:'A',date:'2025-03-15',kind:'valuation',basis:'Wind 独立估值 · YTE',yieldBasis:'YTE',yieldPct:3.1,price:99,tenor:3});
 const data={observations,curveNodes:[{family:'F',date:'2025-03-10',tenor:3,value:2},{family:'F',date:'2025-03-20',tenor:3,value:2}],curveTenors:{F:[3]}};
 const objects=[{id:'A',name:'甲债'}];
 const settings={metric:'yield',family:'F',showTrades:true,showValues:true,interpolate:true,maxGap:30,mode:'scatter'};
 const rows=rulerAuditRows(data,objects,settings,'2025-03-15');
 const ytm=rows.find(r=>r.basis==='YTM'), yte=rows.find(r=>r.basis==='YTE');
 assert.ok(ytm&&yte);
 assert.equal(ytm.trade.status,'estimated');
 assert.ok(Math.abs(ytm.trade.value-4.5)<1e-9);
 // YTE 行没有同口径锚点：不得把 YTM 的插值重复填入，留空
 assert.equal(yte.trade.status,'missing');
 assert.equal(yte.trade.value,null);
 assert.equal(yte.valuation.status,'observed');
 assert.ok(Math.abs(yte.valuation.value-3.1)<1e-9);
 // 净价模式：正确口径的净价插值仍在 YTM 行可见，同样不进入 YTE 行
 const priceRows=rulerAuditRows(data,objects,{...settings,metric:'price'},'2025-03-15');
 const pytm=priceRows.find(r=>r.basis==='YTM'), pyte=priceRows.find(r=>r.basis==='YTE');
 assert.equal(pytm.trade.status,'estimated');
 assert.ok(Math.abs(pytm.trade.value-99.5)<1e-9);
 assert.equal(pyte.trade.status,'missing');
});

test('ruler audit benchmark coverage counts every usable record',()=>{
 const date='2025-03-21';
 const observations=[
  {id:'A',date,kind:'trade',basis:'DM 来源 · YTM',yieldBasis:'YTM',yieldPct:3,tenor:1,spreadEligible:true},
  {id:'A',date,kind:'trade',basis:'DM 来源 · YTM',yieldBasis:'YTM',yieldPct:3,tenor:2,spreadEligible:true},
 ];
 const curveNodes=[{family:'F',date,tenor:1,value:2},{family:'F',date,tenor:2,value:2.5}];
 const data={observations,curveNodes,curveTenors:{F:[1,2]}};
 const objects=[{id:'A',name:'甲债'}];
 // 两笔收益率均 3%，基准 2%/2.5%：中位利差 75 BP，全部有效 → 无缺失提示，第二笔计入有效数
 const [row]=rulerAuditRows(data,objects,{metric:'spread',family:'F',showTrades:true,showValues:true},date);
 assert.ok(Math.abs(row.trade.value-75)<1e-9);
 assert.equal(row.trade.benchmarkYieldPct,2);
 assert.equal(row.trade.benchmarkUsable,2);
 assert.equal(row.trade.benchmarkTenorCount,2);
 assert.equal(row.reason,null);
 // 成交有基准、估值有期限但缺基准：行级合并统计 → 部分缺失
 const data2={observations:[...observations,
   {id:'A',date,kind:'valuation',basis:'Wind 独立估值 · YTM',yieldBasis:'YTM',yieldPct:2.8,tenor:5}],
   curveNodes,curveTenors:{F:[1,2]}};
 const [row2]=rulerAuditRows(data2,objects,{metric:'yield',family:'F',showTrades:true,showValues:true},date);
 assert.ok(Math.abs(row2.trade.benchmarkYieldPct-2)<1e-9);
 assert.equal(row2.valuation.benchmarkYieldPct,null);
 assert.ok(row2.reason&&row2.reason.includes('部分记录缺同日基准'));
 // 全无同日基准 → 缺失
 const noNode=rulerAuditRows({observations,curveNodes:[],curveTenors:{F:[1,2]}},[{id:'A',name:'甲债'}],
  {metric:'yield',family:'F',showTrades:true,showValues:true},date)[0];
 assert.equal(noNode.trade.benchmarkYieldPct,null);
 assert.ok(noNode.reason&&noNode.reason.includes('同日基准缺失'));
 // 首笔不符合利差计算条件：代表基准来自实际参与计算的记录
 const o3=[
  {id:'A',date,kind:'trade',basis:'DM 来源 · YTM',yieldBasis:'YTM',yieldPct:3.4,tenor:1,spreadEligible:false},
  {id:'A',date,kind:'trade',basis:'DM 来源 · YTM',yieldBasis:'YTM',yieldPct:3,tenor:2,spreadEligible:true},
 ];
 const [row3]=rulerAuditRows({...data,observations:o3},objects,{metric:'spread',family:'F',showTrades:true,showValues:true},date);
 assert.ok(Math.abs(row3.trade.value-50)<1e-9);
 assert.ok(Math.abs(row3.trade.benchmarkYieldPct-2.5)<1e-9);
 assert.equal(row3.trade.benchmarkTenor,2);
 assert.equal(row3.trade.benchmarkUsable,1);
});

test('net-price interpolation with unknown anchor bases stays unattributed',()=>{
 // 2120064.IB 2026-05-16 形态：四个锚点里三个口径未知、一个 YTE —— 未知口径必须保留在参与
 // 集合中，插值不得归入 YTE 行（旧代码 filter(Boolean) 吞掉未知口径后误填 YTE 行）。
 const rows=[
  {id:'A',date:'2026-05-14',kind:'trade',basis:'DM 来源',price:100.4,tenor:3,spreadEligible:true},
  {id:'A',date:'2026-05-15',kind:'trade',basis:'DM 来源',price:100.45,tenor:3,spreadEligible:true},
  {id:'A',date:'2026-05-18',kind:'trade',basis:'DM 来源',yieldBasis:'YTE',yieldPct:2.9,price:100.55,tenor:3,spreadEligible:true},
  {id:'A',date:'2026-05-19',kind:'trade',basis:'DM 来源',price:100.6,tenor:3,spreadEligible:true},
 ];
 const curveNodes=[{family:'F',date:'2026-05-14',tenor:3,value:2},{family:'F',date:'2026-05-19',tenor:3,value:2}];
 const data={observations:rows.map(r=>({...r})),curveNodes,curveTenors:{F:[3]}};
 const objects=[{id:'A',name:'恒丰银行永续债'}];
 const settings={metric:'price',family:'F',showTrades:true,showValues:false,interpolate:true,maxGap:30,mode:'scatter'};
 const priceRows=rulerAuditRows(data,objects,settings,'2026-05-16');
 const yte=priceRows.find(x=>x.basis==='YTE');
 assert.ok(yte);
 assert.equal(yte.trade.status,'missing');
 assert.equal(yte.trade.value,null);
 // 同一锚点日混有已知和未知口径：同样不得归入单一已知口径
 const mixed=[...rows];
 mixed.push({id:'A',date:'2026-05-14',kind:'trade',basis:'DM 来源',yieldBasis:'YTE',yieldPct:2.8,price:100.45,tenor:3,spreadEligible:true});
 const mixedRows=rulerAuditRows({...data,observations:mixed},objects,settings,'2026-05-16');
 const mixedYte=mixedRows.find(x=>x.basis==='YTE');
 assert.equal(mixedYte.trade.status,'missing');
 // 全部锚点口径未知：同样留空（待核行）
 const allUnknown=rulerAuditRows({observations:rows.map(r=>({...r,yieldBasis:undefined})),curveNodes,curveTenors:{F:[3]}},objects,settings,'2026-05-16');
 const unknownRow=allUnknown.find(x=>x.basis==='待核');
 assert.equal(unknownRow.trade.status,'missing');
 // 插值本身仍在图上可见：估算值有限、归属为空
 const series=marketSeries({...data,observations:rows.map(r=>({...r}))},objects,settings,'2026-05-14','2026-05-19').find(x=>x.kind==='trade');
 const estimate=series.estimateAt('2026-05-16');
 assert.ok(estimate&&finite(estimate.value));
 assert.equal(estimate.yieldBasis,undefined);
});

test('spread coverage denominator excludes non-eligible records',()=>{
 // spreadEligible:false 的记录不参与利差计算：应排除在覆盖率分母之外，
 // 不得把「不参与利差」误报为「缺同日基准」（部分缺失提示）。
 const date='2025-03-21';
 const observations=[
  {id:'A',date,kind:'trade',basis:'DM 来源 · YTM',yieldBasis:'YTM',yieldPct:3.4,tenor:1,spreadEligible:false},
  {id:'A',date,kind:'trade',basis:'DM 来源 · YTM',yieldBasis:'YTM',yieldPct:3,tenor:2,spreadEligible:true},
 ];
 const data={observations,curveNodes:[{family:'F',date,tenor:2,value:2.5}],curveTenors:{F:[2]}};
 const [row]=rulerAuditRows(data,[{id:'A',name:'甲债'}],{metric:'spread',family:'F',showTrades:true,showValues:true},date);
 assert.equal(row.trade.benchmarkUsable,1);
 assert.equal(row.trade.benchmarkTenorCount,1);
 assert.equal(row.reason,null);
 assert.ok(Math.abs(row.trade.value-50)<1e-9);
});

test('net-price interpolation attributes to the bases of participating anchor records',()=>{
 const base=[
  {id:'A',date:'2025-03-10',kind:'trade',basis:'DM 来源',yieldBasis:'YTM',yieldPct:4,price:100,tenor:3,spreadEligible:true},
  {id:'A',date:'2025-03-20',kind:'trade',basis:'DM 来源',yieldBasis:'YTM',yieldPct:5,price:99,tenor:3,spreadEligible:true},
 ];
 const curveNodes=[{family:'F',date:'2025-03-10',tenor:3,value:2},{family:'F',date:'2025-03-20',tenor:3,value:2}];
 const data={observations:[...base],curveNodes,curveTenors:{F:[3]}};
 const objects=[{id:'A',name:'甲债'}];
 const settings={metric:'price',family:'F',showTrades:true,showValues:true,interpolate:true,maxGap:30,mode:'scatter'};
 const ytmCell=rows=>{const r=rows.find(x=>x.basis==='YTM'); return r?r.trade:null;};
 // 基线：同组两个 YTM 锚点 100/99 → YTM 行插值 99.5
 let priceRows=rulerAuditRows(data,objects,settings,'2025-03-15');
 assert.equal(ytmCell(priceRows).status,'estimated');
 assert.ok(Math.abs(ytmCell(priceRows).value-99.5)<1e-9);
 // (a) 锚点日加入另一来源的 YTE 净价：不同来源组，不参与本组中位 → YTM 行仍 99.5
 priceRows=rulerAuditRows({...data,observations:[...base,
   {id:'A',date:'2025-03-10',kind:'trade',basis:'DM2 来源',yieldBasis:'YTE',yieldPct:6,price:97,tenor:3,spreadEligible:true}]},objects,settings,'2025-03-15');
 assert.equal(ytmCell(priceRows).status,'estimated');
 assert.ok(Math.abs(ytmCell(priceRows).value-99.5)<1e-9);
 // (b) 同来源但净价为空的 YTE 记录：不参与有限净价中位 → 仍 99.5
 priceRows=rulerAuditRows({...data,observations:[...base,
   {id:'A',date:'2025-03-10',kind:'trade',basis:'DM 来源',yieldBasis:'YTE',yieldPct:6,price:null,tenor:3,spreadEligible:true}]},objects,settings,'2025-03-15');
 assert.ok(Math.abs(ytmCell(priceRows).value-99.5)<1e-9);
 // (c) 同来源真实参与净价中位的 YTE 记录：锚点口径混合 → 插值不得归入任一已知口径
 priceRows=rulerAuditRows({...data,observations:[...base,
   {id:'A',date:'2025-03-10',kind:'trade',basis:'DM 来源',yieldBasis:'YTE',yieldPct:6,price:98,tenor:3,spreadEligible:true}]},objects,settings,'2025-03-15');
 assert.equal(ytmCell(priceRows).status,'missing');
 assert.equal(ytmCell(priceRows).value,null);
 const yteRow=priceRows.find(x=>x.basis==='YTE');
 assert.equal(yteRow.trade.status,'missing');
 assert.equal(yteRow.trade.value,null);
});

test('ruler audit benchmark follows the records that actually participate',()=>{
 const date='2025-03-21';
 const observations=[
  {id:'A',date,kind:'trade',basis:'DM 来源 · YTM',yieldBasis:'YTM',yieldPct:3.2,tenor:3,spreadEligible:true},
  {id:'A',date,kind:'trade',basis:'DM 来源 · YTM',yieldBasis:'YTM',yieldPct:3.6,tenor:1,spreadEligible:true},
 ];
 // 网格 [1,3]，当日 3 年节点缺失：第一笔（tenor 3）无基准，第二笔（tenor 1）有可用基准
 const data={observations,curveNodes:[{family:'F',date,tenor:1,value:2}],curveTenors:{F:[1,3]}};
 const [row]=rulerAuditRows(data,[{id:'A',name:'甲债'}],{metric:'yield',family:'F',showTrades:true,showValues:true},date);
 assert.equal(row.tradeCount,2);
 assert.ok(Math.abs(row.trade.benchmarkYieldPct-2)<1e-9);
 assert.equal(row.trade.benchmarkTenor,1);
 assert.ok(row.reason&&row.reason.includes('部分记录缺同日基准'));
 // 利差列按实际参与计算的记录取中位：仅第二笔有同日基准 → (3.6−2)×100=160
 const [spreadRow]=rulerAuditRows(data,[{id:'A',name:'甲债'}],{metric:'spread',family:'F',showTrades:true,showValues:true},date);
 assert.ok(Math.abs(spreadRow.trade.value-160)<1e-9);
 // 全部缺失仍报缺失
 const noNode=rulerAuditRows({observations,curveNodes:[],curveTenors:{F:[1,3]}},[{id:'A',name:'甲债'}],
  {metric:'yield',family:'F',showTrades:true,showValues:true},date)[0];
 assert.equal(noNode.trade.benchmarkYieldPct,null);
 assert.ok(noNode.reason.includes('同日基准缺失'));
});
