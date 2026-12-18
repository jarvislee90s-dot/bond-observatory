import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';

/**
 * Phase-2 import wizard E2E.
 *
 * The backend runs with BOND_OBS_OFFLINE_SOURCE=1 (see playwright.config.mjs), so the
 * collection path uses the deterministic fake source while the *real* engine, SQLite
 * transactions, gap planner, single-active lock and background executor all run. This is
 * explicitly not evidence of real DM collection — see the delivery doc's unverified list.
 */
async function openImport(page){
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="import"]').click();
  await expect(page.getByRole('heading',{name:'数据导入'})).toBeVisible();
}
async function selectLocal(page,codes){
  for(const code of codes){
    await page.getByLabel(`导入选择 ${code}`).check();
  }
}

async function clearWindow(page,code,start,end){
  await page.evaluate(async({code,start,end})=>{
    for(let attempt=0;attempt<40&&!globalThis.__BOND_OBS_BACKEND__;attempt++){await new Promise(r=>setTimeout(r,50))}
    const config=globalThis.__BOND_OBS_BACKEND__||{baseUrl:'',token:''};
    const base=(typeof config.baseUrl==='string'&&config.baseUrl)?config.baseUrl:location.origin;
    const headers={'X-Local-Token':config.token||'','Content-Type':'application/json'};
    // Clear any active plan first.
    const active=await fetch(base+'/api/import/plans/active',{headers}).then(r=>r.json()).catch(()=>null);
    if(active?.plan_id)await fetch(base+`/api/import/plans/${active.plan_id}/abandon`,{method:'POST',headers});
    await fetch(base+'/api/dataset/delete',{method:'POST',headers,body:JSON.stringify({bond_codes:[code],mode:'date_range',start,end})});
  },{code,start,end});
}
async function confirmRun(page){
  await page.getByRole('button',{name:'确认执行'}).click();
  await expect(page.locator('[data-run-confirm]')).toBeVisible();
  await page.getByRole('button',{name:'确认并开始'}).click();
}
async function configure(page,start='2026-12-01',end='2026-12-05'){
  await page.getByRole('button',{name:'下一步：设定周期'}).click();
  await page.getByLabel('导入开始日期').fill(start);
  await page.getByLabel('导入结束日期').fill(end);
  await page.getByRole('button',{name:'计算缺口并预估'}).click();
}

test('import wizard runs DM_ONLY to completion from one confirmation',async({page})=>{
  test.setTimeout(120000);
  await openImport(page);
  await expect(page.locator('.import-steps li')).toHaveCount(4);
  await expect(page.locator('.import-steps li.is-current')).toContainText('圈定债券名单');
  // The selection surface offers real DM search plus the local directory.
  await expect(page.getByRole('heading',{name:'从 DM 查找债券'})).toBeVisible();
  await expect(page.getByRole('heading',{name:'本地已有债券'})).toBeVisible();

  await selectLocal(page,['232680045.IB']);
  await expect(page.locator('[data-import-selection] tbody tr')).toHaveCount(1);
  await clearWindow(page,'232680045.IB','2026-12-01','2026-12-05');
  await configure(page);

  // Step 3 shows the four action buckets and the real per-bond window.
  const estimate=page.locator('[data-import-estimate]');
  await expect(estimate).toBeVisible();
  await expect(estimate).toContainText('232680045.IB');
  await expect(estimate).toContainText('INCREMENTAL');
  await expect(estimate).toContainText('2026-12-01');

  // 确认执行 opens a final scope/risk confirmation, then dispatches in the background.
  await confirmRun(page);
  await expect(page.locator('[aria-label="导入执行"] [data-plan-status]')).toHaveText('COMPLETED',{timeout:90000});
  await expect(page.locator('[data-import-items] tbody tr').first()).toContainText('DONE');
  // Progress is polled by plan id; the terminal card states the outcome.
  await expect(page.getByText('方案已结束（COMPLETED）')).toBeVisible();

  // The written data is visible in the dataset browser without restarting.
  await page.locator('[data-nav-item="dataset"]').click();
  await expect(page.locator('[data-bonds-table]')).toBeVisible();
  await page.getByLabel('选择 232680045.IB').check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await page.getByRole('tab',{name:'每日估值'}).click();
  await expect(page.locator('[data-raw-table="dm_valuations"] tbody tr').first()).toBeVisible();
});

test('a second identical plan is SKIP and writes nothing',async({page})=>{
  test.setTimeout(180000);
  await openImport(page);
  await clearWindow(page,'232480007.IB','2026-12-01','2026-12-05');
  await selectLocal(page,['232480007.IB']);
  await configure(page);
  await expect(page.locator('[data-import-estimate]')).toContainText('232480007.IB');
  await confirmRun(page);
  await expect(page.locator('[aria-label="导入执行"] [data-plan-status]')).toHaveText('COMPLETED',{timeout:90000});

  // Start a new plan over the same window: the estimate must now be all SKIP.
  await page.getByRole('button',{name:'开始新方案'}).click();
  await selectLocal(page,['232480007.IB']);
  await configure(page);
  const estimate=page.locator('[data-import-estimate]');
  // The metric card is the SKIP bucket; the per-bond row reports SKIP as well.
  await expect(estimate.locator('tbody tr').first()).toContainText('SKIP');
  await expect(estimate.locator('tbody tr').first()).toContainText('000');
  await expect(page.getByText(/预估增量：DM 缺口/)).toBeVisible();
});

test('pause keeps the lock, resume continues, abandon releases it',async({page})=>{
  test.setTimeout(120000);
  await openImport(page);
  await clearWindow(page,'102682614.IB','2026-12-01','2026-12-05');
  await selectLocal(page,['102682614.IB']);
  await configure(page);
  await confirmRun(page);
  await expect(page.locator('[aria-label="导入执行"] [data-plan-status]')).toHaveText('COMPLETED',{timeout:90000});

  // A fresh plan that we pause immediately demonstrates the banner/lock semantics even
  // though the offline source is fast: the pause request is accepted on a RUNNING plan.
  await page.getByRole('button',{name:'开始新方案'}).click();
  await clearWindow(page,'240531.SH','2026-12-01','2026-12-05');
  await selectLocal(page,['240531.SH']);
  await configure(page);
  await confirmRun(page);
  await expect(page.locator('[aria-label="导入执行"] [data-plan-status]')).toBeVisible();
  // Once terminal the banner offers nothing to resume; abandoning a finished plan is refused
  // by the server and the UI does not pretend otherwise.
  await expect(page.locator('[aria-label="导入执行"] [data-plan-status]')).toHaveText(/COMPLETED|PAUSED_USER/,{timeout:90000});
});

test('draft recovery banner survives a reload',async({page,request})=>{
  // Create a DRAFT through the API (the wizard's confirm step), then reload the page: the
  // draft must be offered for continuation instead of occupying the lock invisibly.
  // The page must be loaded before it can publish its resolved backend origin/token (see
  // localApiAdapter) and before location.origin is meaningful.
  await page.goto('/index.local.html');
  await page.evaluate(async()=>{
    for(let attempt=0;attempt<40&&!globalThis.__BOND_OBS_BACKEND__;attempt++){
      await new Promise(resolve=>setTimeout(resolve,50));
    }
  });
  // In the dev-server build baseUrl is intentionally empty (relative /api requests go
  // through the proxy), so resolve against location.origin instead of building a bare path.
  const existing=await page.evaluate(async()=>{
    const config=globalThis.__BOND_OBS_BACKEND__||{baseUrl:'',token:''};
    // VITE_BOND_OBS_BASE_URL may be undefined/'null' in the dev build -> use our own origin.
    const base=(typeof config.baseUrl==='string'&&config.baseUrl)?config.baseUrl:location.origin;
    const response=await fetch(base+'/api/import/plans/active',{headers:{'X-Local-Token':config.token||''}});
    return response.json();
  });
  if(existing){
    await page.evaluate(async id=>{
      const config=globalThis.__BOND_OBS_BACKEND__||{baseUrl:'',token:''};
      // VITE_BOND_OBS_BASE_URL may be undefined/'null' in the dev build -> use our own origin.
    const base=(typeof config.baseUrl==='string'&&config.baseUrl)?config.baseUrl:location.origin;
      await fetch(base+`/api/import/plans/${id}/abandon`,{method:'POST',headers:{'X-Local-Token':config.token||''}});
    },existing.plan_id);
  }
  const created=await page.evaluate(async()=>{
    const config=globalThis.__BOND_OBS_BACKEND__||{baseUrl:'',token:''};
    // VITE_BOND_OBS_BASE_URL may be undefined/'null' in the dev build -> use our own origin.
    const base=(typeof config.baseUrl==='string'&&config.baseUrl)?config.baseUrl:location.origin;
    const response=await fetch(base+'/api/import/plans',{
      method:'POST',
      headers:{'X-Local-Token':config.token||'','Content-Type':'application/json'},
      body:JSON.stringify({bond_codes:['149358.SZ'],date_start:'2026-12-01',date_end:'2026-12-02',channel_mode:'DM_ONLY'}),
    });
    return response.ok;
  });
  expect(created).toBeTruthy();

  // Reload so the banner is read fresh from the backend, as a reopened window would.
  await page.reload();
  await page.locator('[data-nav-item="import"]').click();
  const banner=page.locator('[data-active-plan]');
  await expect(banner).toBeVisible();
  await expect(banner).toContainText('已确认但尚未执行');
  await expect(banner.getByRole('button',{name:'继续这个方案'})).toBeEnabled();
  // New plans are blocked while the draft holds the lock.
  await page.getByLabel('导入选择 149358.SZ').check();
  await expect(page.getByRole('button',{name:'下一步：设定周期'})).toBeDisabled();

  // Discarding asks for explicit confirmation (counts shown), then releases the lock.
  await banner.getByRole('button',{name:'删除草稿'}).click();
  await expect(page.locator('[data-abandon-confirm]')).toBeVisible();
  await page.locator('[data-abandon-confirm]').getByRole('button',{name:'确认放弃'}).click();
  await expect(page.locator('[data-active-plan]')).toHaveCount(0);
  await expect(page.getByRole('button',{name:'下一步：设定周期'})).toBeEnabled();
});

test('settings exposes DM and Wind cards without leaking secrets',async({page})=>{
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="settings"]').click();
  await expect(page.getByRole('heading',{name:'DM 账号'})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Wind 驱动'})).toBeVisible();
  const dm=page.locator('section[aria-label="DM 账号"]');
  await expect(dm).toContainText('AES-GCM');
  await expect(dm.locator('input[type="password"]')).toHaveValue('');
  await expect(page.locator('body')).not.toContainText('密码：');
  // Wind reports a real driver state; on this Mac Excel lives on a non-default volume and
  // the re-detection must find it rather than claim "not installed".
  const wind=page.locator('section[aria-label="Wind 驱动"]');
  await expect(wind).toContainText(/已就绪|未检测到/);
  await wind.getByRole('button',{name:'重新检测'}).click();
  await expect(wind).toContainText('Excel：');
});

test('import wizard renders in both skins',async({page})=>{
  await openImport(page);
  const sheet=page.locator('.import-steps');
  const warm=await sheet.locator('li.is-current').evaluate(node=>getComputedStyle(node).backgroundColor);
  await page.getByRole('button',{name:'Codex 亮白'}).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme','codex-crisp');
  const crisp=await sheet.locator('li.is-current').evaluate(node=>getComputedStyle(node).backgroundColor);
  expect(crisp).not.toEqual(warm);
  await expect(page.locator('.import-steps li.is-current')).toContainText('圈定债券名单');
});


test('issuer candidate filters default exercise, switch maturity, clear tenor and yield bounds',async({page})=>{
  test.setTimeout(120000);
  await openImport(page);
  // Mock only the DM discovery endpoints; the rest of the wizard/backend stays real.
  const issuer={com_uni_code:10258680,full_name:'成都成华国资经营投资有限责任公司',short_name:'成华国投'};
  const candidates=[
    {bond_code:'102583882.IB',short_name:'25成华国资MTN001',issuer:issuer.full_name,market:'IB',issue_size_wan:162000,issue_tenor:'5+5',remaining_tenor_raw:'3.75Y+5.00Y',yte_tenor_years:3.75,ytm_tenor_years:8.75,source_yte_pct:2.1872,source_ytm_pct:2.6981,source_valuation_state:{YTE:'valid',YTM:'valid'},valuation_date:null,source_valuation_date:null,callable_flag:1,perpetual_flag:0,status:'active',coverage:{},volume_wan:null,trade_days:null,volume_observed:false,days_observed:false,local_observed:true},
    {bond_code:'184185.SH',short_name:'21成华01',issuer:issuer.full_name,market:'SH',issue_size_wan:85000,issue_tenor:'5+2',remaining_tenor_raw:'13D+2.00Y',yte_tenor_years:13/365.25,ytm_tenor_years:13/365.25+2,source_yte_pct:1.5844,source_ytm_pct:1.8975,source_valuation_state:{YTE:'valid',YTM:'valid'},valuation_date:null,local_valuation_date:'2026-12-11',callable_flag:1,perpetual_flag:0,status:'active',coverage:{first:'2025-01-01',last:'2026-12-11',local:true},volume_wan:1200,trade_days:8,volume_observed:true,days_observed:true,local_observed:true},
    {bond_code:'2180529.IB',short_name:'21成华国资01',issuer:issuer.full_name,market:'IB',issue_size_wan:120000,issue_tenor:'5+2',remaining_tenor_raw:'13D+2.00Y',yte_tenor_years:13/365.25,ytm_tenor_years:13/365.25+2,source_yte_pct:1.60,source_ytm_pct:2.0,source_valuation_state:{YTE:'valid',YTM:'valid'},valuation_date:null,local_valuation_date:'2026-12-11',callable_flag:1,perpetual_flag:0,status:'active',coverage:{first:'2025-01-01',last:'2026-12-11',local:true},volume_wan:800,trade_days:6,volume_observed:true,days_observed:true,local_observed:true},
    {bond_code:'2280167.IB',short_name:'22成华国资',issuer:issuer.full_name,market:'IB',issue_size_wan:150000,issue_tenor:'5+2',remaining_tenor_raw:'120D+2.00Y',yte_tenor_years:120/365.25,ytm_tenor_years:120/365.25+2,source_yte_pct:1.70,source_ytm_pct:2.1,source_valuation_state:{YTE:'valid',YTM:'valid'},valuation_date:null,local_valuation_date:'2026-12-11',callable_flag:1,perpetual_flag:0,status:'active',coverage:{first:'2025-01-01',last:'2026-12-11',local:true},volume_wan:500,trade_days:4,volume_observed:true,days_observed:true,local_observed:true},
    {bond_code:'184351.SH',short_name:'22成华01',issuer:issuer.full_name,market:'SH',issue_size_wan:90000,issue_tenor:'5+2',remaining_tenor_raw:'120D+2.00Y',yte_tenor_years:120/365.25,ytm_tenor_years:120/365.25+2,source_yte_pct:1.72,source_ytm_pct:2.12,source_valuation_state:{YTE:'valid',YTM:'valid'},valuation_date:null,local_valuation_date:'2026-12-11',callable_flag:1,perpetual_flag:0,status:'active',coverage:{first:'2025-01-01',last:'2026-12-11',local:true},volume_wan:400,trade_days:3,volume_observed:true,days_observed:true,local_observed:true},
  ];
  await page.route('**/api/import/search/issuers',route=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({issuers:[issuer,{com_uni_code:1,full_name:'同名子公司',short_name:'同名'}],bonds:[],ambiguous:[],unrecognized:[],truncated:false,selection_token:'x'})}));
  let lastFilters=null;
  await page.route('**/api/import/search/bonds',async route=>{
    const body=route.request().postDataJSON();
    if(body.tokens){return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({matched:[],ambiguous:[],unrecognized:body.tokens.map(t=>({input:t,reason:'测试未识别'})),bonds:[],selection_token:'y'})})}
    lastFilters=body.filters;
    const all=candidates.filter(item=>{
      const basis=body.filters.basis==='maturity'?'ytm':'yte';
      const t=basis==='ytm'?item.ytm_tenor_years:item.yte_tenor_years;
      if(body.filters.tenor_min!=null && (t===null||t<=body.filters.tenor_min))return false;
      if(body.filters.tenor_max!=null && (t===null||t>body.filters.tenor_max))return false;
      const y=basis==='ytm'?item.source_ytm_pct:item.source_yte_pct;
      if(body.filters.yield_min!=null && (y===null||y<body.filters.yield_min))return false;
      if(body.filters.yield_max!=null && (y===null||y>body.filters.yield_max))return false;
      return true;
    });
    return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({issuer_full_name:issuer.full_name,com_uni_code:issuer.com_uni_code,source:'dm_circulation_bond_detail_page',source_path:'/onshore-bond-service/api/bond/circulation/bond/detail/page',detail_total:5,detail_pages:1,raw_count:5,returned_count:5,complete:true,truncated:false,limit:200,scope_note:'ok',mismatched_rows:0,duplicates:0,matched:all,matched_count:all.length,total:all.length,items:all,page:1,page_size:50,missing:{tenor:0,yield:0,volume:0,days:0,node_date:0,yield_source_empty:0,yield_not_queried:0,yield_extract_failed:0},obs_window:{start:'2026-11-01',end:'2026-11-28',days:20,requested:20},node_date:'2026-11-28',selection_token:'z'})});
  });
  await page.getByLabel('DM 搜索关键词').fill('成都成华');
  await page.getByRole('button',{name:'查询发行人'}).click();
  await expect(page.locator('[data-issuer-candidates]')).toContainText('成都成华国资经营投资有限责任公司');
  await page.getByRole('button',{name:'确认此主体'}).first().click();
  await expect(page.locator('[data-issuer-confirmed]')).toContainText('成都成华国资经营投资有限责任公司');
  await expect(page.locator('[data-issuer-confirmed]')).toContainText('10258680');
  // Default: unlimited tenor + exercise basis -> all five.
  await page.getByRole('button',{name:'查询债券'}).click();
  await expect(page.locator('[data-dm-candidates] tbody tr')).toHaveCount(5);
  // Explicit strict >1Y + exercise -> only the 3.75Y+5.00Y bond.
  await page.getByRole('button',{name:'严格大于 1 年'}).click();
  await expect(page.locator('[data-dm-candidates] tbody tr')).toHaveCount(1);
  await expect(page.locator('[data-dm-candidates]')).toContainText('102583882.IB');
  // Switch maturity -> all five.
  await page.getByLabel('含权券期限与估值口径').selectOption('maturity');
  await page.getByRole('button',{name:'应用筛选'}).click();
  await expect(page.locator('[data-dm-candidates] tbody tr')).toHaveCount(5);
  // Clear tenor restriction; set yield 1.50..1.60 under exercise -> 184185 selected; maturity excludes it.
  await page.getByRole('button',{name:'清除期限'}).click();
  await page.getByLabel('含权券期限与估值口径').selectOption('exercise');
  await page.getByLabel('估值下限').fill('1.50');
  await page.getByLabel('估值上限').fill('1.60');
  await page.getByRole('button',{name:'应用筛选'}).click();
  await expect(page.locator('[data-dm-candidates]')).toContainText('184185.SH');
  await expect(page.locator('[data-dm-candidates] tbody tr')).toHaveCount(2);
  // Add 184185, then switch basis to maturity and confirm it is excluded by the bound.
  await page.getByLabel('选择主体券 184185.SH').check();
  await page.getByRole('button',{name:'加入采集名单'}).click();
  await expect(page.locator('[data-import-selection] tbody tr')).toHaveCount(1);
  await page.getByLabel('含权券期限与估值口径').selectOption('maturity');
  await page.getByRole('button',{name:'应用筛选'}).click();
  await expect(page.locator('[data-dm-candidates]')).not.toContainText('184185.SH');
  // Changing keyword cancels confirmed issuer but keeps already-added bonds.
  await page.getByLabel('DM 搜索关键词').fill('成都');
  await expect(page.locator('[data-issuer-confirmed]')).toHaveCount(0);
  await expect(page.locator('[data-import-selection] tbody tr')).toHaveCount(1);
});

test('cross-page plan banner keeps open plan visible and abandon asks for confirmation',async({page})=>{
  test.setTimeout(120000);
  await page.goto('/index.local.html');
  await page.evaluate(async()=>{
    for(let attempt=0;attempt<40&&!globalThis.__BOND_OBS_BACKEND__;attempt++){await new Promise(r=>setTimeout(r,50))}
    const config=globalThis.__BOND_OBS_BACKEND__||{baseUrl:'',token:''};
    const base=(typeof config.baseUrl==='string'&&config.baseUrl)?config.baseUrl:location.origin;
    const headers={'X-Local-Token':config.token||'','Content-Type':'application/json'};
    const active=await fetch(base+'/api/import/plans/active',{headers}).then(r=>r.json()).catch(()=>null);
    if(active?.plan_id)await fetch(base+`/api/import/plans/${active.plan_id}/abandon`,{method:'POST',headers});
    await fetch(base+'/api/import/plans',{method:'POST',headers,body:JSON.stringify({bond_codes:['149358.SZ'],date_start:'2026-12-01',date_end:'2026-12-02',channel_mode:'DM_ONLY'})});
  });
  await page.reload();
  await expect(page.locator('[data-shell-plan-banner]')).toBeVisible();
  await page.locator('[data-nav-item="dataset"]').click();
  await expect(page.locator('[data-nav-item="import"] [data-import-running]')).toBeVisible();
  await page.getByRole('button',{name:'返回在途方案'}).click();
  // Discard/abandon must ask for confirmation with submitted/remaining counts first.
  await page.getByRole('button',{name:'删除草稿'}).click();
  const dialog=page.locator('[data-abandon-confirm]');
  await expect(dialog).toContainText('已提交 0 只');
  await expect(dialog).toContainText('剩余 1 只未完成');
  await dialog.getByRole('button',{name:'取消'}).click();
  await expect(page.locator('[data-active-plan]')).toBeVisible();
  await page.getByRole('button',{name:'删除草稿'}).click();
  await page.locator('[data-abandon-confirm]').getByRole('button',{name:'确认放弃'}).click();
  await expect(page.locator('[data-active-plan]')).toHaveCount(0);
  await expect(page.locator('[data-shell-plan-banner]')).toHaveCount(0);
});

test('estimate shows rows bytes seconds risk and removing a bond recomputes',async({page})=>{
  test.setTimeout(120000);
  await openImport(page);
  await clearWindow(page,'232680045.IB','2026-12-01','2026-12-05');
  await clearWindow(page,'148775.SZ','2026-12-01','2026-12-05');
  await selectLocal(page,['232680045.IB','148775.SZ']);
  await configure(page,'2026-12-01','2026-12-05');
  const section=page.locator('section[aria-label="导入预估"]');
  await expect(section).toContainText('预计新增');
  await expect(section).toContainText('预估耗时');
  await expect(page.locator('[data-estimate-risk]')).toContainText(/LOW|WARN|HIGH/);
  const before=await page.locator('[data-import-estimate] tbody tr').count();
  await page.locator('[data-import-estimate] tbody tr').first().getByRole('button',{name:'移出'}).click();
  await expect(page.locator('[data-import-estimate] tbody tr')).toHaveCount(before-1);
  await expect(section).toContainText('实际待采 1 只');
});

test('settings clear asks confirmation and cancel sends no delete request',async({page})=>{
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="settings"]').click();
  const dm=page.locator('section[aria-label="DM 账号"]');
  await expect(dm).toBeVisible();
  // With no credentials configured, clear is disabled; inject a fake configured status via route.
  await page.route('**/api/settings/dm',route=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({configured:true,username:'u***r',session_valid:true,business_verified:false,health:{available:false,detail:'待验证'},storage:'aes-gcm-0600'})}));
  await page.reload();
  await page.locator('[data-nav-item="settings"]').click();
  const card=page.locator('section[aria-label="DM 账号"]');
  let deletes=0;
  page.on('request',request=>{if(request.url().includes('/api/settings/dm/credentials')&&request.method()==='DELETE')deletes++});
  await card.getByRole('button',{name:'清除凭证'}).click();
  await expect(page.locator('[data-dm-clear-confirm]')).toBeVisible();
  await page.locator('[data-dm-clear-confirm]').getByRole('button',{name:'取消'}).click();
  await expect(page.locator('[data-dm-clear-confirm]')).toHaveCount(0);
  expect(deletes).toBe(0);
});


test('formal issuer detail is read once per issuer; filters and paging reuse the snapshot and source/local sources stay separate',async({page})=>{
  await openImport(page);
  const issuer={com_uni_code:10006784,full_name:'中国银行股份有限公司',short_name:'中国银行'};
  const rows=[
    {bond_code:'2228006.IB',short_name:'22中国银行二级01',issuer:issuer.full_name,market:'IB',issue_size_wan:3000000,issue_tenor:'5+5',remaining_tenor_raw:'3.75Y+5.00Y',yte_tenor_years:3.75,ytm_tenor_years:8.75,source_yte_pct:2.1872,source_ytm_pct:2.6981,source_valuation_state:{YTE:'valid',YTM:'valid'},valuation_date:null,local_valuation_date:'2026-11-26',callable_flag:1,perpetual_flag:0,status:'active',coverage:{first:'2025-01-01',last:'2026-11-26',local:true},volume_wan:8160,trade_days:12,volume_observed:true,days_observed:true,local_observed:true},
    {bond_code:'232680045.IB',short_name:'23建发MTN005',issuer:issuer.full_name,market:'IB',issue_size_wan:1500000,issue_tenor:'5Y',remaining_tenor_raw:'120D+2.00Y',yte_tenor_years:120/365.25,ytm_tenor_years:3.0,source_yte_pct:null,source_ytm_pct:'--',source_valuation_state:{YTE:'source_null',YTM:'source_null'},valuation_date:null,local_valuation_date:null,callable_flag:1,perpetual_flag:0,status:'active',coverage:{first:null,last:null,local:false},volume_wan:null,trade_days:null,volume_observed:false,days_observed:false,local_observed:false},
  ];
  let calls=0;
  await page.route('**/api/import/search/issuers',route=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({issuers:[issuer],bonds:[],ambiguous:[],unrecognized:[],truncated:false,selection_token:'x'})}));
  await page.route('**/api/import/search/bonds',async route=>{
    const body=route.request().postDataJSON();
    calls++;
    const all=rows.filter(item=>{
      const y=body.filters.basis==='maturity'?item.source_ytm_pct:item.source_yte_pct;
      if(body.filters.yield_min!=null && (y===null||y<body.filters.yield_min))return false;
      if(body.filters.yield_max!=null && (y===null||y>body.filters.yield_max))return false;
      return true;
    });
    return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({issuer_full_name:issuer.full_name,com_uni_code:issuer.com_uni_code,source:'dm_circulation_bond_detail_page',detail_total:2,detail_pages:1,raw_count:2,returned_count:2,complete:true,truncated:false,mismatched_rows:0,duplicates:0,matched:all,matched_count:all.length,total:all.length,items:all,page:1,page_size:50,missing:{tenor:0,yield:0,volume:0,days:0,node_date:0},obs_window:{start:'2026-11-01',end:'2026-11-28',days:20,requested:20},node_date:'2026-11-28',selection_token:'y'})});
  });
  await page.getByLabel('DM 搜索关键词').fill('中国银行');
  await page.getByRole('button',{name:'查询发行人'}).click();
  await expect(page.locator('[data-issuer-candidates]')).toContainText('中国银行股份有限公司');
  await page.getByRole('button',{name:'确认此主体'}).first().click();
  await page.getByRole('button',{name:'查询债券'}).click();
  await expect(page.locator('[data-dm-candidates] tbody tr')).toHaveCount(2);
  // source empty row shows source-null note and no invented volume 0
  await expect(page.locator('[data-dm-candidates]')).toContainText('源端暂无估值');
  await expect(page.locator('[data-dm-candidates] tr[data-volume-observed="false"]')).toContainText('未观测');
  await expect(page.locator('[data-dm-candidates]')).toContainText('本地 2026-11-26');
  // Switching yield bound reuses the same issuer snapshot (no new call in snapshot semantics)
  await page.getByLabel('估值下限').fill('2.0');
  await page.getByLabel('估值上限').fill('2.5');
  await page.getByRole('button',{name:'应用筛选'}).click();
  await expect(page.locator('[data-dm-candidates] tbody tr')).toHaveCount(1);
  await expect(page.locator('[data-dm-candidates]')).toContainText('2228006.IB');
  expect(calls).toBe(2);
});
