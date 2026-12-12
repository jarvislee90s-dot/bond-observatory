import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';

const root=new URL('../../',import.meta.url).pathname;
async function openDataset(page){await page.goto('/index.local.html');await page.locator('[data-nav-item="dataset"]').click();await expect(page.getByRole('button',{name:'232680045.IB',exact:true})).toBeVisible()}

test('nine-table browser, NO_TRADE semantics and public reference tabs',async({page})=>{
  await openDataset(page);await page.getByRole('button',{name:'232680045.IB',exact:true}).click();
  await page.getByRole('button',{name:'Wind 银行间日量价',exact:true}).click();
  await expect(page.locator('table[data-raw-table="wind_interbank_daily"]')).toContainText('NO_TRADE（已查无成交）');
  const noTrade=page.locator('table[data-raw-table="wind_interbank_daily"] tbody tr').filter({hasText:'NO_TRADE'}).first();
  await expect(noTrade).toContainText('—');
  await page.getByRole('button',{name:'公共参考表（3 张公共基础设施表）'}).click();
  for(const [label,table] of [['交易日历','market_calendar'],['曲线登记','curve_registry'],['基准曲线','benchmark_curves']]){
    await page.getByRole('button',{name:label,exact:true}).click();await expect(page.locator(`table[data-raw-table="${table}"] tbody tr`).first()).toBeVisible();
  }
});

test('package blocked preview, 68-conflict cap and real commit',async({page})=>{
  await openDataset(page);await page.getByRole('button',{name:'导入 / 导出数据包',exact:true}).click();
  await page.getByRole('button',{name:'导入预检',exact:true}).click();
  await page.locator('input[type="file"]').setInputFiles(root+'.tmp/e2e-blocked.sqlite');
  await page.getByRole('button',{name:'上传并校验'}).click();await expect(page.getByText('拦截 1 只。')).toBeVisible();
  await expect(page.getByRole('button',{name:'确认写入有效数据'})).toBeDisabled();
  await page.locator('input[type="file"]').setInputFiles(root+'.tmp/e2e-conflicts.sqlite');
  await page.getByRole('button',{name:'上传并校验'}).click();await expect(page.locator('[data-conflict-table] tbody tr')).toHaveCount(50);
  await expect(page.getByText(/共检测到 68 处同键冲突（当前展示前 50 条/)).toBeVisible();
  await page.getByRole('button',{name:'确认写入有效数据'}).click();await expect(page.getByText(/已写入 1 行/)).toBeVisible();
});

test('delete cancellation and both confirmed deletion modes',async({page})=>{
  test.setTimeout(90000);await openDataset(page);let deleteRequests=0;page.on('request',request=>{if(request.url().endsWith('/api/dataset/delete'))deleteRequests++});
  await page.getByRole('button',{name:'148610.SZ',exact:true}).click();
  const firstDate=await page.locator('table[data-raw-table="dm_valuations"] tbody tr').first().locator('td').nth(1).textContent();
  await page.getByLabel('明细开始日期').fill(firstDate);await page.getByLabel('明细结束日期').fill(firstDate);
  await Promise.all([page.waitForResponse(response=>response.url().includes('/api/dataset/bonds/148610.SZ/dm_valuations')),page.getByRole('button',{name:'按日期过滤'}).click()]);
  const before=await page.locator('table[data-raw-table="dm_valuations"] tbody tr').count();
  await page.getByLabel('选择 148610.SZ').check();await page.getByLabel('删除模式').selectOption('bond');await page.getByRole('button',{name:'删除所选'}).click();
  await page.getByRole('button',{name:'取消',exact:true}).click();expect(deleteRequests).toBe(0);
  await page.getByLabel('删除模式').selectOption('date_range');await page.getByRole('button',{name:'删除所选'}).click();
  await Promise.all([page.waitForResponse(response=>response.url().endsWith('/api/dataset/delete')),page.getByRole('button',{name:'确认删除'}).click()]);
  await expect(page.locator('table[data-raw-table="dm_valuations"] tbody tr')).toHaveCount(Math.max(0,before-1));
  await page.getByLabel('选择 148610.SZ').check();await page.getByLabel('删除模式').selectOption('bond');await page.getByRole('button',{name:'删除所选'}).click();
  await Promise.all([page.waitForResponse(response=>response.url().endsWith('/api/dataset/delete')),page.getByRole('button',{name:'确认删除'}).click()]);
  await expect(page.getByRole('button',{name:'148610.SZ',exact:true})).toHaveCount(0);expect(deleteRequests).toBe(2);
});

test('settings exposes real v2 status and no privileged controls',async({page})=>{
  await page.goto('/index.local.html');await page.locator('[data-nav-item="settings"]').click();
  await expect(page.getByText(/Schema v2 ·/)).toBeVisible();await expect(page.getByText('2027-12-31')).toBeVisible();
  await expect(page.locator('body')).toContainText('observatory_v2.sqlite');await expect(page.getByRole('button',{name:'数据包导入 / 导出'})).toBeVisible();
  await expect(page.locator('input[type="password"]')).toHaveCount(0);
});
