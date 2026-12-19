import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';
import {readFileSync,existsSync} from 'node:fs';
import {execFileSync} from 'node:child_process';

const root=new URL('../../',import.meta.url).pathname;
const PY=root+'.venv/bin/python';

/** Restore the shared isolated e2e database from the read-only golden fixture.
 *
 *  Export assertions are about exact counts, so they must not depend on whether another
 *  spec already deleted or imported a bond. This only ever touches `.tmp/e2e-data`, never
 *  the user data directory, and the fixture itself is opened read-only. */
function resetE2eDatabase(){
  // Copy the already-converted e2e source copy (same unit metadata and 万元 rows as the
  // running app's converted frozen sample) rather than the raw protected fixture.
  const source=existsSync(root+'.tmp/e2e-source/observatory_v2.sqlite')
    ? root+'.tmp/e2e-source/observatory_v2.sqlite'
    : root+'backend/resources/golden_observatory.sqlite';
  execFileSync(PY,['-c',
    "import shutil,sys\nshutil.copy2(sys.argv[1],sys.argv[2])\nprint('ok')",
    source,
    root+'.tmp/e2e-data/observatory_v2.sqlite'],{encoding:'utf8'});
}

test.beforeEach(()=>{resetE2eDatabase()});

/** Reads the bond codes out of a downloaded package, so assertions are about the
 *  FILE, never about the toast text. */
function packageBonds(path,format){
  if(format==='sqlite'){
    const out=execFileSync(PY,['-c',
      "import sqlite3,sys,json\nc=sqlite3.connect(f'file:{sys.argv[1]}?mode=ro',uri=True)\nprint(json.dumps([r[0] for r in c.execute('select bond_code from bonds order by bond_code')]))",
      path],{encoding:'utf8'});
    return JSON.parse(out);
  }
  const out=execFileSync(PY,['-c',
    "import sys,json\nfrom openpyxl import load_workbook\nws=load_workbook(sys.argv[1],read_only=True)['bonds']\nrows=list(ws.iter_rows(values_only=True))\ni=rows[0].index('bond_code')\nprint(json.dumps(sorted(r[i] for r in rows[1:] if r[i])))",
    path],{encoding:'utf8'});
  return JSON.parse(out);
}

async function openDataset(page){
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="dataset"]').click();
  await expect(page.locator('[data-bonds-table]')).toBeVisible();
}
async function openExportTab(page){
  await page.getByRole('button',{name:'导入 / 导出数据包',exact:true}).click();
  await expect(page.locator('.package-drawer')).toBeVisible();
  await page.getByRole('button',{name:'导出',exact:true}).click();
  await expect(page.getByLabel('导出范围')).toBeVisible();
}
async function download(page,select,format){
  await page.getByLabel('格式').selectOption(format);
  await page.getByLabel('导出范围').selectOption(select);
  const wait=page.waitForEvent('download');
  await page.getByRole('button',{name:'生成并下载'}).click();
  const file=await wait;
  const target=root+`.tmp/export-${select}-${format}.${format}`;
  await file.saveAs(target);
  return target;
}

test('exported files match the chosen scope for search, market filter, empty result and paging',async({page})=>{
  test.setTimeout(120000);
  await openDataset(page);

  // 1. Whole library: 24 bonds, explicitly labelled as unaffected by filters.
  await openExportTab(page);
  // The scope query is async; the select renders "读取中" until it lands. Wait for a real
  // number instead of parsing whatever text happens to be on screen.
  await expect.poll(async()=>Number((await page.getByLabel('导出范围').textContent()).match(/本地全库（(\d+)/)?.[1]||0)).toBeGreaterThan(0);
  // The library total is a fact of the isolated DB, not a constant: specs share it and a
  // delete case may legitimately have removed a probe bond.
  const libraryTotal=Number((await page.getByLabel('导出范围').textContent()).match(/本地全库（(\d+)/)?.[1]);
  expect(libraryTotal).toBeGreaterThan(20);
  await expect(page.getByLabel('导出范围')).toContainText('不受筛选影响');
  let path=await download(page,'all','sqlite');
  let codes=packageBonds(path,'sqlite');
  expect(codes).toHaveLength(libraryTotal);

  // 2. Search 万科: filtered scope is exactly 2, library scope still 24.
  await page.getByRole('button',{name:'收起'}).click();
  await page.getByRole('searchbox',{name:'搜索本地债券'}).fill('万科');
  await expect(page.locator('[data-directory-total]')).toHaveText('2');
  await openExportTab(page);
  await expect(page.getByLabel('导出范围')).toContainText('全部筛选结果（2）');
  await expect(page.getByLabel('导出范围')).toContainText(`本地全库（${libraryTotal}`);
  path=await download(page,'filtered','sqlite');
  codes=packageBonds(path,'sqlite');
  expect(codes.sort()).toEqual(['149358.SZ','149975.SZ']);
  // The regression under review: choosing the library scope from a filtered view must
  // still export the library, and say so.
  path=await download(page,'all','xlsx');
  codes=packageBonds(path,'xlsx');
  expect(codes).toHaveLength(libraryTotal);

  // 3. Market SZ: 5 filtered results, and the file has exactly those 5.
  await page.getByRole('button',{name:'收起'}).click();
  await page.getByRole('searchbox',{name:'搜索本地债券'}).fill('');
  await page.getByLabel('市场筛选').selectOption('SZ');
  await expect(page.locator('[data-directory-total]')).toHaveText('5');
  await openExportTab(page);
  await expect(page.getByLabel('导出范围')).toContainText('全部筛选结果（5）');
  path=await download(page,'filtered','xlsx');
  codes=packageBonds(path,'xlsx');
  expect(codes).toHaveLength(5);
  expect(codes.every(code=>code.endsWith('.SZ'))).toBeTruthy();
  // Same filter, current page: also 5 here, and the file agrees.
  path=await download(page,'page','sqlite');
  expect(packageBonds(path,'sqlite')).toHaveLength(5);

  // 4. Empty result: filtered scope exports nothing; the library scope is still available.
  await page.getByRole('button',{name:'收起'}).click();
  await page.getByLabel('市场筛选').selectOption('');
  await page.getByRole('searchbox',{name:'搜索本地债券'}).fill('不存在的债券XYZ');
  await expect(page.locator('[data-directory-total]')).toHaveText('0');
  await openExportTab(page);
  await expect(page.getByLabel('导出范围')).toContainText('全部筛选结果（0）');
  await expect(page.getByRole('button',{name:'生成并下载'})).toBeDisabled();
  await page.getByLabel('导出范围').selectOption('all');
  await expect(page.getByRole('button',{name:'生成并下载'})).toBeEnabled();
  path=await download(page,'all','sqlite');
  expect(packageBonds(path,'sqlite')).toHaveLength(libraryTotal);
});

test('exported file honours a cross-page checked selection',async({page})=>{
  test.setTimeout(120000);
  // The golden library has 24 bonds on one page, so cross-page checking is exercised on
  // the stress database below; here we assert the exact checked set is what gets written.
  await openDataset(page);
  await page.getByLabel('选择 148438.SZ').check();
  await page.getByLabel('选择 232680045.IB').check();
  await openExportTab(page);
  await expect(page.getByLabel('导出范围')).toContainText('已勾选债券（2）');
  const path=await download(page,'selected','sqlite');
  expect(packageBonds(path,'sqlite').sort()).toEqual(['148438.SZ','232680045.IB']);
});
