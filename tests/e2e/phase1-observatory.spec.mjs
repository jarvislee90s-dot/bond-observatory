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

test('coverage alerts distinguish approximate, missing Wind and NO_TRADE-only samples',async({page})=>{
  test.setTimeout(90000);await openLocal(page);
  await selectOnly(page,'240531.SH');await expect(page.locator('[data-coverage-banner]')).toContainText('DM 发行规模近似存量');
  await selectOnly(page,'232480007.IB');await expect(page.locator('[data-coverage-banner]')).toContainText('缺失 Wind 银行间日量价');
  expect(Number(await page.locator('[data-coverage-banner] .num').first().textContent())).toBeGreaterThanOrEqual(15);
  await selectOnly(page,'232680045.IB');await expect(page.locator('[data-coverage-banner]')).toHaveCount(0);
});

test('cloud entry has no sidebar or local management elements',async({page})=>{
  await page.goto('/index.cloud.html');await expect(page.locator('[data-cloud-shell]')).toBeVisible();
  await expect(page.getByText('比较篮为空，请在上方选券筛选中移入债券。')).toBeVisible();
  await expect(page.locator('aside')).toHaveCount(0);await expect(page.locator('[data-nav-item]')).toHaveCount(0);
  await expect(page.locator('body')).not.toContainText('数据集浏览器');
});
