import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';
import {mkdirSync} from 'node:fs';

const root=new URL('../../',import.meta.url).pathname;
const shots=root+'docs/superpowers/acceptance-screenshots';mkdirSync(shots,{recursive:true});
async function shot(page,name){await page.screenshot({path:`${shots}/${name}`,animations:'disabled'});console.log('SCREENSHOT='+name)}

test('phase-2 wizard, settings and progress in both skins',async({page})=>{
  test.setTimeout(180000);
  // 1. Step 1 (bond selection) in the warm skin.
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="import"]').click();
  await expect(page.locator('.import-steps')).toBeVisible();
  await page.getByLabel('导入选择 232680045.IB').check();
  await page.getByLabel('导入选择 148775.SZ').check();
  await shot(page,'30-import-step1-claude-paper.png');

  // 2. Step 2 (channel configuration) — DM_ONLY selected, Wind switch disabled.
  await page.getByRole('button',{name:'下一步：设定周期'}).click();
  await page.getByLabel('导入开始日期').fill('2026-12-01');
  await page.getByLabel('导入结束日期').fill('2026-12-05');
  await shot(page,'31-import-step2-claude-paper.png');

  // 3. Step 3 (preflight estimate).
  await page.getByRole('button',{name:'计算缺口并预估'}).click();
  await expect(page.locator('[data-import-estimate]')).toBeVisible();
  await shot(page,'32-import-step3-estimate-claude-paper.png');

  // 4. Step 4 (execution panel after a completed run) in both skins.
  // One confirmation starts the background executor; the panel then polls to completion.
  await page.getByRole('button',{name:'确认执行'}).click();
  await page.getByRole('button',{name:'确认并开始'}).click();
  await expect(page.locator('[aria-label="导入执行"] [data-plan-status]')).toHaveText('COMPLETED',{timeout:90000});
  await shot(page,'33-import-step4-progress-claude-paper.png');
  await page.getByRole('button',{name:'Codex 亮白'}).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme','codex-crisp');
  await shot(page,'34-import-step4-progress-codex-crisp.png');

  // 5. Settings: DM + Wind cards in both skins.
  await page.getByRole('button',{name:'暖陶纸质'}).click();
  await page.locator('[data-nav-item="settings"]').click();
  await expect(page.getByRole('heading',{name:'DM 账号'})).toBeVisible();
  await shot(page,'35-settings-datasets-claude-paper.png');
  // Two theme toggles exist on the settings page (sidebar + skin card); use the sidebar one.
  await page.locator('.app-sidebar').getByRole('button',{name:'Codex 亮白'}).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme','codex-crisp');
  await shot(page,'36-settings-datasets-codex-crisp.png');
  console.log('PHASE2_EVIDENCE='+JSON.stringify({screens:6,offlineSource:true}));
});


test('round-5 issuer detail, source/local split and risk surfaces in both skins',async({page})=>{
  const root=new URL('../../',import.meta.url).pathname;
  const shots=root+'docs/superpowers/acceptance-screenshots/round5';mkdirSync(shots,{recursive:true});
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="import"]').click();
  const issuer={com_uni_code:10006784,full_name:'中国银行股份有限公司',short_name:'中国银行'};
  const items=[
    {bond_code:'2228006.IB',short_name:'22中国银行二级01',issuer:issuer.full_name,market:'IB',issue_size_wan:3000000,issue_tenor:'5+5',remaining_tenor_raw:'3.75Y+5.00Y',yte_tenor_years:3.75,ytm_tenor_years:8.75,source_yte_pct:2.1872,source_ytm_pct:2.6981,source_valuation_state:{YTE:'valid',YTM:'valid'},valuation_date:null,local_valuation_date:'2026-11-26',callable_flag:1,perpetual_flag:0,status:'active',coverage:{first:'2026-06-01',last:'2026-11-26',local:true},volume_wan:8160,trade_days:12,volume_observed:true,days_observed:true,local_observed:true},
    {bond_code:'232680045.IB',short_name:'23建发MTN005',issuer:issuer.full_name,market:'IB',issue_size_wan:1500000,issue_tenor:'5Y',remaining_tenor_raw:'120D+2.00Y',yte_tenor_years:120/365.25,ytm_tenor_years:3.0,source_yte_pct:null,source_ytm_pct:null,source_valuation_state:{YTE:'source_null',YTM:'source_null'},valuation_date:null,local_valuation_date:null,callable_flag:1,perpetual_flag:0,status:'active',coverage:{first:null,last:null,local:false},volume_wan:null,trade_days:null,volume_observed:false,days_observed:false,local_observed:false},
  ];
  await page.route('**/api/import/search/issuers',route=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({issuers:[issuer],limit:50,complete:true})}));
  await page.route('**/api/import/search/bonds',route=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({issuer_full_name:issuer.full_name,com_uni_code:issuer.com_uni_code,source:'dm_circulation_bond_detail_page',detail_total:2,detail_pages:1,raw_count:2,returned_count:2,complete:true,truncated:false,mismatched_rows:0,duplicates:0,matched:items,matched_count:2,total:2,items,page:1,page_size:50,missing:{tenor:0,yield:0,volume:0,days:0,node_date:0,yield_source_empty:0,yield_not_queried:0,yield_extract_failed:0},obs_window:{start:'2026-11-01',end:'2026-11-28',days:20,requested:20},node_date:'2026-11-28',selection_token:'r5'})}));
  await page.getByLabel('DM 搜索关键词').fill('中国银行');
  await page.getByRole('button',{name:'查询发行人'}).click();
  await expect(page.locator('[data-issuer-candidates]')).toBeVisible();
  await page.getByRole('button',{name:'确认此主体'}).first().click();
  await page.getByRole('button',{name:'查询债券'}).click();
  await expect(page.locator('[data-dm-candidates] tbody tr')).toHaveCount(2);
  await page.screenshot({path:shots+'/round5-issuer-detail-claude-paper.png',animations:'disabled'});
  await page.locator('.app-sidebar').getByRole('button',{name:'Codex 亮白'}).click();
  await page.screenshot({path:shots+'/round5-issuer-detail-codex-crisp.png',animations:'disabled'});
  console.log('ROUND5_SCREENSHOT_EVIDENCE='+JSON.stringify({screens:['round5-issuer-detail-claude-paper.png','round5-issuer-detail-codex-crisp.png']}));
});
