import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';
import {execFileSync} from 'node:child_process';

const root=new URL('../../',import.meta.url).pathname;

async function openDataset(page){
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="dataset"]').click();
  await expect(page.locator('[data-bonds-table]')).toBeVisible();
}
async function applyBond(page,code){
  await page.getByLabel(`选择 ${code}`).check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await expect(page.locator('[data-workbook-code]')).toHaveText(code);
  await expect(page.locator('[data-field-view]')).toBeVisible();
}
/** Detail = GET /api/dataset/bonds/<code>/<table> (the directory list is a different path). */
const isDetail=url=>{
  const parsed=new URL(url);
  return /^\/api\/dataset\/bonds\/[^/]+\/[^/]+$/.test(parsed.pathname)&&parsed.pathname.split('/').length===6;
};

test('selection changes and date drafts never issue a bond-detail request',async({page})=>{
  const details=[];
  page.on('request',request=>{if(isDetail(request.url()))details.push(request.url())});
  await openDataset(page);
  expect(details).toEqual([]);
  // Start from a known-empty draft regardless of any state a previous case left behind.
  await page.getByLabel('选择 232680045.IB').uncheck().catch(()=>{});
  await page.getByLabel('选择 102682614.IB').uncheck().catch(()=>{});
  await page.getByRole('searchbox',{name:'搜索本地债券'}).fill('');
  if(await page.getByRole('button',{name:/清空全部勾选/}).isEnabled())await page.getByRole('button',{name:/清空全部勾选/}).click();
  await expect(page.locator('[data-pending-count]')).toContainText('0');
  await page.getByLabel('选择 232680045.IB').check();
  await page.getByLabel('选择 102682614.IB').check();
  await page.getByRole('button',{name:'全选本页'}).click();
  await page.getByRole('button',{name:/清空全部勾选/}).click();
  await page.getByRole('searchbox',{name:'搜索本地债券'}).fill('华发');
  await page.waitForResponse(response=>response.url().includes('/api/dataset/bonds')&&response.url().includes('q=%E5%8D%8E%E5%8F%91'));
  await expect(page.locator('[data-directory-total]')).toHaveText('4');
  await page.getByRole('button',{name:'全选本页'}).click();
  // The filtered catalog has a single page, so 下一页 is disabled and must issue nothing.
  await expect(page.getByRole('navigation',{name:'债券目录分页'}).getByRole('button',{name:'下一页'})).toBeDisabled();
  expect(details).toEqual([]);

  // With a workbook open, editing the date draft and flipping checked rows must still be free.
  // Clear the filtered search first so the probe bond is visible on the directory page.
  await page.getByRole('searchbox',{name:'搜索本地债券'}).fill('');
  // The isolated library total can differ between specs; assert the search cleared instead.
  await expect(page.locator('[data-directory-total]')).not.toHaveText('4');
  // The earlier select-all left a draft; clear it so the probe bond is the only one.
  await page.getByRole('button',{name:/清空全部勾选/}).click();
  await expect(page.locator('[data-pending-count]')).toContainText('0');
  await applyBond(page,'232680045.IB');
  await page.getByRole('tab',{name:'每日估值'}).click();
  await expect(page.locator('table[data-raw-table="dm_valuations"] tbody tr').first()).toBeVisible();
  details.length=0;
  await page.getByLabel('明细开始日期').fill('2026-10-01');
  await page.getByLabel('明细结束日期').fill('2026-11-30');
  await page.getByLabel('选择 232680045.IB').uncheck();
  await page.getByLabel('选择 102682614.IB').check();
  await page.getByRole('button',{name:/清空全部勾选/}).click();
  expect(details).toEqual([]);
  // The workbook still shows the bond whose dates are being edited, not the draft target.
  await expect(page.locator('[data-workbook-code]')).toHaveText('232680045.IB');
});

test('applying two bonds loads only the first basic elements; switching keeps worksheet and dates',async({page})=>{
  const details=[];
  page.on('request',request=>{const url=new URL(request.url());if(isDetail(request.url()))details.push({path:url.pathname,query:url.search})});
  await openDataset(page);
  await page.getByLabel('选择 232680045.IB').check();
  await page.getByLabel('选择 102682614.IB').check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await expect(page.locator('[data-workbook-code]')).toHaveText('232680045.IB');
  await expect(page.locator('[data-field-view]')).toBeVisible();
  expect(details).toHaveLength(1);
  expect(details[0].path).toBe('/api/dataset/bonds/232680045.IB/bonds');

  await page.getByRole('tab',{name:'每日估值'}).click();
  await expect(page.locator('table[data-raw-table="dm_valuations"] tbody tr').first()).toBeVisible();
  await page.getByLabel('明细开始日期').fill('2026-10-21');
  await page.getByLabel('明细结束日期').fill('2026-11-26');
  await page.getByRole('button',{name:'应用日期',exact:true}).click();
  // Independent expectation: the applied range is exactly what was typed.
  await expect(page.locator('[data-applied-range]')).toHaveText('2026-10-21 至 2026-11-26');

  details.length=0;
  await page.getByRole('button',{name:'切换至 102682614.IB'}).click();
  await expect(page.locator('[data-workbook-code]')).toHaveText('102682614.IB');
  await expect(page.getByRole('tab',{name:'每日估值'})).toHaveAttribute('aria-selected','true');
  await expect(page.locator('[data-applied-range]')).toHaveText('2026-10-21 至 2026-11-26');
  await expect.poll(()=>details.length).toBeGreaterThan(0);
  expect(details.every(item=>item.path==='/api/dataset/bonds/102682614.IB/dm_valuations')).toBeTruthy();
  expect(details.every(item=>item.query.includes('start=2026-10-21')&&item.query.includes('end=2026-11-26'))).toBeTruthy();
  // Switching bond issues exactly one request: page 1 of the retained worksheet.
  expect(details).toHaveLength(1);
  expect(details[0].query).toContain('page=1');

  // An empty applied set closes the workbook and never falls back to the whole library.
  details.length=0;
  await page.getByRole('button',{name:/清空全部勾选/}).click();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await expect(page.locator('[data-workbook-empty]')).toBeVisible();
  expect(details).toEqual([]);
});

test('paging then switching bond or worksheet requests only the target page 1 once',async({page})=>{
  const details=[];
  page.on('request',request=>{const url=new URL(request.url());if(isDetail(request.url()))details.push({path:url.pathname,query:url.search})});
  await openDataset(page);
  await page.getByLabel('选择 232680045.IB').check();
  await page.getByLabel('选择 102682614.IB').check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await page.getByRole('tab',{name:'逐笔成交'}).click();
  // 232680045.IB has 1,549 trades => 16 pages of 100.
  await expect(page.locator('[data-workbook] [data-pager-page]')).toHaveText('1 / 16');

  // Go to page 3, then switch bond: only one request, for page 1 of the same sheet.
  await page.getByRole('navigation',{name:'逐笔成交分页'}).getByRole('button',{name:'下一页'}).click();
  await page.getByRole('navigation',{name:'逐笔成交分页'}).getByRole('button',{name:'下一页'}).click();
  await expect(page.locator('[data-workbook] [data-pager-page]')).toHaveText('3 / 16');
  details.length=0;
  await page.getByRole('button',{name:'切换至 102682614.IB'}).click();
  // 102682614.IB has only 3 trades, so the retained worksheet settles on 1 / 1.
  await expect(page.locator('[data-workbook] [data-pager-page]')).toHaveText('1 / 1');
  await expect.poll(()=>details.length).toBeGreaterThan(0);
  expect(details.every(item=>item.path==='/api/dataset/bonds/102682614.IB/dm_trades')).toBeTruthy();
  expect(details.every(item=>item.query.includes('page=1'))).toBeTruthy();
  expect(details).toHaveLength(1);

  // Switching worksheet also lands on page 1 with one request (91 valuations => 1 page).
  details.length=0;
  await page.getByRole('tab',{name:'每日估值'}).click();
  await expect(page.locator('[data-workbook] [data-pager-page]')).toHaveText('1 / 1');
  await expect.poll(()=>details.length).toBeGreaterThan(0);
  expect(details.every(item=>item.path==='/api/dataset/bonds/102682614.IB/dm_valuations')).toBeTruthy();
  expect(details.every(item=>item.query.includes('page=1'))).toBeTruthy();
  expect(details).toHaveLength(1);
});

test('a delayed response for the previous bond cannot overwrite the current one',async({page})=>{
  await openDataset(page);
  // Hold A's valuation response until after the user switched to B, then assert the BODY
  // still belongs to B (title-only checks would pass even if stale rows landed).
  let release;
  const held=new Promise(resolve=>{release=resolve});
  await page.route('**/api/dataset/bonds/232680045.IB/dm_valuations*',async route=>{
    await held;
    await route.continue();
  });
  const aResponse=page.waitForResponse(r=>r.url().includes('/api/dataset/bonds/232680045.IB/dm_valuations'));
  await page.getByLabel('选择 232680045.IB').check();
  await page.getByLabel('选择 102682614.IB').check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await page.getByRole('tab',{name:'每日估值'}).click();
  await page.getByRole('button',{name:'切换至 102682614.IB'}).click();
  await expect(page.locator('[data-workbook-code]')).toHaveText('102682614.IB');
  await expect(page.locator('table[data-raw-table="dm_valuations"] tbody tr').first()).toBeVisible();
  const bFirstDate=await page.locator('table[data-raw-table="dm_valuations"] tbody tr td:first-child').first().textContent();
  release();
  await aResponse;
  // Give React a beat to (incorrectly) apply the late A payload if it were going to.
  await page.waitForTimeout(400);
  await expect(page.locator('[data-workbook-code]')).toHaveText('102682614.IB');
  await expect(page.locator('[data-workbook] [data-pager-page]')).toHaveText('1 / 1');
  // The visible rows are still B's: its first valuation date is unchanged.
  await expect(page.locator('table[data-raw-table="dm_valuations"] tbody tr td:first-child').first()).toHaveText(bFirstDate);
});

test('fixed headers and frozen columns stay in their own scroll regions',async({page})=>{
  await page.setViewportSize({width:900,height:900});
  await openDataset(page);
  const directoryHeader=page.locator('[data-bonds-table] thead th').first();
  await expect(directoryHeader).toHaveCSS('position','sticky');
  await expect(page.locator('[data-bonds-table] td.freeze-field').first()).toHaveCSS('position','sticky');
  const headerBackground=await directoryHeader.evaluate(node=>getComputedStyle(node).backgroundColor);
  expect(headerBackground).not.toMatch(/rgba\(0, 0, 0, 0\)|transparent/);
  await expect(page.locator('[data-scroll-region="directory"] [data-pager]')).toHaveCount(0);

  await applyBond(page,'232680045.IB');
  await page.getByRole('tab',{name:'逐笔成交'}).click();
  await expect(page.locator('table[data-raw-table="dm_trades"] tbody tr').first()).toBeVisible();
  await expect(page.locator('[data-raw-table="dm_trades"] thead th').first()).toHaveCSS('position','sticky');
  // The frozen cell must be the DATE column, not whatever happens to be first.
  const frozenHeaders=await page.locator('[data-raw-table="dm_trades"] thead th.freeze-field').allTextContents();
  // 逐笔 keeps both the trade date and the time frozen (multi-column freeze).
  expect(frozenHeaders).toEqual(['成交日','成交时刻']);
  await expect(page.locator('[data-raw-table="dm_trades"] td.freeze-field').first()).toHaveCSS('position','sticky');

  const region=page.locator('[data-scroll-region="dm_trades"]');
  const before=await region.locator('thead th').first().boundingBox();
  await region.evaluate(node=>{node.scrollTop=260;node.scrollLeft=260});
  const after=await region.locator('thead th').first().boundingBox();
  expect(Math.abs(after.y-before.y)).toBeLessThan(2);
  expect(await region.evaluate(node=>node.scrollLeft)).toBeGreaterThan(60);
  const geometry=await region.evaluate(node=>{
    const box=node.getBoundingClientRect();
    const frozen=node.querySelector('tbody td.freeze-field').getBoundingClientRect();
    const other=node.querySelector('tbody tr td:nth-child(3)').getBoundingClientRect();
    const frozenStyle=getComputedStyle(node.querySelector('tbody td.freeze-field'));
    return {regionLeft:box.left,frozenLeft:frozen.left,otherLeft:other.left,frozenText:node.querySelector('tbody td.freeze-field').textContent,frozenBg:frozenStyle.backgroundColor};
  });
  expect(geometry.frozenText).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  expect(Math.abs(geometry.frozenLeft-geometry.regionLeft)).toBeLessThan(3);
  expect(geometry.otherLeft).toBeLessThan(geometry.frozenLeft+1);
  // Opaque background: the pill backgrounds are solid, never rgba with alpha < 1.
  expect(geometry.frozenBg).toMatch(/^rgb\(/);

  // A selected row keeps an opaque frozen cell so scrolled text cannot show through.
  const selectedFreeze=await region.evaluate(node=>{
    const row=node.querySelector('tbody tr');
    row?.classList.add('is-selected');
    const cell=node.querySelector('tbody tr td.freeze-field');
    return cell?getComputedStyle(cell).backgroundColor:null;
  });
  expect(selectedFreeze||'').toMatch(/^rgb\(/);

  await page.getByRole('button',{name:'公共参考表',exact:true}).click();
  await page.getByRole('tab',{name:'基准曲线',exact:true}).click();
  await expect(page.locator('[data-scroll-region="benchmark_curves"] thead th').first()).toHaveCSS('position','sticky');
  await expect(page.locator('[data-raw-table="benchmark_curves"] thead th.freeze-field')).toHaveCount(2);
  await expect(page.locator('[data-raw-table="benchmark_curves"] thead th.freeze-field').nth(0)).toHaveText('曲线编号');
});

test('public config keeps the two columns independent',async({page})=>{
  await page.goto('/index.local.html');
  await expect(page.locator('[data-member-id]')).toHaveCount(4);
  const left=page.locator('[data-picker-side="left"]');
  const right=page.locator('[data-picker-side="right"]');

  // The candidate page size is a backend contract, but the library total can differ between
  // specs sharing the isolated database; read it instead of hard-coding.
  // Read the machine-readable total and the rendered page length, not parsed label text.
  const leftHeading=page.locator('[data-picker-side="left"] h3').first();
  // The first frame renders before the basket query resolves; wait for a real total.
  await expect.poll(async()=>Number(await leftHeading.getAttribute('data-left-total')||0)).toBeGreaterThan(0);
  const totalBonds=Number(await leftHeading.getAttribute('data-left-total'));
  const pageTotal=Math.min(totalBonds, 50);
  expect(pageTotal, 'candidate page total').toBeGreaterThan(0);
  // Left select-all does not check the right column.
  await left.getByRole('button',{name:'全选本页'}).click();
  await expect(left.locator('[data-left-checked]')).toContainText(`本页已勾选 ${pageTotal}`);
  await expect(right.locator('[data-right-checked]')).toContainText('已勾选 0');

  // Right select-all does not check the left column.
  await right.getByRole('button',{name:'全选本栏'}).click();
  await expect(right.locator('[data-right-checked]')).toContainText('已勾选 4');
  await expect(left.locator('[data-left-checked]')).toContainText(`本页已勾选 ${pageTotal}`);
  await expect(page.locator('[data-member-id]')).toHaveCount(4);

  // Clearing the right column leaves the basket and the left checks untouched.
  await right.getByRole('button',{name:'清空勾选'}).click();
  await expect(right.locator('[data-right-checked]')).toContainText('已勾选 0');
  await expect(left.locator('[data-left-checked]')).toContainText(`本页已勾选 ${pageTotal}`);
  await expect(page.locator('[data-member-id]')).toHaveCount(4);

  // Clearing the left column leaves the right column untouched.
  await right.getByRole('button',{name:'全选本栏'}).click();
  await left.getByRole('button',{name:'清空勾选'}).click();
  await expect(left.locator('[data-left-checked]')).toContainText('本页已勾选 0');
  await expect(right.locator('[data-right-checked]')).toContainText('已勾选 4');

  // Only a confirmed move-out changes the basket.
  await page.getByRole('button',{name:'← 移出'}).click();
  await expect(page.locator('[data-member-id]')).toHaveCount(0);
});

test('control reference page renders both skins from the shared stylesheet',async({page})=>{
  await page.goto('/controls-reference.html');
  await expect(page.getByRole('heading',{name:'基础控件参照页'})).toBeVisible();
  await expect(page.locator('html')).toHaveAttribute('data-theme','claude-paper');
  const primary=page.getByRole('button',{name:'应用选择'}).first();
  const warm=await primary.evaluate(node=>getComputedStyle(node).backgroundColor);
  await page.getByRole('button',{name:'切换 Codex 亮白'}).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme','codex-crisp');
  const crisp=await primary.evaluate(node=>getComputedStyle(node).backgroundColor);
  expect(crisp).not.toEqual(warm);
  const header=page.locator('#tables thead th').first();
  await expect(header).toHaveCSS('position','sticky');
});

test('public tables keep their own filter and page across table switches',async({page})=>{
  await openDataset(page);
  await page.getByRole('button',{name:'公共参考表',exact:true}).click();
  await expect(page.locator('table[data-raw-table="market_calendar"] tbody tr').first()).toBeVisible();

  // Filter the calendar to IB, then switch tables: the curve request must not carry market=IB.
  await page.getByLabel('市场筛选').selectOption('IB');
  const marketUrls=[];
  page.on('request',request=>{if(request.url().includes('/api/dataset/public/'))marketUrls.push(request.url())});
  await page.getByRole('tab',{name:'基准曲线',exact:true}).click();
  await expect(page.locator('table[data-raw-table="benchmark_curves"] tbody tr').first()).toBeVisible();
  await expect(page.getByLabel('曲线编号筛选')).toHaveValue('');
  expect(marketUrls.every(url=>!url.includes('market=IB'))).toBeTruthy();
  await expect(page.locator('[data-raw-table="benchmark_curves"] tbody tr').first()).toBeVisible();

  // The curve filter must never be sent as a market to the calendar.
  await page.getByLabel('曲线编号筛选').fill('CN_GOV');
  marketUrls.length=0;
  await page.getByRole('tab',{name:'交易日历',exact:true}).click();
  await expect(page.locator('table[data-raw-table="market_calendar"] tbody tr').first()).toBeVisible();
  expect(marketUrls.every(url=>!url.includes('curve_id='))).toBeTruthy();
  // The calendar remembers its own IB filter.
  await expect(page.getByLabel('市场筛选')).toHaveValue('IB');
});

test('the applied workbook refreshes in place after a range delete',async({page})=>{
  test.setTimeout(120000);
  await openDataset(page);
  await applyBond(page,'148438.SZ');
  await page.getByRole('tab',{name:'每日估值'}).click();
  await expect.poll(async()=>Number((await page.locator('[data-workbook] [data-pager-total]').textContent()).replace(/,/g,''))).toBeGreaterThan(0);
  const firstDate=await page.locator('table[data-raw-table="dm_valuations"] tbody tr td:first-child').first().textContent();
  const original=JSON.parse(execFileSync(root+'.venv/bin/python',['-c',
    "import sqlite3,json,sys\nc=sqlite3.connect(sys.argv[1])\nr=c.execute('select * from dm_valuations where bond_code=? and trade_date=?',(sys.argv[2],sys.argv[3])).fetchone()\nprint(json.dumps(list(r)))",
    root+'.tmp/e2e-data/observatory_v2.sqlite','148438.SZ',firstDate],{encoding:'utf8'}));
  expect(original?.length).toBeGreaterThan(0);
  try{
    await page.getByLabel('明细开始日期').fill(firstDate);
    await page.getByLabel('明细结束日期').fill(firstDate);
    await page.getByRole('button',{name:'应用日期',exact:true}).click();
    await expect(page.locator('[data-workbook] [data-pager-total]')).toHaveText('1');
    await page.getByLabel('删除模式').selectOption('date_range');
    await page.getByRole('button',{name:/删除所勾选的 1 只/}).click();
    await Promise.all([page.waitForResponse(r=>r.url().endsWith('/api/dataset/delete')),page.getByRole('button',{name:'确认删除'}).click()]);
    await expect(page.locator('[data-nav-item="dataset"]')).toHaveAttribute('aria-current','page');
    await expect(page.locator('[data-workbook-code]')).toHaveText('148438.SZ');
    await expect(page.locator('[data-workbook] [data-pager-total]')).toHaveText('0');
    await expect(page.locator('[data-empty-table="dm_valuations"]')).toContainText('当前筛选无记录');
  } finally {
    // Restore the EXACT original row (not a synthesized one) so the shared isolated DB is
    // byte-identical for the specs that follow, even when an assertion above failed.
    execFileSync(root+'.venv/bin/python',['-c',
      "import sqlite3,json,sys\nc=sqlite3.connect(sys.argv[1])\nrow=json.loads(sys.argv[4])\nc.execute('insert into dm_valuations values('+','.join('?'*len(row))+')',row)\nc.commit()",
      root+'.tmp/e2e-data/observatory_v2.sqlite','148438.SZ',firstDate,JSON.stringify(original)],{encoding:'utf8'});
  }
});
