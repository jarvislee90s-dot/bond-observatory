import test from 'node:test';
import assert from 'node:assert/strict';
import {valuationPaths} from './valuationLines.js';

test('verified source changes join consecutive market days only',()=>{
  const a={date:'2026-10-30',provider:'Wind',valuationNetBasis:'cnbd-recommended'};
  const b={date:'2026-11-02',provider:'DM',valuationNetBasis:'cnbd-recommended'};
  const open=[a.date,b.date],closed=['2026-10-31','2026-11-01'];
  assert.equal(valuationPaths([a,b],open,closed,[])[0][0].sourceSwitch,true);
  assert.deepEqual(valuationPaths([a,{...b,valuationNetBasis:null}],open,closed,[]),[]);
  assert.deepEqual(valuationPaths([a,b],open,closed,[b.date]),[]);
  assert.deepEqual(valuationPaths([a,b],[...open,'2026-10-31'],closed,[]),[]);
  assert.deepEqual(valuationPaths([a,b],open,[],[]),[]);
});
