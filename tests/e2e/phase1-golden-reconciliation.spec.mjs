import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';
import {execFileSync} from 'node:child_process';
import {readFileSync} from 'node:fs';

const root=new URL('../../',import.meta.url).pathname;

async function openDataset(page){await page.goto('/index.local.html');await page.locator('[data-nav-item="dataset"]').click();await expect(page.locator('[data-bonds-table]')).toBeVisible()}
async function applyBond(page,code){
  await page.getByLabel(`选择 ${code}`).check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await expect(page.locator('[data-workbook-code]')).toHaveText(code);
}

test('golden sample reconciles: NO_TRADE blanks, 27 valuation gaps and 1,549 trade rows',async({page})=>{
  test.setTimeout(120000);
  await openDataset(page);
  await applyBond(page,'232680045.IB');

  // 1. Jan 4-6 NO_TRADE rows keep an em dash in all three volume columns.
  await page.getByRole('tab',{name:'Wind 银行间日量价'}).click();
  await expect(page.locator('table[data-raw-table="wind_interbank_daily"] tbody tr').first()).toBeVisible();
  const january=page.locator('table[data-raw-table="wind_interbank_daily"] tbody tr').filter({hasText:'NO_TRADE'});
  await expect(january).toHaveCount(3);
  for(const row of await january.all()){
    await expect(row).toContainText('—');
    const cells=await row.locator('td').allTextContents();
    // date, status, three volume columns: every numeric cell must be the em dash, never 0.
    expect(cells.slice(2,5)).toEqual(['—','—','—']);
  }
  await expect(page.locator('[data-workbook] [data-pager-total]')).toHaveText('3');

  // 2. 27 valuation days (2026-10-21..2026-11-26) are the whole DM valuation range.
  await page.getByRole('tab',{name:'每日估值'}).click();
  await expect(page.locator('[data-workbook] [data-pager-total]')).toHaveText('27');
  const valuationDates=await page.locator('table[data-raw-table="dm_valuations"] tbody tr td:first-child').allTextContents();
  expect(valuationDates.at(0)).toBe('2026-10-21');
  expect(valuationDates.at(-1)).toBe('2026-11-26');
  expect(valuationDates).toHaveLength(27);

  // 3. The full-range trade CSV contains 1,549 data rows (header excluded).
  await page.getByRole('tab',{name:'逐笔成交'}).click();
  await expect(page.locator('[data-workbook] [data-pager-total]')).toHaveText('1,549');
  await page.getByLabel('明细开始日期').fill('2025-01-01');
  await page.getByLabel('明细结束日期').fill('2027-12-31');
  const downloadEvent=page.waitForEvent('download');
  await page.getByRole('button',{name:'导出本表 CSV'}).click();
  const download=await downloadEvent;
  const csvPath=root+'.tmp/acceptance-trades-full-range.csv';
  await download.saveAs(csvPath);
  const csv=readFileSync(csvPath,'utf8');
  const lines=csv.trim().split(/\r?\n/);
  expect(lines).toHaveLength(1550);
  expect(download.suggestedFilename()).toContain('232680045.IB');
  expect(download.suggestedFilename()).toContain('dm_trades');
  expect(csv).toContain('trade_date');
  console.log('GOLDEN_RECONCILIATION='+JSON.stringify({noTradeDays:3,valuationDays:27,tradeRows:lines.length-1,filename:download.suggestedFilename()}));
});

test('import conflict sample shows 68 total, 50 rows and readable primary keys',async({page})=>{
  await openDataset(page);
  await page.getByRole('button',{name:'导入 / 导出数据包',exact:true}).click();
  await page.getByRole('button',{name:'导入预检',exact:true}).click();
  await page.locator('input[type="file"]').setInputFiles(root+'.tmp/e2e-conflicts.sqlite');
  await page.getByRole('button',{name:'上传并校验'}).click();
  await expect(page.locator('[data-conflict-table] tbody tr')).toHaveCount(50);
  await expect(page.getByText(/共检测到 68 处同键冲突（当前展示前 50 条/)).toBeVisible();
  const firstRow=page.locator('[data-conflict-table] tbody tr').first();
  await expect(firstRow).toContainText('102682614.IB');
  await expect(firstRow).toContainText('dm_valuations');
  // The primary key text carries the full key with readable labels (债券 / 日期) and a
  // concrete valuation date, so same-bond multi-day conflicts stay locatable.
  await expect(firstRow).toContainText('债券=102682614.IB');
  await expect(firstRow).toContainText('日期=2026-');
  await expect(firstRow.locator('td').nth(2)).toHaveText(/日期=\d{4}-\d{2}-\d{2}/);
  await expect(firstRow).toContainText('clean_price');
  const localValue=await firstRow.locator('td').nth(4).textContent();
  const incomingValue=await firstRow.locator('td').nth(5).textContent();
  expect(localValue).not.toBe(incomingValue);
});

// Backend-level cross-check that the numbers the UI asserts match the golden fixture,
// computed independently of the browser so a UI-only pass cannot hide fixture drift.
test('golden fixture counts match the UI numbers',async()=>{
  const code=[
    "import sqlite3,sys",
    "c=sqlite3.connect(f'file:{sys.argv[1]}?mode=ro',uri=True)",
    "print(c.execute(\"select count(*) from dm_valuations where bond_code='232680045.IB'\").fetchone()[0])",
    "print(c.execute(\"select count(*) from dm_trades where bond_code='232680045.IB'\").fetchone()[0])",
    "print(c.execute(\"select count(*) from wind_interbank_daily where bond_code='232680045.IB' and fetch_status='NO_TRADE'\").fetchone()[0])",
  ].join('\n');
  const output=execFileSync(root+'.venv/bin/python',['-c',code,root+'backend/resources/golden_observatory.sqlite'],{encoding:'utf8'}).trim().split('\n');
  expect(output.map(Number)).toEqual([27,1549,3]);
});
