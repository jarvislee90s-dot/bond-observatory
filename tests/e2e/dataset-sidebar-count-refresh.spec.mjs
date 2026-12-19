import {test, expect} from '../../site/app/node_modules/@playwright/test/index.mjs';
import {execFileSync} from 'node:child_process';
import {existsSync, statSync, unlinkSync} from 'node:fs';

// Regression: after a successful whole-bond deletion in the dataset browser
// (and after re-importing that same valid bond), the sidebar "本地库 N 券"
// count must refresh immediately on the same page, without switching pages.
//
// Isolation: this spec only ever runs against the e2e copy of the golden
// sample (.tmp/e2e-data, recreated by start_backend.py from the read-only
// golden fixture) on independently chosen ports:
//   BOND_OBS_E2E_PORT=18999 BOND_OBS_E2E_WEB_PORT=5199 npx playwright test \
//     --config=playwright.config.mjs dataset-sidebar-count-refresh
// The probe bond 148438.SZ is deliberately not touched by any other spec
// (phase1-dataset-packages deletes 148610.SZ), and the spec restores the bond
// via a generated throwaway package even when an assertion fails, so the
// shared e2e database returns to 24 bonds and other cases are unaffected.
// The real user data directory and .tmp/import-check are never touched.
const root = new URL('../../', import.meta.url).pathname;
const BOND = '148438.SZ';
const GOLDEN = existsSync(root + '.tmp/e2e-source/observatory_v2.sqlite')
  ? root + '.tmp/e2e-source/observatory_v2.sqlite'
  : root + 'backend/resources/golden_observatory.sqlite';
const FIXTURE = root + '.tmp/e2e-sidebar-148438.sqlite';
const sidebarCount = (page) => page.locator('.local-status .num');

test.beforeAll(() => {
  // Independent throwaway fixture: a valid selection package for the probe
  // bond exported read-only from the bundled golden sample (same mechanism
  // start_backend.py uses for e2e-blocked/e2e-conflicts). Regenerated fresh
  // on every run and removed in afterAll.
  const code = "import sys; sys.path.insert(0, sys.argv[3]); "
    + "from pathlib import Path; "
    + "from backend.app.services.package_io import export_package; "
    + "export_package(Path(sys.argv[1]), 'sqlite', [sys.argv[4]], False, Path(sys.argv[2]))";
  execFileSync(root + '.venv/bin/python', ['-c', code, GOLDEN, FIXTURE, root, BOND], {cwd: root, stdio: 'pipe'});
  if (!existsSync(FIXTURE) || statSync(FIXTURE).size === 0) {
    throw new Error(`re-import fixture was not created: ${FIXTURE}`);
  }
});

test.afterAll(() => {
  try { unlinkSync(FIXTURE); } catch { /* already gone */ }
});

async function openDataset(page) {
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="dataset"]').click();
  await expect(page.getByRole('button', {name: BOND, exact: true})).toBeVisible();
}

async function importFixture(page) {
  // Open the package drawer on the import tab (assumes it starts closed).
  await page.getByRole('button', {name: '导入 / 导出数据包', exact: true}).click();
  await expect(page.locator('.package-drawer')).toBeVisible();
  await page.getByRole('button', {name: '导入预检', exact: true}).click();
  await page.locator('.package-drawer input[type="file"]').setInputFiles(FIXTURE);
  await page.getByRole('button', {name: '上传并校验'}).click();
  // The deleted bond must preview as exactly one valid new bond.
  await expect(page.getByText('通过 1 只；拦截 0 只。')).toBeVisible();
  const commit = page.getByRole('button', {name: '确认写入有效数据'});
  await expect(commit).toBeEnabled();
  await Promise.all([
    page.waitForResponse((r) => r.url().includes('/api/packages/commit') && r.request().method() === 'POST'),
    commit.click(),
  ]);
  await expect(page.getByText(/已写入 \d+ 行/)).toBeVisible();
}

async function ensureRestored(page) {
  // Best-effort backend restore used only on the failure path; errors here
  // are swallowed so the original assertion failure is what gets reported.
  if (await page.getByRole('button', {name: BOND, exact: true}).count() > 0) return;
  if (await page.locator('.package-drawer').count() === 0) {
    await page.getByRole('button', {name: '导入 / 导出数据包', exact: true}).click();
    await expect(page.locator('.package-drawer')).toBeVisible({timeout: 5000});
  }
  await page.getByRole('button', {name: '导入预检', exact: true}).click();
  await page.locator('.package-drawer input[type="file"]').setInputFiles(FIXTURE);
  await page.getByRole('button', {name: '上传并校验'}).click();
  const commit = page.getByRole('button', {name: '确认写入有效数据'});
  await expect(commit).toBeEnabled({timeout: 15000});
  await commit.click();
  await expect(page.getByText(/已写入 \d+ 行/)).toBeVisible({timeout: 15000});
}

test('sidebar local bond count refreshes without navigation after dataset delete and reimport', async ({page}) => {
  test.setTimeout(120000);
  let deleted = false;
  let restored = false;
  try {
    await openDataset(page);
    await expect(sidebarCount(page)).toHaveText('24 券');

    // Delete the whole probe bond through the dataset browser UI.
    await page.getByLabel(`选择 ${BOND}`).check();
    await page.getByLabel('删除模式').selectOption('bond');
    await page.getByRole('button', {name: /删除所勾选的 1 只/}).click();
    const [deleteResponse] = await Promise.all([
      page.waitForResponse((r) => r.url().endsWith('/api/dataset/delete') && r.request().method() === 'POST'),
      page.getByRole('button', {name: '确认删除'}).click(),
    ]);
    expect(deleteResponse.ok(), `delete failed: HTTP ${deleteResponse.status()}`).toBeTruthy();
    deleted = true;
    // Directory itself refreshes locally; the bond is gone from the list.
    await expect(page.getByRole('button', {name: BOND, exact: true})).toHaveCount(0);

    // Regression assertion: still on the dataset page (no navigation), the
    // sidebar count must already show 23. Intentionally no [data-nav-item]
    // click between the deletion and this assertion.
    await expect(page.locator('[data-nav-item="dataset"]')).toHaveAttribute('aria-current', 'page');
    await expect(sidebarCount(page)).toHaveText('23 券');

    // Re-import the same valid bond from the throwaway package.
    await importFixture(page);
    restored = true;
    await expect(page.getByRole('button', {name: BOND, exact: true})).toBeVisible();
    await expect(sidebarCount(page)).toHaveText('24 券');
  } catch (error) {
    // Restore the isolated e2e database to 24 bonds even on failure so a
    // red run does not leak state into other cases sharing this server.
    if (deleted && !restored) {
      await ensureRestored(page).catch(() => {});
    }
    throw error;
  }
});
