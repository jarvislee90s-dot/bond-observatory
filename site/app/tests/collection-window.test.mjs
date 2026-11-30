import {test} from 'node:test';
import {strict as assert} from 'node:assert';
import {collectionWindow} from '../src/content/shared/observatory/collectionWindow.js';

test('adjacent windows display one period with an inclusive day count',()=>{
  const range=collectionWindow({
    collectionWindows:[['2026-01-04','2026-01-05'],['2026-01-01','2026-01-03']],
    observedWindow:['2026-01-02','2026-01-05'],
  });
  assert.equal(range.label,'取数 2026-01-01 至 2026-01-05');
  assert.match(range.details,/累计 5 个自然日/);
  assert.match(range.details,/实际数据 2026-01-02 至 2026-01-05/);
});

test('holes are visible and excluded from duration',()=>{
  const range=collectionWindow({collectionWindows:[['2026-01-01','2026-01-01'],['2026-01-03','2026-01-03']]});
  assert.match(range.label,/2 段/);
  assert.match(range.details,/累计 2 个自然日/);
});

test('curves omit collection labels and legacy records use their observed span',()=>{
  assert.equal(collectionWindow({kind:'curve',collectionWindows:[['2026-01-01','2026-01-04']]}),null);
  assert.equal(collectionWindow({observedWindow:['2026-01-02','2026-01-05']}).label,
    '实际数据 2026-01-02 至 2026-01-05');
  assert.equal(collectionWindow({}),null);
});
