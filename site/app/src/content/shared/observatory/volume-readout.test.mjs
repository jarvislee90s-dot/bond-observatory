import test from 'node:test';
import assert from 'node:assert/strict';
import {relativeVolumeDetails,issuerContributions,turnover} from './quantity.js';
test('valid observations stay in the window while strict requires all dates',()=>{
 const values=[...Array(15).fill(10),null,...Array(4).fill(10),20];
 assert.equal(relativeVolumeDetails(values,20)[20].value,null);
 assert.deepEqual(relativeVolumeDetails(values,20,'valid')[20],{value:2,count:19,window:20,reason:null});
 assert.equal(relativeVolumeDetails([0,0,3],2)[2].reason,'基期均量为零');
});
test('partial face coverage and confirmed zero remain distinct from missing',()=>{
 assert.deepEqual(issuerContributions([{face:100},{face:null}],'face'),{segments:[100,null],total:100,covered:1});
 assert.equal(issuerContributions([{face:null},{face:null}],'face'),null);
 assert.equal(issuerContributions([{face:0}],'face').total,0);
 assert.equal(turnover(100,null),null);
});

import {periodVolumeLanes,volumeLanes} from './viewModel.js';

test('issuer turnover uses the same-day total balance for each stacked segment',()=>{
 const days=['2026-11-20','2026-11-23'], [start,end]=days;
 const bonds=[{id:'A',issuer:'X',market:'IB'},{id:'B',issuer:'X',market:'IB'}];
 const data={calendar:{IB:days},quantities:[{id:'A',date:start,face:100,balance:1000},
  {id:'B',date:start,face:200,balance:3000},{id:'A',date:end,face:200,balance:2000},
  {id:'B',date:end,face:400,balance:2000}]};
 const settings={metric:'turnover',stacked:true,faceUnit:'万元'};
 const [daily]=volumeLanes(data,bonds,settings,start,end);
 assert.deepEqual(daily.rows.map(row=>row.value),[7.5,15]);
 assert.deepEqual(daily.rows[0].parts.map(part=>part.value),[2.5,5]);
 assert.equal(daily.rows[0].groupBalance,4000);
 const [period]=periodVolumeLanes(data,bonds,settings,[{start,end,date:end,days}]);
 assert.equal(period.rows[0].value,22.5);
 assert.deepEqual(period.rows[0].parts.map(part=>part.value),[7.5,15]);
 data.quantities[1].face=null;
 const [partial]=volumeLanes(data,bonds,settings,start,start);
 assert.equal(partial.rows[0].value,2.5);
 assert.equal(partial.rows[0].partial,true);
 assert.equal(partial.rows[0].parts[1].value,null);
 data.quantities[1].balance=null;
 const [missing]=volumeLanes(data,bonds,settings,start,start);
 assert.equal(missing.rows[0].value,null);
 assert.equal(missing.rows[0].reason,'缺主体存量');
});
test('face stacks report coverage while missing balance only blocks turnover',()=>{
 const objects=[{id:'A',market:'IB',issuer:'X'},{id:'B',market:'IB',issuer:'X'}];
 const date='2024-01-02';
 const data={calendar:{IB:[date]},quantities:[{id:'A',date,face:100,balance:null},{id:'B',date,face:300,balance:1000}]};
 const read=(metric)=>volumeLanes(data,objects,{metric,stacked:true,window:20},date,date);
 assert.equal(read('face')[0].rows[0].value,4);
 data.quantities[1].face=null;
 assert.equal(read('face')[0].rows[0].value,1);
 assert.equal(read('face')[0].rows[0].covered,1);
 assert.equal(read('turnover')[0].rows[0].value,null);
 data.quantities[0].face=null;
 assert.equal(read('face')[0].rows[0].value,null);
});
test('valid mode requires a full window and at least min(5, window) observations',()=>{
 assert.equal(relativeVolumeDetails([10,10,10,10,20],5,'valid')[4].reason,'基期有效日数不足');
 assert.equal(relativeVolumeDetails([10,null,10,10,null,20],5,'valid')[5].reason,'基期有效日数不足');
 assert.equal(relativeVolumeDetails([10,10,20],2,'valid')[2].value,2);
 assert.equal(relativeVolumeDetails([10,10,null],2,'valid')[2].reason,'缺当日成交面额');
});
test('metric-specific reasons and baseline details follow the selected metric',()=>{
 const date='2024-01-02', objects=[{id:'A',market:'IB',issuer:'X'}];
 const data={calendar:{IB:[date]},quantities:[{id:'A',date,face:100}]};
 const part=metric=>volumeLanes(data,objects,{metric,window:20},date,date)[0].rows[0].parts[0];
 assert.equal(part('turnover').reason,'缺存量');
 assert.equal(part('turnover').relativeInfo,null);
 assert.equal(part('relative').reason,'基期有效日数不足');
 assert.equal(part('relative').relativeInfo.window,20);
 assert.equal(part('face').reason,null);
});
