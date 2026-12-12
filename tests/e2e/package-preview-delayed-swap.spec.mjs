import {test, expect} from '../../site/app/node_modules/@playwright/test/index.mjs';

const root = new URL('../../', import.meta.url).pathname;
async function openDataset(page) {
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="dataset"]').click();
  await expect(page.getByRole('button', {name: '232680045.IB', exact: true})).toBeVisible();
}

// Black-box delayed-preview race: intercept preview requests in arrival
// order. The first request (conflicts package) is held at the gate; only
// after it is confirmed in flight do we swap the file and preview the second
// package. Releasing the stale first response afterwards must not resurrect
// its 68-conflict block under the newly selected package.
test('delayed preview response does not overwrite newly selected package', async ({page}) => {
  test.setTimeout(90000);
  await openDataset(page);
  await page.getByRole('button', {name: '导入 / 导出数据包', exact: true}).click();
  await page.getByRole('button', {name: '导入预检', exact: true}).click();

  let releaseGate;
  const gate = new Promise((res) => { releaseGate = res; });
  let seen = 0;
  let firstInFlight;
  const firstSeen = new Promise((res) => { firstInFlight = res; });
  const responses = [];
  await page.route('**/api/packages/preview', async (route) => {
    seen += 1;
    const mine = seen;
    if (mine === 1) firstInFlight();
    responses.push(
      page.waitForResponse(
        (r) => r.url().includes('/api/packages/preview') && r.request().method() === 'POST',
        {timeout: 60000},
      ).catch(() => null),
    );
    if (mine === 1) await gate;
    await route.continue().catch(() => {});
  });

  try {
    await page.locator('input[type="file"]').setInputFiles(root + '.tmp/e2e-conflicts.sqlite');
    await page.getByRole('button', {name: '上传并校验'}).click();
    await firstSeen; // first request confirmed intercepted before swapping files
    await page.locator('input[type="file"]').setInputFiles(root + '.tmp/e2e-blocked.sqlite');
    const secondButton = page.getByRole('button', {name: '上传并校验'});
    await expect(secondButton).toBeEnabled({timeout: 15000});
    await secondButton.click();
    await expect(page.getByText('拦截 1 只。')).toBeVisible({timeout: 30000});
    releaseGate();
    // Wait for the stale first response to fully arrive (or be cancelled by
    // the app) instead of sleeping a fixed duration.
    await Promise.race([
      responses[0],
      page.waitForTimeout(15000),
    ]);
    const body = await page.locator('body').innerText();
    expect(body).not.toContain('共检测到 68 处同键冲突');
    await expect(page.getByText('拦截 1 只。')).toBeVisible();
  } finally {
    releaseGate();
    await page.unroute('**/api/packages/preview').catch(() => {});
  }
});
