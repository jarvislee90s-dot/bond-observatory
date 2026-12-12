import {test, expect} from '../../site/app/node_modules/@playwright/test/index.mjs';

const root = new URL('../../', import.meta.url).pathname;
async function openDataset(page) {
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="dataset"]').click();
  await expect(page.getByRole('button', {name: '232680045.IB', exact: true})).toBeVisible();
}

// Black-box delayed-preview race: hold the conflicts.sqlite preview response,
// swap to e2e-blocked.sqlite, release the stale response. Observable outcome
// only: the drawer must never show the stale 68-conflict block as if it
// belonged to the newly selected package.
test('delayed preview response does not overwrite newly selected package', async ({page}) => {
  test.setTimeout(90000);
  await openDataset(page);
  await page.getByRole('button', {name: '导入 / 导出数据包', exact: true}).click();
  await page.getByRole('button', {name: '导入预检', exact: true}).click();

  let release;
  const gate = new Promise((res) => { release = res; });
  await page.route('**/api/packages/preview', async (route) => {
    const isConflicts = (route.request().postData() || '').includes('conflicts');
    if (isConflicts) await gate;
    await route.continue();
  });

  await page.locator('input[type="file"]').setInputFiles(root + '.tmp/e2e-conflicts.sqlite');
  await page.getByRole('button', {name: '上传并校验'}).click();
  await page.locator('input[type="file"]').setInputFiles(root + '.tmp/e2e-blocked.sqlite');
  await page.getByRole('button', {name: '上传并校验'}).click();
  await expect(page.getByText('拦截 1 只。')).toBeVisible({timeout: 30000});
  release();
  await page.waitForTimeout(5500);
  const body = await page.locator('body').innerText();
  expect(body).not.toContain('共检测到 68 处同键冲突');
  await expect(page.getByText('拦截 1 只。')).toBeVisible();
  await page.unroute('**/api/packages/preview');
});
