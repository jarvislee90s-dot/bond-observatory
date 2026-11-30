import test from 'node:test';
import assert from 'node:assert/strict';
import {pchipSeries,dateAt,time} from './calculation.js';
import {marketSeries,priceReadout} from './viewModel.js';
test('250-day cap and no extrapolation',()=>{
 const a='2020-01-01', b=dateAt(time(a)+250), c=dateAt(time(a)+251);
 const series=pchipSeries([{date:a,value:1,termRegimeId:'v'},{date:b,value:3,termRegimeId:'v'}],250);
 assert.equal(series.evaluate(dateAt(time(a)+125)),2);
 assert.equal(series.evaluate(dateAt(time(a)-1)),null);
 assert.equal(pchipSeries([{date:a,value:1},{date:c,value:3}],250).evaluate(b),null);
 assert.equal(pchipSeries([{date:a,value:1}],250).evaluate(b),null);
});
test('readout exposes adjacent anchors and gap for trade medians',()=>{
 const object={id:'A'}, settings={metric:'price',showTrades:true,showValues:true,interpolate:true,maxGap:250,mode:'scatter'};
 const observations=[{id:'A',kind:'trade',basis:'DM',date:'2020-01-01',price:1},{id:'A',kind:'trade',basis:'DM',date:'2020-01-01',price:3},{id:'A',kind:'trade',basis:'DM',date:'2020-01-11',price:4}];
 const data={observations}; const series=marketSeries(data,[object],settings,'2020-01-01','2020-01-11');
 const [row]=priceReadout(series,[object],data,settings,'2020-01-06');
 assert.equal(row.value,3); assert.deepEqual(row.anchorDates,['2020-01-01','2020-01-11']); assert.equal(row.gapDays,10); assert.equal(row.termLabel,'历史条款待核');
});
test('static Wind terms distinguish before call, after call and conflict',()=>{
 const settings={metric:'price',showTrades:true,showValues:true,interpolate:true,maxGap:250,mode:'scatter'};
 const mk=(object,dates)=>marketSeries({observations:dates.map((date,i)=>({id:object.id,kind:'trade',basis:'DM',date,price:i+1}))},[object],settings,dates[0],dates.at(-1))[0];
 const call={id:'151501.SH',interestStart:'2015-05-04',referenceDate:'2018-05-04',firstExerciseDate:'2018-05-04',maturityDate:'2020-05-04',callableFlag:true,referenceBasis:'wind_carry_plus_first_years'};
 const pre=mk(call,['2017-01-01','2017-01-11']); assert.equal(pre.daily[0].termLabel,'按静态条款'); assert.equal(pre.estimateAt('2017-01-05').reference,false);
 const post=mk({...call,id:'101901308.IB',referenceDate:'2024-09-26',firstExerciseDate:'2024-09-26',maturityDate:'2026-09-26'},['2024-09-27','2024-10-01']); assert.equal(post.daily[0].termLabel,'历史条款待核');
 const conflict=mk({...call,id:'102282715.IB',maturityConflict:{uncertainFrom:'2017-01-05',uncertainThrough:'2017-01-06'}},['2017-01-01','2017-01-11']); assert.equal(conflict.estimateAt('2017-01-05'),null);
});
test('precomputed medians and raw trades produce same interpolation',()=>{
 const settings={metric:'price',showTrades:true,showValues:true,interpolate:true,maxGap:30,mode:'scatter'};
 const object={id:'A'};
 const row=(date,price,extra={})=>({id:'A',kind:'trade',basis:'DM',date,price,...extra});
 const raw=[row('2020-01-01',1),row('2020-01-01',3),row('2020-01-11',4)];
 const pre=[row('2020-01-01',2,{summaryMetric:'price'}),row('2020-01-11',4,{summaryMetric:'price'})];
 const value=observations=>marketSeries({observations},[object],settings,'2020-01-01','2020-01-11')[0].estimateAt('2020-01-06').value;
 assert.equal(value(raw),value(pre));
});
test('stale post-call history stays pending and missing types are present',()=>{
 const object={id:'148438.SZ',activeFrom:'2023-08-23',firstExerciseDate:'2026-08-25',referenceDate:'2026-08-25',historicalTerms:[{validFrom:'2023-08-23',knownAt:'2023-08-23'},{validFrom:'2026-08-26',knownAt:'2026-09-23',maturityDate:'2028-08-25',noFurtherOptions:true}]};
 const settings={metric:'price',showTrades:true,showValues:true,interpolate:true,maxGap:30,mode:'scatter'};
 const observations=['2026-09-07','2026-09-09'].map((date,i)=>({id:object.id,kind:'trade',basis:'DM',date,price:i+1,termRegimeId:'history:2023-08-23'}));
 const series=marketSeries({observations},[object],settings,'2026-09-07','2026-09-09');
 assert.equal(series[0].estimateAt('2026-09-08').termLabel,'历史条款待核');
 const rows=priceReadout([], [{id:'101801319.IB'}],{},settings,'2020-12-31');
 assert.deepEqual(rows.map(r=>r.kind),['trade','dailySummary','valuation']);
});

test('revised history is usable only once known',()=>{
 const object={id:'148438.SZ',activeFrom:'2023-08-23',firstExerciseDate:'2026-08-25',historicalTerms:[{validFrom:'2026-08-26',knownAt:'2026-09-23',referenceDate:'2028-08-25',noFurtherOptions:true}]};
 const settings={metric:'price',showTrades:true,interpolate:true,maxGap:30,mode:'scatter'};
 const observations=['2026-09-07','2026-09-09','2026-09-24','2026-09-26'].map((date,i)=>({id:object.id,kind:'trade',basis:'DM',date,price:i+1,termRegimeId:'history:2026-08-26'}));
 const series=marketSeries({observations},[object],settings,'2026-09-07','2026-09-26')[0];
 assert.equal(series.estimateAt('2026-09-08').termLabel,'历史条款待核');
 assert.equal(series.estimateAt('2026-09-25').termLabel,'已核条款');
});
