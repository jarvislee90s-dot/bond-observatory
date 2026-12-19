import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';

const root=fileURLToPath(new URL('..',import.meta.url));
const shell=readFileSync(join(root,'src/shell/DesktopShell.jsx'),'utf8');
const hooks=readFileSync(join(root,'src/shell/useImportPlan.js'),'utf8');
const importPage=readFileSync(join(root,'src/pages/ImportPage.jsx'),'utf8');

test('shell owns the single plan observer and polls by plan id',()=>{
  assert.match(shell,/useActivePlan/);
  assert.match(shell,/useImportPlan/);
  assert.match(shell,/notified/);
  assert.match(hooks,/setTimeout\(\(\)=>\{inFlight.current=null;tick\(id\)\},intervalRef.current\)/);
  assert.match(hooks,/current!==seq.current/);
  assert.match(hooks,/if\(inFlight.current\)return inFlight.current/);
  assert.match(hooks,/seq\.current\+=1/);
});

test('per-bond success only invalidates on new DONE item or real state change',()=>{
  assert.match(shell,/item\.status!=='DONE'/);
  assert.match(shell,/notified\.current\.get\(key\)===item\.checkpoint_json/);
  assert.match(shell,/PAUSED_USER/);
});

test('import confirmation requires active check and valid estimate stamp',()=>{
  assert.match(importPage,/estimateStamp===stampOf\(confirmed\)/);
  assert.match(importPage,/selection_tokens/);
  assert.match(importPage,/pruneSelectionToken/);
  assert.match(importPage,/data-run-confirm/);
  assert.match(importPage,/data-abandon-confirm/);
});

test('import page uses fallback hooks only when not shell-provided',()=>{
  assert.match(importPage,/shellProvided/);
  assert.match(importPage,/enabled:!shellProvided/);
});
