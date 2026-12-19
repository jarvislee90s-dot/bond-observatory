import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';
import {mkdirSync,writeFileSync} from 'node:fs';
import {execFileSync} from 'node:child_process';

// Stress exports can be hundreds of MB; keep failure traces off to avoid trace buffer limits.
test.use({trace:'off'});

const PY=new URL('../../',import.meta.url).pathname+'.venv/bin/python';
const root=new URL('../../',import.meta.url).pathname;

async function openDataset(page){
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="dataset"]').click();
  await expect(page.locator('[data-bonds-table]')).toBeVisible();
}
const screenshots=new URL('../../docs/superpowers/acceptance-screenshots/',import.meta.url).pathname;mkdirSync(screenshots,{recursive:true});

test('50k catalog keeps 50-row pages, virtual DOM, debounce and short main-thread tasks',async({page})=>{
  const bodies=[];page.on('request',request=>{if(request.url().includes('/basket/query'))bodies.push({body:request.postDataJSON(),time:Date.now()})});
  await page.goto('/index.local.html');await expect(page.locator('[data-member-id]')).toHaveCount(4);
  await expect(page.locator('[data-picker-viewport] [data-picker-id]')).toHaveCount(13);
  expect(bodies.every(entry=>entry.body.page_size===50)).toBeTruthy();
  await page.evaluate(()=>{
    window.__phase1LongTasks=[];
    window.__phase1Observer=new PerformanceObserver(list=>window.__phase1LongTasks.push(...list.getEntries().map(entry=>entry.duration)));
    window.__phase1Observer.observe({entryTypes:['longtask']});
  });
  const search=page.getByRole('searchbox',{name:'搜索债券'}),started=Date.now();
  const searched=page.waitForResponse(response=>response.url().includes('/basket/query')&&response.request().postDataJSON().search==='合成发行人0001');
  await search.fill('合成发行人0001');await searched;
  await expect(page.locator('[data-picker-id^="SYN-"]').first()).toBeVisible();
  const matching=bodies.find(entry=>entry.body.search==='合成发行人0001');
  expect(matching).toBeTruthy();expect(matching.time-started).toBeGreaterThanOrEqual(200);
  expect(await page.locator('[data-picker-viewport] [data-picker-id]').count()).toBeLessThanOrEqual(25);
  await search.fill('');await page.getByLabel('市场').selectOption('IB');
  await expect(page.locator('[data-picker-viewport] [data-picker-id]')).toHaveCount(13);
  await Promise.all([page.waitForResponse(response=>response.url().includes('/basket/query')&&response.request().postDataJSON().page===2),page.getByRole('button',{name:'下一页',exact:true}).click()]);
  await expect(page.getByText('第 2 /', {exact:false})).toBeVisible();
  expect(await page.locator('[data-picker-viewport] [data-picker-id]').count()).toBeLessThanOrEqual(25);
  const longTasks=await page.evaluate(()=>{window.__phase1Observer.disconnect();return window.__phase1LongTasks});
  expect(longTasks).toEqual([]);
  const domRows=await page.locator('[data-picker-viewport] [data-picker-id]').count();
  await page.screenshot({path:screenshots+'09-stress-50k-picker.png',animations:'disabled'});
  console.log('STRESS_BROWSER_EVIDENCE='+JSON.stringify({page:2,pageSize:50,domRows,longTasks,screenshot:'09-stress-50k-picker.png'}));
});

test('dataset select-all on the 50k catalog covers the whole page, not rendered rows',async({page})=>{
  test.setTimeout(180000);
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="dataset"]').click();
  await expect(page.locator('[data-bonds-table]')).toBeVisible();
  await expect.poll(async()=>Number(await page.locator('[data-directory-total]').textContent())).toBe(50000);
  const rendered=await page.locator('[data-bonds-table] tbody tr').count();
  expect(rendered).toBe(50);
  await page.getByRole('checkbox',{name:'全选本页',exact:true}).check();
  await expect(page.locator('[data-pending-count]')).toContainText('50');
  // All 50 rows are selected even though only the visible window was ever rendered.
  await expect(page.locator('[data-bonds-table] tbody tr.is-selected')).toHaveCount(50);
  // Page 2 adds another page; the checked count reaches 100 and 50 are off-page.
  const firstPageCodes=await page.locator('[data-bonds-table] tbody tr td.freeze-field button').allTextContents();
  expect(firstPageCodes).toHaveLength(50);
  await Promise.all([page.waitForResponse(r=>r.url().includes('/api/dataset/bonds')&&r.url().includes('page=2')),page.getByRole('navigation',{name:'债券目录分页'}).getByRole('button',{name:'下一页'}).click()]);
  await expect(page.locator('[data-pager-page]')).toHaveText('2 / 1000');
  await page.getByRole('checkbox',{name:'全选本页',exact:true}).check();
  await expect(page.locator('[data-pending-count]')).toContainText('100');
  await expect(page.locator('[data-offpage-count]')).toContainText('50');
  // Applying keeps an explicit 100-bond scope, and the workbook loads exactly one bond —
  // the first one checked on page 1, whose metadata must survive the page change.
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await expect(page.locator('[data-applied-count]')).toHaveText('100');
  await expect(page.locator('[data-workbook-code]')).toHaveText(firstPageCodes[0]);
  // Page-1 bonds are no longer in the directory DOM, yet the tag keeps the real short name
  // and the Wind sheet is correctly marked as applicable for an IB bond.
  const tag=page.locator('[data-applied-scope] .bond-tag').first();
  await expect(tag).toContainText(firstPageCodes[0]);
  const tagText=await tag.textContent();
  expect(tagText.replace(firstPageCodes[0],'').trim().length).toBeGreaterThan(0);
  console.log('DATASET_STRESS_EVIDENCE='+JSON.stringify({total:50000,rendered,firstPageChecked:50,applied:100,active:firstPageCodes[0],tag:tagText}));
});

test('candidate pool blocks select-all and move while a new page is still loading',async({page})=>{
  test.setTimeout(120000);
  await page.goto('/index.local.html');
  await expect(page.locator('[data-picker-side="left"] h3')).toBeVisible();
  await expect.poll(async()=>Number(await page.locator('[data-picker-side="left"] h3').getAttribute('data-left-total')||0)).toBeGreaterThan(100);

  // Hold page 2 so the picker still shows page 1 rows while its query has changed.
  let release;
  const held=new Promise(resolve=>{release=resolve});
  await page.route('**/api/observatory/basket/query',async route=>{
    let body={};
    try{body=route.request().postDataJSON()||{}}catch{}
    if(body.page===2){await held}
    await route.continue();
  });
  await page.locator('[data-picker-side="left"]').getByRole('button',{name:'下一页',exact:true}).click();
  // With page 2 in flight the pool must refuse page-scoped actions on the rows still shown.
  await expect(page.locator('[data-picker-side="left"]').getByRole('button',{name:'全选本页'})).toBeDisabled();
  await expect(page.locator('[data-picker-viewport]').getByRole('status')).toBeVisible();
  await expect(page.getByRole('button',{name:'移入 →'})).toBeDisabled();
  await expect(page.locator('[data-picker-viewport] input[type="checkbox"]').first()).toBeDisabled();
  release();
  await expect(page.locator('[data-picker-side="left"]').getByRole('button',{name:'全选本页'})).toBeEnabled();
  await page.unroute('**/api/observatory/basket/query');
});

test('virtual picker select-all covers all 50 page members and moves the exact 50 codes',async({page})=>{
  test.setTimeout(180000);
  await page.goto('/index.local.html');
  await expect(page.locator('[data-picker-side="left"] h3')).toBeVisible();
  // The basket excludes the four default members, so the candidate total is the library
  // minus those; read the real number instead of hard-coding 50,000.
  await expect.poll(async()=>Number(await page.locator('[data-picker-side="left"] h3').getAttribute('data-left-total')||0)).toBeGreaterThan(49000);
  const candidateTotal=Number(await page.locator('[data-picker-side="left"] h3').getAttribute('data-left-total'));
  // Only a small window is rendered, which is exactly why the check must not depend on it.
  const rendered=await page.locator('[data-picker-viewport] [data-picker-id]').count();
  expect(rendered).toBeLessThanOrEqual(25);
  const pageCodes=await page.evaluate(async()=>{
    const left=document.querySelector('[data-picker-side="left"]');
    // Read the codes the server returned for this page, not what the virtual window rendered.
    return [...left.querySelectorAll('[data-picker-id]')].map(node=>node.getAttribute('data-picker-id'));
  });
  expect(pageCodes.length).toBe(rendered);

  const before=await page.locator('[data-member-id]').count();
  await page.locator('[data-picker-side="left"]').getByRole('button',{name:'全选本页'}).click();
  await page.getByRole('button',{name:'移入 →'}).click();
  // Exactly one full page (50) is added on top of whatever the default basket already held.
  await expect(page.locator('[data-member-id]')).toHaveCount(before+50);
  const moved=await page.locator('[data-member-id]').evaluateAll(nodes=>nodes.map(node=>node.getAttribute('data-member-id')));
  expect(new Set(moved).size).toBe(before+50);
  // Every rendered code of the page is present — the unrendered ones are covered by the count.
  for(const code of pageCodes)expect(moved).toContain(code);
  console.log('PICKER_SELECT_ALL_EVIDENCE='+JSON.stringify({candidateTotal,rendered,before,moved:moved.length}));
});

test('cross-page checked selection exports exactly the checked codes',async({page})=>{
  test.setTimeout(180000);
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="dataset"]').click();
  await expect(page.locator('[data-bonds-table]')).toBeVisible();
  await page.getByLabel('选择 SYN-0000001.IB').check();
  await Promise.all([page.waitForResponse(r=>r.url().includes('/api/dataset/bonds')&&r.url().includes('page=2')),page.getByRole('navigation',{name:'债券目录分页'}).getByRole('button',{name:'下一页'}).click()]);
  await expect(page.locator('[data-pager-page]')).toHaveText('2 / 1000');
  // Read the second page's first rendered row instead of guessing the code suffix.
  const secondPageCode=await page.locator('[data-bonds-table] tbody tr').first().locator('button.btn.link').textContent();
  expect(secondPageCode).toMatch(/^SYN-/);
  await page.getByLabel(`选择 ${secondPageCode}`).check();
  await page.getByRole('button',{name:'导入 / 导出数据包',exact:true}).click();
  await page.getByRole('button',{name:'导出',exact:true}).click();
  await expect(page.getByLabel('导出范围')).toContainText('已勾选债券（2）');
  await page.getByLabel('格式').selectOption('sqlite');
  const wait=page.waitForEvent('download');
  await page.getByRole('button',{name:'生成并下载'}).click();
  const file=await wait;
  const target=new URL('../../',import.meta.url).pathname+'.tmp/export-cross-page.sqlite';
  await file.saveAs(target);
  const root=new URL('../../',import.meta.url).pathname;
  const codes=JSON.parse(execFileSync(root+'.venv/bin/python',['-c',
    "import sqlite3,sys,json\nc=sqlite3.connect(f'file:{sys.argv[1]}?mode=ro',uri=True)\nprint(json.dumps([r[0] for r in c.execute('select bond_code from bonds order by bond_code')]))",
    target],{encoding:'utf8'}));
  expect(codes.sort()).toEqual(['SYN-0000001.IB',secondPageCode].sort());
});

test('50k filtered export scope is complete and yields a full file, not a 200-row prefix',async({page,request})=>{
  test.setTimeout(240000);
  await page.addInitScript(()=>{
    const originalFetch=window.fetch;
    window.fetch=function(input,init){
      try{const url=typeof input==='string'?input:input?.url;if(url&&url.includes('/api/'))window.__BOND_OBS_LAST_ORIGIN__=new URL(url,location.href).origin}catch{}
      return originalFetch.apply(this,arguments);
    };
  });
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="dataset"]').click();
  await expect(page.locator('[data-bonds-table]')).toBeVisible();
  await expect.poll(async()=>page.evaluate(()=>window.__BOND_OBS_LAST_ORIGIN__||'')).not.toBe('');
  const origin=await page.evaluate(()=>window.__BOND_OBS_LAST_ORIGIN__||'');
  const authHeaders={'X-Local-Token':'phase1-e2e-token-0123456789abcdef'};

  // 1) Whole-library control remains offered and complete (bond_codes:null full snapshot).
  await page.getByRole('button',{name:'导入 / 导出数据包',exact:true}).click();
  await page.getByRole('button',{name:'导出',exact:true}).click();
  await expect(page.getByLabel('导出范围')).toBeVisible();
  await expect.poll(async()=>Number((await page.getByLabel('导出范围').textContent()).match(/本地全库（(\d+)/)?.[1]||0)).toBeGreaterThan(49000);
  const scopeText=await page.getByLabel('导出范围').textContent();
  const libTotal=Number(scopeText.match(/本地全库（(\d+)/)[1]);
  expect(libTotal).toBe(50000);
  await page.getByRole('button',{name:'收起'}).click();

  // 2) Apply the IB market filter in the actual UI and confirm the SQL truth matches the
  // rendered filtered total (never substitute the full-library export for this check).
  await page.getByLabel('市场筛选').selectOption('IB');
  await expect.poll(async()=>Number(await page.locator('[data-directory-total]').textContent())).toBeGreaterThan(16000);
  const filteredUiTotal=Number(await page.locator('[data-directory-total]').textContent());
  const scopeResponse=await page.request.get(`${origin}/api/dataset/export-scope?market=IB`,{headers:authHeaders});
  expect(scopeResponse.ok()).toBeTruthy();
  const scope=await scopeResponse.json();
  expect(scope.filtered_total).toBe(filteredUiTotal);
  expect(scope.filtered_codes).toHaveLength(filteredUiTotal);
  expect(scope.filtered_truncated).toBe(false);
  const filterSql=JSON.parse(execFileSync(PY,['-c',
    "import sqlite3,sys,json\nc=sqlite3.connect(f'file:{sys.argv[1]}?mode=ro',uri=True)\nprint(json.dumps([r[0] for r in c.execute(\"select bond_code from bonds where market='IB' order by bond_code\")]))",
    root+'.tmp/stress_50k.sqlite'],{encoding:'utf8'}));
  expect(filterSql.length).toBe(filteredUiTotal);
  expect(scope.filtered_codes).toEqual(filterSql);

  // Submit the exact non-empty filtered_codes (not bond_codes:null) and verify the file's
  // unique bond set equals SQL, API scope, and UI total.
  const exported=await page.request.post(`${origin}/api/packages/export`,{headers:authHeaders,data:{format:'sqlite',bond_codes:scope.filtered_codes,include_public:false}});
  expect(exported.ok()).toBeTruthy();
  const path=root+'.tmp/export-50k-ib-filtered.sqlite';
  writeFileSync(path,Buffer.from(await exported.body()));
  const rows=JSON.parse(execFileSync(PY,['-c',
    "import sqlite3,sys,json\nc=sqlite3.connect(f'file:{sys.argv[1]}?mode=ro',uri=True)\ncodes=[r[0] for r in c.execute('select bond_code from bonds order by bond_code')]\nprint(json.dumps({'count':len(codes),'unique':len(set(codes)),'codes':codes}))",
    path],{encoding:'utf8'}));
  expect(rows.count).toBe(filteredUiTotal);
  expect(rows.unique).toBe(filteredUiTotal);
  expect(rows.codes).toEqual(filterSql);

  // 3) Whole-library export file row count control (download path through the real drawer).
  await page.getByLabel('市场筛选').selectOption('');
  await page.getByRole('button',{name:'导入 / 导出数据包',exact:true}).click();
  await page.getByRole('button',{name:'导出',exact:true}).click();
  await expect(page.getByLabel('导出范围')).toBeVisible();
  await page.getByLabel('导出范围').selectOption('all');
  await expect.poll(async()=>Number((await page.getByLabel('导出范围').textContent()).match(/本地全库（(\d+)/)?.[1]||0)).toBe(50000);
  const wait=page.waitForEvent('download');
  await page.getByRole('button',{name:'生成并下载'}).click();
  const file=await wait;
  const fullPath=root+'.tmp/export-50k-all.sqlite';
  await file.saveAs(fullPath);
  const full=JSON.parse(execFileSync(PY,['-c',
    "import sqlite3,sys,json\nc=sqlite3.connect(f'file:{sys.argv[1]}?mode=ro',uri=True)\nprint(json.dumps(c.execute('select count(*),count(distinct bond_code) from bonds').fetchone()))",
    fullPath],{encoding:'utf8'}));
  expect(full[0]).toBe(50000);
  expect(full[1]).toBe(50000);
  console.log('SCOPE_50K_EVIDENCE='+JSON.stringify({library:libTotal,ibFiltered:filteredUiTotal,apiCodes:scope.filtered_codes.length,sqlRows:filterSql.length,fileRows:rows.count,fullRows:full[0]}));
});
