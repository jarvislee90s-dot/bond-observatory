import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';
import {readFile} from 'node:fs/promises';

async function openLocal(page){await page.goto('/index.local.html');await expect(page.locator('[data-member-id]')).toHaveCount(4)}
async function clearBasket(page){
  await page.locator('a[data-route="config"]').click();
  const right=page.locator('.bo-transfer > section').nth(1),checks=right.locator('input[type="checkbox"]');
  for(let index=0;index<await checks.count();index++)await checks.nth(index).check();
  if(await checks.count())await page.getByRole('button',{name:'← 移出'}).click();
}
async function selectOnly(page,code){
  await clearBasket(page);
  await page.getByRole('searchbox',{name:'搜索债券'}).fill(code);
  const candidate=page.locator('.bo-transfer > section').first().locator(`[data-picker-id="${code}"]`);
  await expect(candidate).toBeVisible();await candidate.locator('input').check();
  await page.getByRole('button',{name:'移入 →'}).click();
  await expect(page.locator('.bo-transfer > section').nth(1).locator(`[data-picker-id="${code}"]`)).toBeVisible();
  await page.locator('a[data-route="market"]').click();
}

test('50-row basket, virtual DOM, dual theme and resolved SVG export',async({page})=>{
  const requests=[];page.on('request',request=>{if(request.url().includes('/basket/query'))requests.push(request.postDataJSON())});
  await openLocal(page);
  expect(requests.length).toBeGreaterThan(0);expect(requests.every(body=>body.page_size===50)).toBeTruthy();
  expect(await page.locator('[data-picker-viewport] [data-picker-id]').count()).toBeLessThanOrEqual(25);
  await page.getByRole('searchbox',{name:'搜索债券'}).fill('万科');
  await expect(page.locator('[data-picker-id="149975.SZ"]')).toBeVisible();
  await page.locator('a[data-route="market"]').click();
  await expect(page.locator('[data-observatory-plot="market"]')).toBeVisible();
  await expect(page.locator('.bo-gridline').first()).toBeAttached();
  const warm=await page.locator('.bo-gridline').first().evaluate(node=>getComputedStyle(node).stroke);
  await page.getByRole('button',{name:'Codex 亮白'}).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme','codex-crisp');
  const crisp=await page.locator('.bo-gridline').first().evaluate(node=>getComputedStyle(node).stroke);
  expect(crisp).not.toEqual(warm);
  const downloaded=page.waitForEvent('download');await page.getByRole('button',{name:'导出 SVG',exact:true}).click();
  const file=await downloaded,svg=await readFile(await file.path(),'utf8');
  expect(svg).not.toContain('var(--');expect(svg).toMatch(/stroke="(?:rgb|#)/);
});

test('coverage alerts distinguish approximate, missing Wind and NO_TRADE dates by window',async({page})=>{
  test.setTimeout(90000);await openLocal(page);
  const seen=[];
  page.on('response',async response=>{
    if(response.url().includes('/api/observatory/selection')&&response.request().method()==='POST'){
      let req={};try{req=response.request().postDataJSON()||{}}catch{}
      let body=null;try{body=await response.json()}catch{}
      if(body)seen.push({req,body});
    }
  });
  const forBond=(code,start,end)=>seen.filter(s=>(s.req.ids||[]).includes(code)&&(!start||s.req.start===start)&&(!end||s.req.end===end));
  await selectOnly(page,'240531.SH');await expect(page.locator('[data-coverage-banner]')).toContainText('DM 发行规模近似存量');
  await expect.poll(()=>forBond('240531.SH').some(s=>(s.body.coverageAlerts?.approxOutstanding||[]).some(a=>a.bondCode==='240531.SH'))).toBeTruthy();
  await selectOnly(page,'232480007.IB');await expect(page.locator('[data-coverage-banner]')).toContainText('缺失 Wind 银行间日量价');
  await expect.poll(()=>forBond('232480007.IB').some(s=>(s.body.coverageAlerts?.missingWindInterbank||[]).some(a=>a.bondCode==='232480007.IB'&&a.missingDays>=15))).toBeTruthy();
  expect(Number(await page.locator('[data-coverage-banner] .num').first().textContent())).toBeGreaterThanOrEqual(15);
  // 232680045.IB 样本事实：dm_valuations 仅 2026-10-21..11-26（27 日），
  // wind_interbank_daily 仅 2026-01-04..06 三条 NO_TRADE。全区间必须告警 27 天，
  // 不能因该券存在 NO_TRADE 行而整券静默（旧断言 toHaveCount(0) 为假绿）。
  await selectOnly(page,'232680045.IB');
  await expect.poll(()=>forBond('232680045.IB').some(s=>(s.body.coverageAlerts?.missingWindInterbank||[]).length>0)).toBeTruthy();
  const full=forBond('232680045.IB').filter(s=>(s.body.coverageAlerts?.missingWindInterbank||[]).length>0).at(-1);
  expect(full.body.coverageAlerts.missingWindInterbank).toContainEqual({bondCode:'232680045.IB',missingDays:27,firstDate:'2026-10-21',lastDate:'2026-11-26'});
  await expect(page.locator('[data-coverage-banner]')).toContainText('232680045.IB');
  await expect(page.locator('[data-coverage-banner]')).toContainText('缺失 Wind 银行间日量价');
  expect(Number(await page.locator('[data-coverage-banner] .num').first().textContent())).toEqual(27);
  // 切到 1 月观察窗口：三日均为已查无成交（NO_TRADE），实际响应缺失应为 0 且横幅消失。
  await page.getByLabel('行情观察期开始日期').fill('2026-01-04');
  await page.getByLabel('行情观察期结束日期').fill('2026-01-06');
  await page.getByRole('button',{name:'应用日期'}).click();
  await expect.poll(()=>forBond('232680045.IB','2026-01-04','2026-01-06').length>0).toBeTruthy();
  const jan=forBond('232680045.IB','2026-01-04','2026-01-06').at(-1);
  expect(jan.body.coverageAlerts.missingWindInterbank).toEqual([]);
  await expect(page.locator('[data-coverage-banner]')).toHaveCount(0);
});

test('cloud entry has no sidebar or local management elements',async({page})=>{
  await page.goto('/index.cloud.html');await expect(page.locator('[data-cloud-shell]')).toBeVisible();
  await expect(page.getByText('比较篮为空，请在上方选券筛选中移入债券。')).toBeVisible();
  await expect(page.locator('aside')).toHaveCount(0);await expect(page.locator('[data-nav-item]')).toHaveCount(0);
  await expect(page.locator('body')).not.toContainText('数据集浏览器');
});
