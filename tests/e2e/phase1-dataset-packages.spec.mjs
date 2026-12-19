import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';

const root=new URL('../../',import.meta.url).pathname;

/** Opens the dataset page and applies exactly one bond through the confirmed flow:
 *  check the row, click 应用选择, then wait for that bond's basic elements. The old
 *  "click the code to open" shortcut is intentionally gone, so every case uses this. */
async function openDataset(page){await page.goto('/index.local.html');await page.locator('[data-nav-item="dataset"]').click();await expect(page.locator('[data-bonds-table]')).toBeVisible()}
async function applyBond(page,code){
  await page.getByLabel(`选择 ${code}`).check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await expect(page.locator('[data-workbook-code]')).toHaveText(code);
  // 基本要素 is a vertical field view, not a horizontal time-series table.
  await expect(page.locator('[data-field-view]')).toBeVisible();
}

test('single-bond workbook, NO_TRADE semantics and public reference tabs',async({page})=>{
  await openDataset(page);
  // Nothing is applied yet: the workbook shows the explicit empty state, not a table.
  await expect(page.locator('[data-workbook-empty]')).toContainText('请勾选债券并点击「应用选择」');
  await expect(page.locator('table[data-raw-table="bonds"]')).toHaveCount(0);

  await applyBond(page,'232680045.IB');
  // The workbook opens on the first worksheet (基本要素) as a vertical field view.
  await expect(page.locator('[data-field-view]')).toBeVisible();
  await expect(page.locator('[data-field="bond_code"]')).toContainText('232680045.IB');
  await expect(page.locator('[data-date-static]')).toBeVisible();
  await expect(page.getByLabel('明细开始日期')).toHaveCount(0);

  await page.getByRole('tab',{name:'Wind 银行间日量价'}).click();
  await expect(page.locator('table[data-raw-table="wind_interbank_daily"]')).toContainText('NO_TRADE（已查无成交）');
  const noTrade=page.locator('table[data-raw-table="wind_interbank_daily"] tbody tr').filter({hasText:'NO_TRADE'}).first();
  await expect(noTrade).toContainText('—');
  // Three NO_TRADE days are the whole Wind history for this bond; the pager reports the real total.
  await expect(page.locator('[data-workbook] [data-pager-total]')).toHaveText('3');

  // A non-interbank bond marks the Wind sheet as not applicable instead of showing fake rows.
  await page.getByRole('button',{name:'债券数据',exact:true}).click();
  await page.getByRole('button',{name:/清空全部勾选/}).click();
  await applyBond(page,'148775.SZ');
  await page.getByRole('tab',{name:/Wind 银行间日量价/}).click();
  await expect(page.locator('[data-market-inapplicable]')).toContainText('仅适用于银行间债券');

  await page.getByRole('button',{name:'公共参考表',exact:true}).click();
  for(const [label,table] of [['交易日历','market_calendar'],['曲线登记','curve_registry'],['基准曲线','benchmark_curves']]){
    await page.getByRole('tab',{name:label,exact:true}).click();
    await expect(page.locator(`table[data-raw-table="${table}"] tbody tr`).first()).toBeVisible();
    await expect(page.locator(`[data-scroll-region="${table}"] thead th`).first()).toHaveCSS('position','sticky');
  }
  // Switching back to the bond view restores the applied selection and its current bond.
  await page.getByRole('button',{name:'债券数据',exact:true}).click();
  await expect(page.locator('[data-workbook-code]')).toHaveText('148775.SZ');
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
  // The conflict list keeps both identifying columns frozen while the drawer scrolls sideways.
  const firstHeader=page.locator('[data-conflict-table] thead th').first();
  await expect(firstHeader).toHaveClass(/freeze-field/);
  await expect(firstHeader).toHaveCSS('position','sticky');
  const commit=page.getByRole('button',{name:'确认写入有效数据'});
  await commit.click();
  await expect(page.getByText(/已写入 1 行/)).toBeVisible();
  // After the commit settles the page-level toggle is usable again and the drawer closes.
  await expect(page.getByRole('button',{name:'导入 / 导出数据包',exact:true})).toBeEnabled();
  await page.getByRole('button',{name:'导入 / 导出数据包',exact:true}).click();
  await expect(page.locator('[data-conflict-table]')).toHaveCount(0);
});

test('delete cancellation and both confirmed deletion modes',async({page})=>{
  test.setTimeout(90000);await openDataset(page);let deleteRequests=0;page.on('request',request=>{if(request.url().endsWith('/api/dataset/delete'))deleteRequests++});
  await applyBond(page,'148610.SZ');
  const firstDate=await page.locator('[data-field="bond_code"] td').first().textContent();
  await page.getByRole('tab',{name:'每日估值'}).click();
  const firstValuationDate=await page.locator('table[data-raw-table="dm_valuations"] tbody tr').first().locator('td').first().textContent();
  await page.getByLabel('明细开始日期').fill(firstValuationDate);await page.getByLabel('明细结束日期').fill(firstValuationDate);
  await Promise.all([page.waitForResponse(response=>response.url().includes('/api/dataset/bonds/148610.SZ/dm_valuations')),page.getByRole('button',{name:'应用日期',exact:true}).click()]);
  const before=await page.locator('table[data-raw-table="dm_valuations"] tbody tr').count();
  expect(firstDate).toBeTruthy();
  await page.getByLabel('删除模式').selectOption('bond');await page.getByRole('button',{name:'删除所勾选的 1 只'}).click();
  await page.getByRole('button',{name:'取消',exact:true}).click();expect(deleteRequests).toBe(0);
  await page.getByLabel('删除模式').selectOption('date_range');await page.getByRole('button',{name:'删除所勾选的 1 只'}).click();
  await Promise.all([page.waitForResponse(response=>response.url().endsWith('/api/dataset/delete')),page.getByRole('button',{name:'确认删除'}).click()]);
  await expect(page.locator('table[data-raw-table="dm_valuations"] tbody tr')).toHaveCount(Math.max(0,before-1));
  // The applied bond stays in the workbook after a range delete; the whole-bond delete removes it.
  await expect(page.locator('[data-workbook-code]')).toHaveText('148610.SZ');
  await page.getByLabel('选择 148610.SZ').check();await page.getByLabel('删除模式').selectOption('bond');await page.getByRole('button',{name:'删除所勾选的 1 只'}).click();
  await Promise.all([page.waitForResponse(response=>response.url().endsWith('/api/dataset/delete')),page.getByRole('button',{name:'确认删除'}).click()]);
  await expect(page.getByRole('button',{name:'148610.SZ',exact:true})).toHaveCount(0);
  // With no applied bond left the workbook returns to its empty state.
  await expect(page.locator('[data-workbook-empty]')).toBeVisible();
  expect(deleteRequests).toBe(2);
});

test('settings exposes real v2 status and no privileged controls',async({page})=>{
  await page.goto('/index.local.html');await page.locator('[data-nav-item="settings"]').click();
  await expect(page.getByText(/Schema v2 ·/)).toBeVisible();await expect(page.getByText('2027-12-31')).toBeVisible();
  await expect(page.locator('body')).toContainText('observatory_v2.sqlite');await expect(page.getByRole('button',{name:'数据包导入 / 导出'})).toBeVisible();
  // Phase 2 adds a DM credential form, but no administrator/privileged unlock: the only
  // password field belongs to the DM account card and never holds a value until typed.
  const passwordFields=page.locator('input[type="password"]');
  await expect(passwordFields).toHaveCount(1);
  await expect(page.locator('section[aria-label="DM 账号"] input[type="password"]')).toHaveCount(1);
  await expect(passwordFields).toHaveValue('');
  await expect(page.locator('body')).not.toContainText('管理员');
});
