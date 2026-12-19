import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';
import {readFileSync,writeFileSync} from 'node:fs';
import {execFileSync} from 'node:child_process';

// Only start_round9_backend.py supplies the external DM/Excel responses.
const codes=['246472.SH','246518.SH','246519.SH','2680027.IB','258055.IB'];
const button=(page,name)=>page.getByRole('button',{name,exact:true});
async function configure(page,inputs){
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="import"]').click();
  await button(page,'批量粘贴').click();
  await page.getByLabel('批量粘贴债券').fill(inputs.join('\n'));
  await button(page,'解析').click();
  if(inputs.length>1)await button(page,'排除').click();
  await button(page,'加入采集名单').click();
  await button(page,'下一步：设定周期').click();
  await page.getByLabel('导入开始日期').fill('2026-11-10');
  await page.getByLabel('导入结束日期').fill('2026-12-18');
}
async function execute(page){
  await button(page,'计算缺口并预估').click();
  await button(page,'确认执行').click();
  await button(page,'确认并开始').click();
  await expect(page.locator('[data-plan-summary]')).toContainText('本次写入 1 只');
}
async function findBond(page,code){
  await page.locator('[data-nav-item="dataset"]').click();
  await page.getByLabel('搜索本地债券').fill(code);
  await expect(page.locator('[data-directory-total]')).toHaveText('1');
  const row=page.locator('[data-bonds-table] tbody tr').filter({hasText:code});
  await row.getByRole('checkbox').check();
  await page.locator('[data-apply-selection]').click();
  await expect(page.getByLabel(`切换至 ${code}`)).toBeVisible();
}

test('five inputs through desktop API, one workbook, restart lookup and opposite fifth outcome',async({page})=>{
  const dir=process.env.BOND_OBS_ROUND9_DATA_DIR;
  await configure(page,codes);
  await page.getByRole('radio',{name:/完整模式/}).check();
  await page.getByLabel(/同时补齐/).check();
  await execute(page);
  await expect(page.locator('[data-plan-summary]')).toContainText('跳过 3 只');
  await expect(page.locator('[data-import-items] tbody tr').filter({hasText:'未上市'})).toHaveCount(3);
  const events=readFileSync(`${dir}/events.jsonl`,'utf8').trim().split('\n').map(line=>JSON.parse(line));
  const excel=events.filter(e=>e.kind!=='history');
  expect(excel.map(e=>e.kind)).toEqual(['open','control','batch','batch','close']);
  expect(new Set(excel.map(e=>e.tag)).size).toBe(1);
  expect(excel.filter(e=>e.kind==='batch').map(e=>e.formulas.split('\n').length)).toEqual([60,56]);
  expect([...new Set(events.filter(e=>e.kind==='history').map(e=>e.code))]).toEqual([codes[3]]);
  const rows=execFileSync('sqlite3',['-readonly',`${dir}/observatory_v2.sqlite`,
    `select count(*) from wind_interbank_daily w join historical_outstanding h using(bond_code,trade_date)
     where w.bond_code='2680027.IB' and w.face_volume_wan=cast(substr(w.trade_date,9,2) as integer)
     and w.amount_wan=w.face_volume_wan and h.outstanding_wan=50000 and h.is_approx=0`],{encoding:'utf8'});
  expect(Number(rows)).toBe(29);
  await findBond(page,codes[3]);
  await page.reload();
  await page.locator('[data-nav-item="import"]').click();
  await button(page,'查看最近一次采集结果').click();
  await page.locator('[data-input-outcomes] summary').click();
  await expect(page.locator('[data-input-outcomes] tbody tr td:first-child')).toHaveText(codes);
  await expect(page.locator('[data-input-outcomes] tbody tr').last()).toContainText('DM 未命中');
  writeFileSync(`${dir}/allow-fifth`,'fixture');
  await configure(page,[codes[4]]);
  await execute(page);
  await findBond(page,codes[4]);
});
