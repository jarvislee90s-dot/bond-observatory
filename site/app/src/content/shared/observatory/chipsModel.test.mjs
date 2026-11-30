import {test} from 'node:test';
import assert from 'node:assert/strict';
import {pairChipDays,chipBins,clampChipWindow,chipExtent} from './chipsModel.js';
const ref=(field,value,file='a')=>({字段:field,值:value,file,sha256:'hash',row:field});
const price={id:'A',date:'2025-02-11',kind:'dailySummary',basis:'Wind 日成交均价',price:100.9275,source:ref('avg_price',100.9275)};
const quantity={id:'A',date:price.date,face:2000,sourceRefs:[ref('volume_face',2000)]};
const pair=(observations,quantities,start='2025-02-11',end=start)=>pairChipDays({observations,quantities},['A'],start,end);
test('pairs same-source fields once and rejects conflicts, zero and out-of-range',()=>{
  assert.equal(pair([price,price],[quantity,quantity])[0].face,2000);
  assert.equal(pair([price],[{...quantity,sourceRefs:[ref('volume_face',2000,'b')]}]).length,0);
  assert.equal(pair([price],[quantity,{...quantity,face:1}]).length,0);
  assert.equal(pair([price],[{...quantity,face:0}]).length,0);
  assert.equal(pair([price],[quantity],'2025-02-12').length,0);
});
test('manual bins stack by bond and preserve face total',()=>{
  const bins=chipBins([{id:'A',price:100.92,face:2000},{id:'B',price:100.94,face:300}],0.1);
  assert.equal(bins.length,1); assert.equal(bins[0].total,2300); assert.equal(bins[0].byId.B,300);
});
test('independent windows clamp to public range without mutating the other group',()=>{
  const first={start:'2025-02-01',end:'2025-03-01'}, second={start:'2025-03-01',end:'2025-05-31'};
  assert.deepEqual(clampChipWindow(first,'2025-02-15','2025-05-01'),{start:'2025-02-15',end:'2025-03-01'});
  assert.deepEqual(clampChipWindow(second,'2025-02-15','2025-05-01'),{start:'2025-03-01',end:'2025-05-01'});
  assert.equal(second.end,'2025-05-31');
});
test('accepts current Wind avg_price1 and rejects nonpositive price',()=>{
  assert.equal(pair([{...price,source:ref('avg_price1',price.price)}],[quantity]).length,1);
  assert.equal(pair([{...price,price:0,source:ref('avg_price1',0)}],[quantity]).length,0);
});
test('disjoint windows reset to the new public interval',()=>{
  assert.deepEqual(clampChipWindow({start:'2020-01-01',end:'2020-01-31'},'2025-01-01','2025-01-31'),{start:'2025-01-01',end:'2025-01-31'});
  assert.deepEqual(clampChipWindow({start:'2030-01-01',end:'2030-01-31'},'2025-01-01','2025-01-31'),{start:'2025-01-01',end:'2025-01-31'});
});
test('extents handle large collections',()=>{
  assert.deepEqual(chipExtent(Array.from({length:200000},(_,i)=>({price:i})),'price'),{min:0,max:199999});
});
