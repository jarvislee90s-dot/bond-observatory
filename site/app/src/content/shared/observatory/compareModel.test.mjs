import test from 'node:test';
import assert from 'node:assert/strict';
import {comparisonValues,comparisonDifference} from './compareModel.js';

test('four independent values, mixed yield basis and missing sides',()=>{
 const date='2025-01-02', bonds=[{id:'A',callableFlag:true},{id:'B',callableFlag:false}];
 const observations=[{id:'A',date,kind:'trade',price:101,yieldPct:2.4,yieldBasis:'YTE',basis:'DM',source:{channel:'DM'}},{id:'A',date,kind:'valuation',price:101,yieldPct:2.4,yieldBasis:'YTE',source:{provider:'Wind'}},{id:'B',date,kind:'trade',price:99,yieldPct:2.1,yieldBasis:'YTM',basis:'DM'},{id:'B',date,kind:'valuation',price:99,yieldPct:2.1,yieldBasis:'YTM'}];
 const [a,b]=comparisonValues({observations},bonds,date);
 for(const k of ['tradePrice','valuationPrice']) assert.equal(comparisonDifference(a[k],b[k]).value,2);
 for(const k of ['tradeYield','valuationYield']) assert.ok(Math.abs(comparisonDifference(a[k],b[k]).value-30)<1e-8);
 assert.equal(a.tradeYield.basis,'YTE'); assert.equal(b.tradeYield.basis,'YTM');
 assert.equal(comparisonDifference(a.tradePrice,{value:null}).missing,'B');
 assert.equal(comparisonDifference({value:null},b.tradePrice).missing,'A');
});

test('unknown callable status does not substitute yield and estimates retain anchors',()=>{
 const observations=['2025-03-10','2025-03-20'].map((date,i)=>({id:'A',date,kind:'trade',basis:'DM',yieldBasis:'YTE',price:100+i,yieldPct:2+i}));
 const [a,u]=comparisonValues({observations},[{id:'A',callableFlag:true},{id:'U'}],'2025-03-15',{interpolate:true,maxGap:30});
 assert.equal(a.tradeYield.status,'estimated'); assert.ok(a.tradeYield.anchors.length>=2);
 assert.equal(u.tradeYield.value,null);
});
