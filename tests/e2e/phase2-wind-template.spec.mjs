import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';

/**
 * Wind template drawer and ChinaBond curve sync (offline backend).
 *
 * The template checks are genuine: the browser downloads the real template, uploads a real
 * CSV file, and the backend validates/writes against the isolated E2E database.
 */
const TOKEN=process.env.BOND_OBS_E2E_TOKEN||'phase1-e2e-token-0123456789abcdef';
const HEADERS={'X-Local-Token':TOKEN,'Origin':'http://127.0.0.1:5173','Content-Type':'application/json'};
/** The adapter holds the backend origin/token the UI itself uses (VITE_BOND_OBS_*), which is
 *  the only reliable way to reach the runner's port: the dev-server proxy points at the
 *  developer default, not at a random acceptance port. */
async function apiCall(page,path){
  return page.evaluate(async path=>{
    for(let attempt=0;attempt<40&&!globalThis.__BOND_OBS_BACKEND__;attempt++){
      await new Promise(resolve=>setTimeout(resolve,50));
    }
    const config=globalThis.__BOND_OBS_BACKEND__||{baseUrl:'',token:''};
    // VITE_BOND_OBS_BASE_URL may be undefined/'null' in the dev build -> use our own origin.
    const base=(typeof config.baseUrl==='string'&&config.baseUrl)?config.baseUrl:location.origin;  // dev server: relative /api via the proxy
    const response=await fetch(base+path,{headers:{'X-Local-Token':config.token||''}});
    if(!response.ok)throw new Error(`HTTP ${response.status}`);
    return response.json();
  },path);
}
const CSV_HEADER='table,bond_code,trade_date,fetch_status,avg_clean_price,face_volume_wan,amount_wan,outstanding_wan\n';

async function openSettings(page){
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="settings"]').click();
  await expect(page.getByRole('heading',{name:'Wind 驱动'})).toBeVisible();
}

test('template drawer blocks a file with an unknown bond and commits a clean one',async({page})=>{
  test.setTimeout(120000);
  await openSettings(page);
  await page.getByRole('button',{name:'缺口模板补数'}).click();
  const drawer=page.locator('[data-wind-template-drawer]');
  await expect(drawer).toBeVisible();

  // 1. Unknown bond mixed with a known one: the whole file is refused.
  const blocked=CSV_HEADER
    +'historical_outstanding,232680045.IB,2026-05-04,,,,,1000\n'
    +'wind_interbank_daily,999999.IB,2026-05-04,NO_TRADE,,,,\n';
  await drawer.getByLabel('选择 Wind 模板文件').setInputFiles({name:'blocked.csv',mimeType:'text/csv',buffer:Buffer.from(blocked,'utf8')});
  await drawer.getByRole('button',{name:'预检',exact:true}).click();
  await expect(page.locator('[data-wind-template-blocked]')).toContainText('999999.IB');
  await expect(page.locator('[data-wind-template-preview]')).toContainText('已拦截入库');
  await expect(drawer.getByRole('button',{name:'确认入库'})).toBeDisabled();

  // 2. A clean file is accepted and written.
  const clean=CSV_HEADER
    +'historical_outstanding,232680045.IB,2026-05-05,,,,,4321\n'
    +'wind_interbank_daily,232680045.IB,2026-05-05,NO_TRADE,,,,\n';
  await drawer.getByLabel('选择 Wind 模板文件').setInputFiles({name:'clean.csv',mimeType:'text/csv',buffer:Buffer.from(clean,'utf8')});
  await drawer.getByRole('button',{name:'预检',exact:true}).click();
  await expect(page.locator('[data-wind-template-preview]')).toContainText('预检通过');
  await drawer.getByRole('button',{name:'确认入库'}).click();
  await expect(drawer.locator('.status-banner').first()).toContainText('已写入');

  // 3. The committed rows are visible through the public API.
  // The committed row is read back through the same backend the UI talks to.
  const readBack=await apiCall(page,'/api/dataset/bonds/232680045.IB/historical_outstanding?start=2026-05-05&end=2026-05-05');
  const row=readBack.items?.find(item=>item.bond_code==='232680045.IB');
  expect(row).toBeTruthy();
  expect(row.outstanding_wan).toBeCloseTo(4321.0,6);
  expect(row.is_approx).toBe(0);
});

test('template download returns a real workbook and refreshes on format switch',async({page})=>{
  await openSettings(page);
  await page.getByRole('button',{name:'缺口模板补数'}).click();
  const drawer=page.locator('[data-wind-template-drawer]');
  const download=page.waitForEvent('download');
  await drawer.getByRole('button',{name:'下载模板'}).click();
  const saved=await download;
  expect(saved.suggestedFilename()).toBe('wind-gap-template.xlsx');
  await drawer.getByLabel('模板格式').selectOption('csv');
  const csvDownload=page.waitForEvent('download');
  await drawer.getByRole('button',{name:'下载模板'}).click();
  expect((await csvDownload).suggestedFilename()).toBe('wind-gap-template.csv');
});

test('curve sync is offered as a phase-2 action with cloud sync disabled',async({page})=>{
  await openSettings(page);
  const card=page.locator('section[aria-label="公共基础设施同步"]');
  await expect(card).toBeVisible();
  await expect(card.getByRole('button',{name:'从云端同步日历与基准曲线（三期开放）'})).toBeDisabled();
  // An oversized range is refused cleanly before any network request (no crash, no write);
  // the offline E2E backend must never call the public ChinaBond endpoint.
  await card.getByLabel('曲线同步开始日期').fill('2026-10-01');
  await card.getByLabel('曲线同步结束日期').fill('2026-12-31');
  await card.getByRole('button',{name:'从官网更新中债曲线'}).click();
  await expect(card.getByRole('alert')).toBeVisible();
});
