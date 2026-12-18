import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';
import {readFileSync} from 'node:fs';
import {execFileSync} from 'node:child_process';

const root=new URL('../../',import.meta.url).pathname;
const PY=root+'.venv/bin/python';

async function openDataset(page){
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="dataset"]').click();
  await expect(page.locator('[data-bonds-table]')).toBeVisible();
}
async function applyBonds(page,codes){
  for(const code of codes)await page.getByLabel(`选择 ${code}`).check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await expect(page.locator('[data-workbook-code]')).toHaveText(codes[0]);
  await expect(page.locator('[data-field-view]')).toBeVisible();
}

test('settings drawer is idle: no repeated export-scope requests',async({page})=>{
  let requests=0;
  page.on('request',request=>{if(request.url().includes('/api/dataset/export-scope'))requests++});
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="settings"]').click();
  await page.getByRole('button',{name:'数据包导入 / 导出'}).click();
  await expect(page.getByLabel('导出范围')).toBeVisible();
  // Let the initial query land, then prove the idle drawer stops querying.
  await expect.poll(async()=>Number((await page.getByLabel('导出范围').textContent()).match(/本地全库（(\d+)/)?.[1]||0)).toBeGreaterThan(0);
  const afterOpen=requests;
  await page.waitForTimeout(4000);
  expect(requests-afterOpen).toBe(0);
});

test('full-range bounds response for the previous bond never changes the current bond',async({page})=>{
  await openDataset(page);
  await applyBonds(page,['232680045.IB','102682614.IB']);
  await page.getByRole('tab',{name:'Wind 银行间日量价'}).click();
  await expect(page.locator('table[data-raw-table="wind_interbank_daily"] tbody tr').first()).toBeVisible();
  const before=await page.locator('[data-applied-range]').textContent();

  let release;
  const held=new Promise(resolve=>{release=resolve});
  await page.route('**/api/dataset/table-bounds*',async route=>{
    const url=new URL(route.request().url());
    if(url.searchParams.get('bond_code')==='232680045.IB'){await held}
    await route.continue();
  });
  const aBounds=page.waitForResponse(r=>r.url().includes('/api/dataset/table-bounds')&&r.url().includes('232680045.IB'));
  await page.getByRole('button',{name:'全区间',exact:true}).click();
  // Switch to B while A's bounds response is still held.
  await page.getByRole('button',{name:'切换至 102682614.IB'}).click();
  await expect(page.locator('[data-workbook-code]')).toHaveText('102682614.IB');
  release();
  await aBounds;
  // Give React a beat to (incorrectly) apply the late A range.
  await page.waitForTimeout(600);
  await expect(page.locator('[data-workbook-code]')).toHaveText('102682614.IB');
  const after=await page.locator('[data-applied-range]').textContent();
  expect(after).toBe(before);
  // A's Wind span must not appear as B's applied range.
  expect(after).not.toContain('2026-01-04');
});

test('mixed exact and approximate balance rows are labelled as partially exact',async({page})=>{
  // Build an isolated copy with one mixed bond; never touches the shared e2e database or
  // the user data directory.
  const mixed=root+'.tmp/e2e-mixed-balance.sqlite';
  execFileSync(PY,['-c',
    "import sqlite3,shutil,sys\nshutil.copy2(sys.argv[1],sys.argv[2])\nc=sqlite3.connect(sys.argv[2])\nc.execute(\"insert into historical_outstanding(bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at) values('232680045.IB','2026-01-05',1000.0,1,'DM 发行规模近似','2026-12-06T00:00:00Z')\")\nc.execute(\"update historical_outstanding set is_approx=0 where bond_code='232680045.IB' and trade_date='2026-01-05'\")\nc.execute(\"insert into historical_outstanding(bond_code,trade_date,outstanding_wan,is_approx,source_label,imported_at) values('232680045.IB','2026-01-06',1000.0,1,'DM 发行规模近似','2026-12-06T00:00:00Z')\")\nc.commit()",
    root+'backend/resources/golden_observatory.sqlite',mixed]);
  const out=execFileSync(PY,['-c',
    "import sys,json\nsys.path.insert(0,sys.argv[3])\nfrom backend.app.db.connection import open_connection\nfrom backend.app.services.observatory_query import _coverage_for\nc=open_connection(sys.argv[1])\nprint(json.dumps(_coverage_for(c,'232680045.IB','2025-01-01','2027-12-31')))",
    mixed,root,root],{encoding:'utf8'});
  const coverage=JSON.parse(out);
  expect(coverage.balanceExactRows).toBeGreaterThan(0);
  expect(coverage.balanceApproxRows).toBeGreaterThan(0);
  expect(coverage.balancePrecision).toBe('mixed');
});

test('a held full-range response from the previous sheet cannot change the new sheet dates',async({page})=>{
  // Same bond, same revision, DIFFERENT sheet: the guard must include the sheet, otherwise
  // the Wind table's 2026-01-04..01-06 span gets applied to 每日估值 (which lives in Oct-Nov).
  await openDataset(page);
  await applyBonds(page,['232680045.IB']);
  await page.getByRole('tab',{name:'Wind 银行间日量价'}).click();
  await expect(page.locator('table[data-raw-table="wind_interbank_daily"] tbody tr').first()).toBeVisible();
  const before=await page.locator('[data-applied-range]').textContent();

  let release;
  const held=new Promise(resolve=>{release=resolve});
  await page.route('**/api/dataset/table-bounds*',async route=>{
    const url=new URL(route.request().url());
    if(url.searchParams.get('table')==='wind_interbank_daily'){await held}
    await route.continue();
  });
  const oldBounds=page.waitForResponse(r=>r.url().includes('/api/dataset/table-bounds')&&r.url().includes('wind_interbank_daily'));
  await page.getByRole('button',{name:'全区间',exact:true}).click();
  // Switch to 每日估值 while the Wind bounds request is still held.
  await page.getByRole('tab',{name:'每日估值'}).click();
  await expect(page.locator('[data-raw-table="dm_valuations"] tbody tr').first()).toBeVisible();
  release();
  await oldBounds;
  await page.waitForTimeout(600);
  // The valuation sheet keeps its own applied window, not the Wind span.
  await expect(page.getByRole('tab',{name:'每日估值'})).toHaveAttribute('aria-selected','true');
  await expect(page.locator('[data-applied-range]')).toHaveText(before);
  await expect(page.locator('[data-applied-range]')).not.toContainText('2026-01-04');
  // And the visible rows still belong to the valuation table.
  await expect(page.locator('table[data-raw-table="dm_valuations"] tbody tr td:first-child').first()).toHaveText(/^2026-/);
});

test('public tables use their own real date bounds and curve registry is date-free',async({page})=>{
  await openDataset(page);
  await page.getByRole('button',{name:'公共参考表',exact:true}).click();
  // 交易日历: dates, so it has a real bounds note after 全区间.
  await expect(page.locator('table[data-raw-table="market_calendar"] tbody tr').first()).toBeVisible();
  await page.getByRole('tab',{name:'曲线登记',exact:true}).click();
  await expect(page.locator('table[data-raw-table="curve_registry"] tbody tr').first()).toBeVisible();
  // Static registry: no date controls at all.
  await expect(page.getByLabel('公共表开始日期')).toHaveCount(0);
  await expect(page.locator('[data-date-static]')).toBeVisible();
  // Calendar still owns its applied range when we come back.
  await page.getByRole('tab',{name:'交易日历',exact:true}).click();
  await expect(page.getByLabel('公共表开始日期')).toBeVisible();
  await expect(page.locator('[data-public-applied-range]')).not.toHaveText('— 至 —');
});
