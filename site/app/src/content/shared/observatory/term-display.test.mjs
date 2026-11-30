import test from 'node:test';
import assert from 'node:assert/strict';
import {exerciseBalanceStatus,formatRemaining,remainingAt,remainingLabel} from './selection.js';

test('calendar anniversaries and natural days are distinct from rounded years',()=>{
  const bond={code:'101801319.IB',interestStart:'2018-11-14',issueDate:'2018-11-01',referenceDate:'2021-11-14'};
  assert.equal(formatRemaining(bond,'2019-11-14'),'2Y');
  assert.equal(formatRemaining(bond,'2020-11-14'),'1Y');
  assert.equal(formatRemaining(bond,'2020-11-15'),'364D');
  assert.equal(formatRemaining(bond,'2019-11-15'),'2.00Y');
  assert.equal(remainingAt(bond,'2019-11-14'),731/365.25);
  assert.equal(formatRemaining(bond,'2018-11-13'),'期限待核');
});

test('legend and hover labels distinguish inactivity from unverified terms',()=>{
  const bond={interestStart:'2020-06-01',referenceDate:'2023-06-01',exitDate:'2022-06-01'};
  assert.equal(remainingLabel(bond,'2020-05-31'),'尚未起息');
  assert.equal(remainingLabel(bond,'2021-06-01'),'剩余期限 2Y');
  assert.equal(remainingLabel(bond,'2021-06-02'),'剩余期限 2.00Y');
  assert.equal(remainingLabel(bond,'2022-06-01'),'已退出');
  assert.equal(remainingLabel({activeFrom:'2020-06-01'},'2021-06-01'),'期限待核');
});

test('post-exercise balances provide evidence as of the observation date without inventing a deadline',()=>{
  const bond={interestStart:'2021-01-22',firstExerciseDate:'2026-01-22',referenceDate:'2026-01-22',maturityDate:'2028-01-22',
    postExerciseBalance:{exerciseDate:'2026-01-22',firstPositiveDate:'2026-01-26',lastPositiveDate:'2026-02-01',
      days:[['2026-01-23','no_return'],['2026-01-26','positive']]}};
  assert.equal(exerciseBalanceStatus(bond,'2026-01-23'),'unknown');
  assert.equal(remainingAt(bond,'2026-02-01'),null);
  assert.match(remainingLabel(bond,'2026-02-01'),/行权后曾有余额/);
  assert.equal(formatRemaining({...bond,noFurtherOptions:true},'2026-08-21'),'1.42Y');
  assert.equal(remainingAt({...bond,noFurtherOptions:true},'2026-01-23'),null);
  assert.equal(remainingLabel({...bond,exitDate:'2026-01-30'},'2026-02-01'),'已退出');
  const zeroDates=['2026-01-23','2026-01-26','2026-01-27','2026-01-28','2026-01-29'];
  const zero={...bond,postExerciseBalance:{exerciseDate:'2026-01-22',days:zeroDates.map(d=>[d,'zero_confirmed'])}};
  assert.equal(exerciseBalanceStatus(zero,'2026-01-28'),'unknown');
  assert.equal(exerciseBalanceStatus(zero,'2026-01-29'),'suspected_exit');
  zero.postExerciseBalance.days[4][1]='zero_unconfirmed';
  assert.equal(exerciseBalanceStatus(zero,'2026-01-29'),'unknown');
});

test('distinct verified portions stay visible and are not collapsed into a single filter tenor',()=>{
  const bond={interestStart:'2021-01-22',referenceDate:'2026-01-22',
    termPortions:{validFrom:'2026-01-22',knownAt:'2026-01-21',portions:[
      {id:'put',label:'回售展期',deadline:'2027-01-22'},
      {id:'retained',label:'未回售',deadline:'2028-01-22'}]}};
  assert.equal(remainingLabel(bond,'2026-01-01'),'剩余期限 21D');
  assert.equal(remainingLabel(bond,'2026-08-21'),'多口径 回售展期 154D / 未回售 1.42Y');
  assert.equal(remainingLabel(bond,'2026-08-21','retained'),'剩余期限 1.42Y');
  assert.equal(remainingAt(bond,'2026-08-21'),null);
});
