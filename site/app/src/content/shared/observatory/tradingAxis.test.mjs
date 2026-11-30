import test from 'node:test';
import assert from 'node:assert/strict';
import {chartDates} from './tradingAxis.js';

test('compresses only dates confirmed closed for every displayed market',()=>{
  const closed={IB:['2026-10-01'],SH:['2026-10-01','2026-10-02']};
  assert.deepEqual(chartDates('2026-09-30','2026-10-03',[{code:'1.SH'}],closed),['2026-09-30','2026-10-03']);
  assert.deepEqual(chartDates('2026-09-30','2026-10-03',[{code:'1.SH'},{kind:'curve'}],closed),['2026-09-30','2026-10-02','2026-10-03']);
  assert.deepEqual(chartDates('2026-10-01','2026-10-01',[{code:'1.SH'}],closed),[]);
});
