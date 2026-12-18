import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';
import {mkdirSync} from 'node:fs';
import {execFileSync} from 'node:child_process';

const root=new URL('../../',import.meta.url).pathname;
const shots=root+'docs/superpowers/acceptance-screenshots';mkdirSync(shots,{recursive:true});
async function shot(page,name){const path=`${shots}/${name}`;await page.screenshot({path,animations:'disabled'});console.log('SCREENSHOT='+name)}

async function openDataset(page){await page.goto('/index.local.html');await page.locator('[data-nav-item="dataset"]').click();await expect(page.locator('[data-bonds-table]')).toBeVisible()}
async function applyBonds(page,codes){
  for(const code of codes)await page.getByLabel(`选择 ${code}`).check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await expect(page.locator('[data-workbook-code]')).toHaveText(codes[0]);
  await expect(page.locator('table[data-raw-table="bonds"] tbody tr').first()).toBeVisible();
}

test('phase-one UI evidence: workbook, frozen headers, select-all and control reference',async({page})=>{
  test.setTimeout(150000);
  // 6b. Coverage now shows two independent dimensions (on a pristine golden copy).
  execFileSync(root+'.venv/bin/python',['-c',
    "import shutil,sys\nshutil.copy2(sys.argv[1],sys.argv[2])",
    root+'backend/resources/golden_observatory.sqlite',root+'.tmp/e2e-data/observatory_v2.sqlite']);
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="dataset"]').click();
  await expect(page.locator('[data-bonds-table]')).toBeVisible();
  // The fixture copy must actually be visible to the running backend before we photograph it.
  await expect(page.locator('[data-bonds-table] tbody tr').first()).toBeVisible();
  await expect(page.locator('tr[data-row-id="232680045.IB"] [data-wind-coverage]')).toContainText('缺银行间量价 27 日');
  await expect(page.locator('tr[data-row-id="232680045.IB"] [data-balance-precision]')).toHaveText('暂无存量记录');
  await shot(page,'23-coverage-two-dimensions.png');
  // 6c. Bond basics vertical field view.
  await page.getByLabel('选择 232680045.IB').check();
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await expect(page.locator('[data-field-view]')).toBeVisible();
  await shot(page,'24-workbook-basics-field-view.png');



  // 1. Dataset directory with a multi-bond pending list, warm skin.
  await openDataset(page);
  await page.getByLabel('选择 232680045.IB').check();
  await page.getByLabel('选择 102682614.IB').check();
  await shot(page,'10-directory-pending-claude-paper.png');

  // 2. Applied workbook, first bond, six worksheets visible.
  await page.getByRole('button',{name:'应用选择',exact:true}).click();
  await expect(page.locator('[data-workbook-code]')).toHaveText('232680045.IB');
  await shot(page,'11-workbook-basic-claude-paper.png');

  // 3. Different worksheet with dates applied, then the same in the crisp skin.
  await page.getByRole('tab',{name:'每日估值'}).click();
  await expect(page.locator('table[data-raw-table="dm_valuations"] tbody tr').first()).toBeVisible();
  await shot(page,'12-workbook-valuation-claude-paper.png');
  await page.getByRole('button',{name:'Codex 亮白'}).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme','codex-crisp');
  await shot(page,'13-workbook-valuation-codex-crisp.png');

  // 4. Frozen header after scrolling a long table (both axes).
  await page.getByRole('tab',{name:'逐笔成交'}).click();
  await expect(page.locator('table[data-raw-table="dm_trades"] tbody tr').first()).toBeVisible();
  const region=page.locator('[data-scroll-region="dm_trades"]');
  await region.evaluate(node=>{node.scrollTop=520;node.scrollLeft=300});
  await shot(page,'14-workbook-trades-scrolled-codex-crisp.png');

  // 5. Right column select-all in the public configuration.
  await page.locator('[data-nav-item="dashboard"]').click();
  await page.locator('a[data-route="config"]').click();
  const right=page.locator('[data-picker-side="right"]');
  await expect(right).toBeVisible();
  await right.getByRole('button',{name:'全选本栏'}).click();
  await expect(right.locator('[data-right-checked]')).toContainText('已勾选 4');
  await right.scrollIntoViewIfNeeded();
  await shot(page,'15-public-config-select-all-codex-crisp.png');
  await page.getByRole('button',{name:'暖陶纸质'}).click();
  await shot(page,'16-public-config-select-all-claude-paper.png');

  // 6. Control reference page in both skins.
  await page.goto('/controls-reference.html');
  await expect(page.getByRole('heading',{name:'基础控件参照页'})).toBeVisible();
  await shot(page,'17-controls-claude-paper.png');
  await page.getByRole('button',{name:'切换 Codex 亮白'}).click();
  await expect(page.locator('html')).toHaveAttribute('data-theme','codex-crisp');
  await shot(page,'18-controls-codex-crisp.png');

  // 7. Public reference tables and the conflict list keep their own headers.
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="dataset"]').click();
  await page.getByRole('button',{name:'公共参考表',exact:true}).click();
  await page.getByRole('tab',{name:'基准曲线',exact:true}).click();
  await expect(page.locator('[data-raw-table="benchmark_curves"] tbody tr').first()).toBeVisible();
  await shot(page,'19-public-benchmark-curves.png');
  // 8. Export drawer with four explicitly scoped choices.
  await page.getByRole('button',{name:'导入 / 导出数据包',exact:true}).click();
  await page.getByRole('button',{name:'导出',exact:true}).click();
  await expect(page.getByLabel('导出范围')).toBeVisible();
  await shot(page,'25-export-four-scopes.png');
  await page.getByRole('button',{name:'导入预检',exact:true}).click();
  await page.locator('input[type="file"]').setInputFiles(root+'.tmp/e2e-conflicts.sqlite');
  await page.getByRole('button',{name:'上传并校验'}).click();
  await expect(page.locator('[data-conflict-table] tbody tr')).toHaveCount(50);
  await page.locator('[data-conflict-table]').scrollIntoViewIfNeeded();
  await shot(page,'20-package-conflicts-frozen.png');

  // Existing golden-browser chain stays intact (screens 01-08).
  await page.goto('/index.local.html');
  await expect(page.locator('[data-member-id]')).toHaveCount(4);
  await page.locator('a[data-route="market"]').click();
  await expect(page.locator('[data-observatory-plot="market"]')).toBeVisible();
  await shot(page,'01-dashboard-claude-paper.png');
  await page.getByRole('button',{name:'Codex 亮白'}).click();
  await shot(page,'02-dashboard-codex-crisp.png');
  await page.getByRole('button',{name:'暖陶纸质'}).click();
  console.log('UI_EVIDENCE='+JSON.stringify({screens:['10-directory-pending','11-workbook-basic','12-workbook-valuation','13-workbook-valuation-crisp','14-trades-scrolled','15-config-select-all-crisp','16-config-select-all-paper','17-controls-paper','18-controls-crisp','19-public-curves','20-conflicts-frozen']}));
});
