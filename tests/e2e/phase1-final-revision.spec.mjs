import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';

const root=new URL('../../',import.meta.url).pathname;

async function openDataset(page){
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="dataset"]').click();
  await expect(page.locator('[data-bonds-table]')).toBeVisible();
}

test('directory separates cancel-page from clear-all and never touches the applied set',async({page})=>{
  await openDataset(page);
  // Apply A, then check everything on this page and confirm the clear-all button knows the count.
  await page.getByLabel('选择 148438.SZ').check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await expect(page.locator('[data-workbook-code]')).toHaveText('148438.SZ');

  await page.getByRole('button',{name:'全选本页'}).click();
  // Read the page size instead of assuming the golden library is still at full size.
  const pageSize=Number((await page.locator('[data-pending-count]').textContent()).replace(/[^\d]/g,''));
  expect(pageSize).toBeGreaterThan(0);
  await expect(page.getByRole('button',{name:new RegExp(`清空全部勾选（${pageSize}）`)})).toBeVisible();

  // Cancel-page removes only this page's checks (here: all 24, since the library is one page).
  await page.getByRole('button',{name:'取消本页勾选'}).click();
  await expect(page.locator('[data-pending-count]')).toContainText('0');
  // The applied workbook is untouched until 应用选择 is pressed again.
  await expect(page.locator('[data-workbook-code]')).toHaveText('148438.SZ');
  await expect(page.locator('[data-applied-count]')).toHaveText('1');

  // Clear-all also leaves the applied set alone.
  await page.getByRole('button',{name:'全选本页'}).click();
  await page.getByRole('button',{name:/清空全部勾选/}).click();
  await expect(page.locator('[data-pending-count]')).toContainText('0');
  await expect(page.locator('[data-workbook-code]')).toHaveText('148438.SZ');
});

test('re-applying with another bond keeps the current sheet, page and applied dates',async({page})=>{
  await openDataset(page);
  await page.getByLabel('选择 232680045.IB').check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await expect(page.locator('[data-workbook-code]')).toHaveText('232680045.IB');

  // Move to 逐笔成交 page 2 and apply a narrower date window that still has several pages.
  await page.getByRole('tab',{name:'逐笔成交'}).click();
  await expect(page.locator('[data-workbook] [data-pager-page]')).toHaveText('1 / 16');
  await page.getByRole('navigation',{name:'逐笔成交分页'}).getByRole('button',{name:'下一页'}).click();
  await expect(page.locator('[data-workbook] [data-pager-page]')).toHaveText('2 / 16');
  await page.getByLabel('明细开始日期').fill('2026-10-21');
  await page.getByLabel('明细结束日期').fill('2026-11-26');
  await page.getByRole('button',{name:'应用日期',exact:true}).click();
  await expect(page.locator('[data-applied-range]')).toHaveText('2026-10-21 至 2026-11-26');
  // Applying a new window legitimately returns to page 1; then page forward again so the
  // re-apply-with-another-bond case can prove the page survives.
  await expect(page.locator('[data-workbook] [data-pager-page]')).toHaveText('1 / 16');
  await page.getByRole('navigation',{name:'逐笔成交分页'}).getByRole('button',{name:'下一页'}).click();
  await expect(page.locator('[data-workbook] [data-pager-page]')).toHaveText('2 / 16');

  // Add a second bond and apply again: the viewed bond is unchanged, so the worksheet,
  // page and dates must all survive.
  await page.getByLabel('选择 102682614.IB').check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await expect(page.locator('[data-applied-count]')).toHaveText('2');
  await expect(page.locator('[data-workbook-code]')).toHaveText('232680045.IB');
  await expect(page.getByRole('tab',{name:'逐笔成交'})).toHaveAttribute('aria-selected','true');
  await expect(page.locator('[data-applied-range]')).toHaveText('2026-10-21 至 2026-11-26');
  await expect(page.locator('[data-workbook] [data-pager-page]')).toHaveText('2 / 16');
});

test('an invalid date keeps the current page and rows, and the error is shown',async({page})=>{
  await openDataset(page);
  await page.getByLabel('选择 232680045.IB').check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await page.getByRole('tab',{name:'逐笔成交'}).click();
  await expect(page.locator('[data-workbook] [data-pager-page]')).toHaveText('1 / 16');
  await page.getByRole('navigation',{name:'逐笔成交分页'}).getByRole('button',{name:'下一页'}).click();
  await expect(page.locator('[data-workbook] [data-pager-page]')).toHaveText('2 / 16');
  const firstDate=await page.locator('table[data-raw-table="dm_trades"] tbody tr td:first-child').first().textContent();

  // Reversed range: rejected, same page, same rows, no extra query.
  let detailRequests=0;
  page.on('request',request=>{if(/\/api\/dataset\/bonds\/[^/]+\/[^/]+$/.test(new URL(request.url()).pathname))detailRequests++});
  await page.getByLabel('明细开始日期').fill('2026-11-26');
  await page.getByLabel('明细结束日期').fill('2026-10-21');
  await page.getByRole('button',{name:'应用日期',exact:true}).click();
  await expect(page.locator('[data-date-error]')).toContainText('开始日期须早于或等于结束日期');
  await expect(page.locator('[data-workbook] [data-pager-page]')).toHaveText('2 / 16');
  await expect(page.locator('table[data-raw-table="dm_trades"] tbody tr td:first-child').first()).toHaveText(firstDate);
  expect(detailRequests).toBe(0);
});

test('switching worksheets discards an unapplied date draft',async({page})=>{
  await openDataset(page);
  await page.getByLabel('选择 232680045.IB').check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await page.getByRole('tab',{name:'每日估值'}).click();
  await expect(page.locator('[data-applied-range]')).toHaveText('2025-01-01 至 2027-12-31');
  await page.getByLabel('明细开始日期').fill('2026-01-01');
  await page.getByLabel('明细结束日期').fill('2026-02-01');
  // Switch away without applying, then back: the draft must be gone, applied range intact.
  await page.getByRole('tab',{name:'逐笔成交'}).click();
  await page.getByRole('tab',{name:'每日估值'}).click();
  await expect(page.getByLabel('明细开始日期')).toHaveValue('2025-01-01');
  await expect(page.getByLabel('明细结束日期')).toHaveValue('2027-12-31');
  await expect(page.locator('[data-applied-range]')).toHaveText('2025-01-01 至 2027-12-31');
});

test('full range covers the table own records, outside the calendar envelope',async({page})=>{
  await openDataset(page);
  await page.getByLabel('选择 232680045.IB').check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await page.getByRole('tab',{name:'Wind 银行间日量价'}).click();
  await expect(page.locator('table[data-raw-table="wind_interbank_daily"] tbody tr').first()).toBeVisible();
  // The Wind rows live in January while the DM valuation span starts in October.
  await expect(page.locator('[data-table-bounds]')).toContainText('2026-01-04');
  await page.getByRole('button',{name:'全区间',exact:true}).click();
  await expect(page.locator('[data-applied-range]')).toHaveText('2026-01-04 至 2026-01-06');
  await expect(page.locator('[data-workbook] [data-pager-total]')).toHaveText('3');
});

test('bond basics render as a vertical field view with name, raw field, value and unit',async({page})=>{
  await openDataset(page);
  await page.getByLabel('选择 232680045.IB').check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  const view=page.locator('[data-field-view]');
  await expect(view).toBeVisible();
  // No horizontal time-series table is used for 基本要素.
  await expect(page.locator('table[data-raw-table="bonds"]')).toHaveCount(0);
  await expect(view.locator('thead')).toContainText('字段名称');
  await expect(view.locator('thead')).toContainText('值');
  await expect(view.locator('thead')).toContainText('单位');
  await expect(view.locator('[data-field="bond_code"]')).toContainText('232680045.IB');
  await expect(view.locator('[data-field="issue_size_wan"] td').nth(0)).toBeVisible();
  // Raw field names appear when toggled, alongside the human label.
  await page.getByLabel('显示原始字段名').check();
  await expect(view.locator('thead')).toContainText('原始字段');
  await expect(view.locator('[data-field="bond_code"] code')).toHaveText('bond_code');
});

test('coverage shows balance precision and Wind coverage as separate facts',async({page})=>{
  await openDataset(page);
  // 232680045.IB has no balance rows and 27 missing Wind days.
  const row=page.locator('tr[data-row-id="232680045.IB"]');
  await expect(row.locator('[data-balance-precision]')).toHaveAttribute('data-balance-precision','none');
  await expect(row.locator('[data-balance-precision]')).toHaveText('暂无存量记录');
  await expect(row.locator('[data-wind-coverage]')).toHaveText('缺银行间量价 27 日');
  // This bond has aggregate rows in the window, so 0 is a real observed zero.
  await expect(row.locator('[data-trade-days]')).toHaveText('0');
  // A bond with no aggregate row in the window has UNKNOWN trade days, shown as an em dash.
  // (149358.SZ has no daily rows at all in the golden sample.)
  await expect(page.locator('tr[data-row-id="149358.SZ"] [data-trade-days]')).toHaveText('—');

  // 232480007.IB HAS exact balances but 29 missing Wind days.
  const exact=page.locator('tr[data-row-id="232480007.IB"]');
  await expect(exact.locator('[data-balance-precision]')).toHaveText('Wind 精确存量');
  await expect(exact.locator('[data-wind-coverage]')).toHaveText('缺银行间量价 29 日');

  // A bond with no Wind rows at all is "not collected", never "complete".
  const sparse=page.locator('tr[data-row-id="012680492.IB"]');
  await expect(sparse.locator('[data-wind-coverage]')).toContainText('缺银行间量价');

  // An exchange bond marks Wind as not applicable.
  const exchange=page.locator('tr[data-row-id="148438.SZ"]');
  await expect(exchange.locator('[data-wind-coverage]')).toHaveText('银行间量价不适用');
});

test('public reference tables freeze both identity and date columns',async({page})=>{
  await page.setViewportSize({width:900,height:900});
  await openDataset(page);
  await page.getByRole('button',{name:'公共参考表',exact:true}).click();
  await expect(page.locator('table[data-raw-table="market_calendar"] tbody tr').first()).toBeVisible();
  const frozen=page.locator('[data-raw-table="market_calendar"] thead th.freeze-field');
  await expect(frozen).toHaveCount(2);
  await expect(frozen.nth(0)).toHaveText('市场');
  await expect(frozen.nth(1)).toHaveText('日期');
  await page.getByRole('tab',{name:'基准曲线',exact:true}).click();
  await expect(page.locator('[data-raw-table="benchmark_curves"] thead th.freeze-field')).toHaveCount(2);
});

test('conflict list keeps the full primary key visible when scrolled',async({page})=>{
  await page.setViewportSize({width:1100,height:900});
  await openDataset(page);
  await page.getByRole('button',{name:'导入 / 导出数据包',exact:true}).click();
  await page.getByRole('button',{name:'导入预检',exact:true}).click();
  await page.locator('input[type="file"]').setInputFiles(root+'.tmp/e2e-conflicts.sqlite');
  await page.getByRole('button',{name:'上传并校验'}).click();
  await expect(page.locator('[data-conflict-table] tbody tr')).toHaveCount(50);
  const frozen=page.locator('[data-conflict-table] thead th.freeze-field');
  await expect(frozen).toHaveCount(3);
  await expect(frozen.nth(2)).toContainText('主键');
  const region=page.locator('[data-scroll-region="conflicts"]');
  await region.evaluate(node=>{node.scrollLeft=420});
  const geometry=await region.evaluate(node=>{
    const box=node.getBoundingClientRect();
    const third=node.querySelector('tbody tr td.freeze-col-2').getBoundingClientRect();
    return {regionLeft:box.left,thirdLeft:third.left,text:node.querySelector('tbody tr td.freeze-col-2').textContent};
  });
  // Still a readable date-bearing key, and still inside the region.
  expect(geometry.text).toMatch(/日期=\d{4}-\d{2}-\d{2}/);
  expect(geometry.thirdLeft).toBeGreaterThanOrEqual(geometry.left??geometry.regionLeft-1);
});
