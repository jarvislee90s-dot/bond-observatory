import test from 'node:test';
import assert from 'node:assert/strict';
import {LEGACY_BOUNDS,DEFAULT_IDS,routeFor,isValidRange,parseDateInput,boundsFor,createSharedState} from './workspaceState.js';

test('topic routes map known hashes to their tab and unknown or empty hashes to config',()=>{
  assert.equal(routeFor('#/config'),'config');
  assert.equal(routeFor('#/market'),'market');
  assert.equal(routeFor('#/chips'),'chips');
  assert.equal(routeFor('#/unknown'),'config');
  assert.equal(routeFor(''),'config');
});

test('range validation is inclusive on both ends and rejects reversed impossible or out of bounds dates',()=>{
  const bounds={first:'2025-02-01',last:'2025-05-31'};
  assert.equal(isValidRange('2025-02-01','2025-02-01',bounds),true);
  assert.equal(isValidRange('2025-03-10','2025-03-31',bounds),true);
  assert.equal(isValidRange('2025-05-31','2025-05-31',bounds),true);
  assert.equal(isValidRange('2025-03-31','2025-03-10',bounds),false);
  assert.equal(isValidRange('2025-02-30','2025-03-10',bounds),false);
  assert.equal(isValidRange('2025-01-31','2025-03-10',bounds),false);
  assert.equal(isValidRange('2025-03-10','2025-06-01',bounds),false);
  assert.equal(isValidRange('','2025-03-10',bounds),false);
});

test('malformed calendar strings are rejected instead of throwing',()=>{
  const bounds={first:'2025-02-01',last:'2025-05-31'};
  assert.equal(isValidRange('2025-13-01','2025-03-31',bounds),false);
  assert.equal(isValidRange('2025-00-01','2025-03-31',bounds),false);
  assert.equal(isValidRange('2025-03-31','2025-13-99',bounds),false);
  assert.equal(isValidRange('not-a-date','2025-03-10',bounds),false);
  assert.equal(isValidRange('2025-3-1','2025-03-10',bounds),false);
});

test('date text accepts ISO and compact input while rejecting impossible dates',()=>{
  assert.equal(parseDateInput(' 2024-02-29 '),'2024-02-29');
  assert.equal(parseDateInput('20240229'),'2024-02-29');
  assert.equal(parseDateInput('20250229'),null);
  assert.equal(parseDateInput('20241301'),null);
  assert.equal(parseDateInput(''),null);
});

test('validation bounds come from the manifest range or the wide research window fallback',()=>{
  assert.deepEqual(boundsFor({}),LEGACY_BOUNDS);
  assert.deepEqual(boundsFor({preview:true}),LEGACY_BOUNDS);
  assert.deepEqual(boundsFor({dateRange:{first:'2024-06-01',last:'2026-03-31'}}),{first:'2024-06-01',last:'2026-03-31'});
  assert.deepEqual(boundsFor({dateRange:{}}),LEGACY_BOUNDS);
});

test('default shared state keeps the six formal bonds and uses the full published range',()=>{
  const shared=createSharedState({ids:DEFAULT_IDS,bounds:{first:'1900-01-01',last:'2099-12-31'}});
  assert.deepEqual(shared.ids,DEFAULT_IDS);
  assert.equal(shared.hidden instanceof Set,true);
  assert.equal(shared.hidden.size,0);
  assert.deepEqual([shared.start,shared.end],['1900-01-01','2099-12-31']);
  const legacy=createSharedState();
  assert.deepEqual([legacy.start,legacy.end],[LEGACY_BOUNDS.first,LEGACY_BOUNDS.last]);
});
