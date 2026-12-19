import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync,readdirSync,statSync,existsSync} from 'node:fs';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {buildReadoutIndex} from '../src/content/shared/observatory/readoutIndex.js';

const root=fileURLToPath(new URL('..',import.meta.url));
function files(directory){return readdirSync(directory).flatMap(name=>{const path=join(directory,name),stat=statSync(path);return stat.isDirectory()?files(path):[path]})}

test('content has zero hardcoded hex colors and no duplicate dashboard stylesheet',()=>{
  const matches=[];
  for(const path of files(join(root,'src/content'))) {
    if(!/\.(jsx?|css|mjs)$/.test(path)||path.includes('.test.'))continue;
    const text=readFileSync(path,'utf8');
    if(/#([0-9a-fA-F]{3,8})\b/.test(text))matches.push(path);
  }
  assert.deepEqual(matches,[]);
  assert.equal(existsSync(join(root,'src/content/dashboard/observatory.css')),false);
});

test('production content has no legacy adapter property access',()=>{
  for(const path of files(join(root,'src/content'))) {
    if(!/\.jsx$/.test(path))continue;
    const text=readFileSync(path,'utf8');
    assert.ok(!/adapter\.(loadSelection|catalog|families|curveCoverage)/.test(text),path);
  }
});

test('readout date lookup uses a prebuilt map',()=>{
  const rows=Array.from({length:10000},(_,index)=>({date:new Date(Date.UTC(2020,0,1+index)).toISOString().slice(0,10),value:index}));
  const index=buildReadoutIndex([{id:'one',rows}]);
  const started=performance.now();
  for(let i=0;i<1000;i++)assert.equal(index.get('one').get(rows[i*9].date).value,i*9);
  assert.ok(performance.now()-started<5,'O(1) lookups should remain below 5ms');
});

test('dist bundles are physically isolated when built',t=>{
  const local=join(root,'dist-local'),cloud=join(root,'dist-cloud');
  if(!existsSync(local)||!existsSync(cloud))return t.skip('Run both builds to enable bundle scanning');
  for(const directory of [local,cloud])for(const path of files(directory)) {
    if(!/\.(html|js|css|svg)$/.test(path))continue;
    const text=readFileSync(path,'utf8');
    assert.ok(!/chatgpt|DataAppShell|useDataApp|data-app-snapshot-sha256/i.test(text),path);
    if(directory===cloud)assert.ok(!/数据集浏览器|云端发布控制台|管理员|import_plans|localApiAdapter/.test(text),path);
  }
});
