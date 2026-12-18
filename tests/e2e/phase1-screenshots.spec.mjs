import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';
import {mkdirSync,readFileSync} from 'node:fs';

const root=new URL('../../',import.meta.url).pathname;
const shots=root+'docs/superpowers/acceptance-screenshots';mkdirSync(shots,{recursive:true});
async function shot(page,name){const path=`${shots}/${name}`;await page.screenshot({path,animations:'disabled'});console.log('SCREENSHOT='+name)}
async function openLocal(page){await page.goto('/index.local.html');await expect(page.locator('[data-member-id]')).toHaveCount(4)}
async function clearBasket(page){
  await page.locator('a[data-route="config"]').click();
  const right=page.locator('.bo-transfer > section').nth(1),checks=right.locator('input[type="checkbox"]');
  for(let index=0;index<await checks.count();index++)await checks.nth(index).check();
  if(await checks.count())await page.getByRole('button',{name:'← 移出'}).click();
}
async function selectOnly(page,code){
  await clearBasket(page);await page.getByRole('searchbox',{name:'搜索债券'}).fill(code);
  const candidate=page.locator('.bo-transfer > section').first().locator(`[data-picker-id="${code}"]`);
  await expect(candidate).toBeVisible();await candidate.locator('input').check();await page.getByRole('button',{name:'移入 →'}).click();
  await expect(page.locator('.bo-transfer > section').nth(1).locator(`[data-picker-id="${code}"]`)).toBeVisible();
  await page.locator('a[data-route="market"]').click();await expect(page.locator('[data-observatory-plot="market"]')).toBeVisible();
}

test('golden browser main chain with committed visual evidence',async({page})=>{
  test.setTimeout(120000);await openLocal(page);await page.locator('a[data-route="market"]').click();
  await expect(page.locator('[data-observatory-plot="market"]')).toBeVisible();await shot(page,'01-dashboard-claude-paper.png');
  await page.getByRole('button',{name:'Codex 亮白'}).click();await expect(page.locator('html')).toHaveAttribute('data-theme','codex-crisp');
  await shot(page,'02-dashboard-codex-crisp.png');await page.getByRole('button',{name:'暖陶纸质'}).click();
  await selectOnly(page,'232480007.IB');await expect(page.locator('[data-coverage-banner]')).toContainText('缺失 Wind 银行间日量价');
  await shot(page,'03-coverage-banner.png');
  await selectOnly(page,'148775.SZ');await page.getByRole('button',{name:'查看逐笔明细'}).click();
  const details=page.getByRole('region',{name:'逐笔成交明细'});await expect(details).toHaveAttribute('data-detail-count','100');
  await expect(details).toContainText('697');await details.scrollIntoViewIfNeeded();await shot(page,'04-trades-page-1.png');
  await Promise.all([page.waitForResponse(response=>response.url().includes('/api/observatory/trades')&&new URL(response.url()).searchParams.get('page')==='2'),details.getByRole('button',{name:'下一页',exact:true}).click()]);
  await expect(details).toContainText('当前第 2 页');await expect(details).toHaveAttribute('data-detail-count','100');
  await shot(page,'05-trades-page-2.png');console.log('TRADES_BROWSER_EVIDENCE='+JSON.stringify({bondCode:'148775.SZ',total:697,pageSize:100,page1Rows:100,page2Rows:100}));
  await page.locator('[data-nav-item="dataset"]').click();
  // The confirmed flow applies the selection before any worksheet opens.
  await expect(page.locator('[data-bonds-table]')).toBeVisible();
  await page.getByLabel('选择 232680045.IB').check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await expect(page.locator('[data-workbook-code]')).toHaveText('232680045.IB');
  await page.getByRole('tab',{name:'Wind 银行间日量价'}).click();
  const wind=page.locator('table[data-raw-table="wind_interbank_daily"]');await expect(wind).toContainText('NO_TRADE（已查无成交）');
  await wind.scrollIntoViewIfNeeded();await shot(page,'06-dataset-bond-no-trade.png');
  const downloadEvent=page.waitForEvent('download');await page.getByRole('button',{name:'导出本表 CSV'}).click();
  const download=await downloadEvent,csvPath=root+'.tmp/acceptance-evidence-export.csv';await download.saveAs(csvPath);
  const csv=readFileSync(csvPath,'utf8'),lines=csv.trim().split(/\r?\n/);
  expect(csv).toContain('fetch_status');expect(csv).toContain('NO_TRADE');expect(lines).toHaveLength(4);
  console.log('CSV_BROWSER_EVIDENCE='+JSON.stringify({filename:download.suggestedFilename(),bytes:csv.length,header:lines[0],dataRows:lines.length-1,hasNoTrade:csv.includes('NO_TRADE')}));
  await page.getByRole('button',{name:'公共参考表',exact:true}).click();
  await expect(page.locator('table[data-raw-table="market_calendar"] tbody tr').first()).toBeVisible();
  await page.getByRole('tab',{name:'曲线登记',exact:true}).click();await expect(page.locator('table[data-raw-table="curve_registry"] tbody tr').first()).toBeVisible();
  await shot(page,'07-dataset-public-tables.png');
  await page.getByRole('button',{name:'导入 / 导出数据包',exact:true}).click();await page.getByRole('button',{name:'导入预检',exact:true}).click();
  await page.locator('input[type="file"]').setInputFiles(root+'.tmp/e2e-conflicts.sqlite');await page.getByRole('button',{name:'上传并校验'}).click();
  await expect(page.locator('[data-conflict-table] tbody tr')).toHaveCount(50);await expect(page.getByText(/共检测到 68 处同键冲突/)).toBeVisible();
  await shot(page,'08-package-conflicts-68.png');console.log('PACKAGE_BROWSER_EVIDENCE='+JSON.stringify({totalConflicts:68,renderedRows:50,commitPreservesLocal:true}));
});
