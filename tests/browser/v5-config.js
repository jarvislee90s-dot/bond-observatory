// Task 2 browser acceptance: 专题导航与公共配置 (topic navigation + public configuration).
// Run against the built candidate served at http://127.0.0.1:8788/ :
//   playwright-cli -s=bond-v5-review run-code --filename tests/browser/v5-config.js
// The file must evaluate to a single async page => { ... } expression.
async page => {
  const BASE = 'http://127.0.0.1:8788/';
  const QUERY = '?view=1&tab=dashboard&x=2';
  const errors = [];
  page.on('console', message => {
    if (message.type() === 'error' && !message.text().includes('Failed to load resource')) errors.push('console.error: ' + message.text());
  });
  page.on('pageerror', err => errors.push('pageerror: ' + err.message));

  const fail = message => { throw new Error('v5-config: ' + message); };
  const one = async selector => {
    const count = await page.locator(selector).count();
    if (count !== 1) fail(`expected exactly 1 element for ${selector}, found ${count}`);
    return page.locator(selector);
  };
  const waitFor = (fn, arg, step) => page.waitForFunction(fn, arg, {timeout: 8000})
    .catch(() => fail(step));
  const go = route => page.click(`[data-nav="topics"] a[data-route="${route}"]`);
  const routeOf = async () => await page.locator('[data-nav="topics"] a[aria-current="page"]').getAttribute('data-route');
  const expectRoute = async expected => {
    await waitFor(([name]) => {
      const active = document.querySelector('[data-nav="topics"] a[aria-current="page"]');
      const target = document.querySelector(`[data-page="${name}"]`);
      if (!active || active.getAttribute('data-route') !== name) return false;
      if (!target || target.hidden) return false;
      return ['config', 'market', 'chips'].filter(r => r !== name).every(r => {
        const other = document.querySelector(`[data-page="${r}"]`);
        return !!other && other.hidden;
      });
    }, [expected], `active tab should be ${expected} (nav aria-current and section visibility did not settle)`);
  };
  const expectParams = async step => {
    const url = await page.url();
    const query = url.split('?')[1] ? url.split('?')[1].split('#')[0] : '';
    const params = {};
    for (const pair of query.split('&').filter(Boolean)) {
      const [key, value = ''] = pair.split('=');
      params[decodeURIComponent(key)] = decodeURIComponent(value);
    }
    for (const [key, value] of Object.entries({view: '1', tab: 'dashboard', x: '2'})) {
      if (params[key] !== value) fail(`${step}: query param ${key} should keep exact value ${value} but is ${params[key]} (url: ${url})`);
    }
  };
  const waitRange = async (names, expected, step) => {
    await waitFor(([names, expected]) => names.every(name => {
      const el = document.querySelector(`[data-page="${name}"]`);
      return !!el && el.getAttribute('data-range-start') === expected[0] && el.getAttribute('data-range-end') === expected[1];
    }), [names, expected], `${step}: applied range did not become ${expected[0]}..${expected[1]} on ${names.join(',')}`);
  };
  const waitCount = async (selector, expected, step) => {
    await waitFor(([selector, expected]) => document.querySelectorAll(selector).length === expected,
      [selector, expected], `${step}: expected ${expected} of ${selector}`);
  };
  const rangeOf = async pageName => [
    await page.locator(`[data-page="${pageName}"]`).getAttribute('data-range-start'),
    await page.locator(`[data-page="${pageName}"]`).getAttribute('data-range-end'),
  ];

  await page.goto(BASE);
  // Readiness gate: the split snapshot + React mount need a beat; poll before any instant count read.
  await waitFor(() => {
    const nav = document.querySelector('[data-nav="topics"]');
    return !!nav && nav.querySelectorAll('a[data-route]').length === 3;
  }, undefined, 'topic nav with three tabs did not render after load');
  await expectRoute('config');

  // -- Scenario 1: three tabs, default landing, unknown hash fallback, direct topic URLs carrying
  //    explicit query parameters that must survive tab switches and back/forward.
  for (const route of ['config', 'market', 'chips']) {
    await one(`[data-nav="topics"] a[data-route="${route}"]`);
  }
  await one('[data-page="config"] [data-picker-embedded]');
  await page.goto(BASE + QUERY + '#/unknown');
  await expectRoute('config');
  await expectParams('unknown-hash entry');
  await page.goto(BASE + QUERY + '#/market');
  await expectRoute('market');
  await expectParams('direct market entry');
  await page.goto(BASE + QUERY + '#/chips');
  await expectRoute('chips');
  await page.reload();
  await expectRoute('chips');
  await expectParams('after reload on #/chips');
  await go('config');
  await expectRoute('config');
  await expectParams('after nav click to config');
  await go('chips');
  await expectRoute('chips');
  await expectParams('after nav click to chips');
  await page.goBack();
  await expectRoute('config');
  await expectParams('after back');
  await page.goForward();
  await expectRoute('chips');
  await expectParams('after forward');
  await go('config');

  // -- Scenario 2: move 148438.SZ out of the basket pane and re-add it from the candidates.
  const legendRows = '[data-page="market"] [data-legend-id]';
  const chipRows = '[data-page="chips"] [data-chip-id]';
  await waitCount(legendRows, 6, 'initial legend');
  await waitCount(chipRows, 6, 'initial chip list');
  await page.locator('[data-page="config"] [data-picker-id="148438.SZ"] input[type="checkbox"]').check();
  await page.locator('[data-page="config"] [data-picker-embedded] button', { hasText: '移出' }).click();
  await waitCount(legendRows, 5, 'legend after removing 148438.SZ');
  await waitCount(chipRows, 5, 'chip list after removing 148438.SZ');
  await waitCount('[data-page="market"] [data-legend-id="148438.SZ"]', 0, 'removed bond legend row');
  await page.locator('[data-page="config"] [data-picker-id="148438.SZ"] input[type="checkbox"]').check();
  await page.locator('[data-page="config"] [data-picker-embedded] button', { hasText: '移入' }).click();
  await waitCount(legendRows, 6, 'legend after re-adding 148438.SZ');
  await waitCount(chipRows, 6, 'chip list after re-adding 148438.SZ');
  await one('[data-page="market"] [data-legend-id="148438.SZ"]');
  await one('[data-page="chips"] [data-chip-id="148438.SZ"]');

  // -- Scenario 3: 行情显隐 hides a bond on the market page only; chips stay selectable.
  const memberRow = await one('[data-page="config"] [data-member-id="148438.SZ"]');
  await memberRow.locator('input[type="checkbox"]').uncheck();
  await waitCount(legendRows, 5, 'legend after hiding 148438.SZ');
  await waitCount('[data-page="market"] [data-legend-id="148438.SZ"]', 0, 'hidden bond legend row');
  await waitCount(chipRows, 6, 'hidden bond must stay selectable on the chips page');

  // -- Scenario 4: empty basket -> each page shows its own empty hint.
  const joinedPane = await one('[data-page="config"] [data-picker-side="right"]');
  await joinedPane.getByRole('button', { name: '全选本栏' }).click();
  await page.locator('[data-page="config"] [data-picker-embedded] button', { hasText: '移出' }).click();
  await waitCount(legendRows, 0, 'basket emptied');
  await waitCount(chipRows, 0, 'chip list emptied');
  await go('market');
  await one('[data-page="market"] [data-empty="market"]');
  await go('chips');
  await one('[data-page="chips"] [data-empty="chips"]');

  // -- Scenario 5: global range semantics; market page has no date box or picker; invalid input never overwrites.
  await go('config');
  // 5a: a stale invalid/empty draft must be cleared by 恢复初始对照 even when the applied
  //     range already equals the default window (parent state does not change).
  await page.fill('[data-page="config"] [data-config-start]', '');
  const reset = page.locator('[data-page="config"] button', { hasText: '恢复初始对照' });
  if (await reset.count() !== 1) fail('expected exactly one 恢复初始对照 button');
  await reset.click();
  await waitFor(([start, end]) => {
    const a = document.querySelector('[data-page="config"] [data-config-start]');
    const b = document.querySelector('[data-page="config"] [data-config-end]');
    return !!a && !!b && a.value === start && b.value === end;
  }, ['2025-02-01', '2025-05-31'], '恢复初始对照 must clear stale drafts: date boxes did not return to the default window');
  await waitRange(['config'], ['2025-02-01', '2025-05-31'], 'applied range after reset');
  if (await page.locator('[data-page="config"] [role="alert"]').count() !== 0) fail('reset must clear the invalid-range alert');
  // 5b: the custom range applies and is read by every page.
  await page.fill('[data-page="config"] [data-config-start]', '2025-03-10');
  await page.fill('[data-page="config"] [data-config-end]', '2025-03-31');
  const applied = ['2025-03-10', '2025-03-31'];
  await waitRange(['config', 'market', 'chips'], applied, 'custom range application');
  await go('market');
  if (await page.locator('[data-page="market"] input[type="date"]').count() !== 0) fail('market page must not contain date inputs');
  if (await page.locator('[data-page="market"] [data-picker-embedded]').count() !== 0) fail('market page must not embed the bond picker');
  if (await page.locator('[data-page="market"] button', { hasText: '管理比较篮' }).count() !== 0) fail('market page must not offer basket management');
  await go('config');
  // 5c-1: ordered interval whose end lies beyond the research bounds (2019-01-01..2026-10-31) —
  // rejected by bounds validation alone; the applied range must not move.
  await page.fill('[data-page="config"] [data-config-end]', '2027-01-15');
  await waitFor(() => {
    const alert = document.querySelector('[data-page="config"] [role="alert"]');
    return !!alert && alert.textContent.includes('2027-01-15');
  }, undefined, 'out-of-bounds end must be flagged as an invalid draft');
  let range = await rangeOf('config');
  if (range[0] !== applied[0] || range[1] !== applied[1]) fail(`out-of-bounds end overwrote the applied range: ${range}`);
  // 5c-2: separate reversed-interval case — both dates inside bounds, ordering alone invalidates.
  await page.fill('[data-page="config"] [data-config-end]', '2025-03-01');
  await waitFor(() => {
    const alert = document.querySelector('[data-page="config"] [role="alert"]');
    return !!alert && alert.textContent.includes('2025-03-01');
  }, undefined, 'reversed draft must be flagged as an invalid draft');
  let reversed = await rangeOf('config');
  if (reversed[0] !== applied[0] || reversed[1] !== applied[1]) fail(`reversed draft overwrote the applied range: ${reversed}`);
  // Valid re-entry re-applies the range.
  await page.fill('[data-page="config"] [data-config-start]', '2025-03-10');
  await page.fill('[data-page="config"] [data-config-end]', '2025-03-31');
  await waitRange(['config'], applied, 'valid re-entry');
  range = await rangeOf('config');
  if (range[0] !== applied[0] || range[1] !== applied[1]) fail(`valid re-entry did not reapply the range: ${range}`);

  // -- Scenario 6: market page keeps its settings columns and the research appendix.
  await go('market');
  await waitFor(() => {
    const titles = [...document.querySelectorAll('[data-page="market"] .bo-settings h3')].map(h => h.textContent);
    return titles.some(t => t.includes('行情设置')) && titles.some(t => t.includes('量能设置'));
  }, undefined, 'market page must keep 行情设置 and 量能设置 columns');
  const settingsTitles = await page.locator('[data-page="market"] .bo-settings h3').allTextContents();
  if (!settingsTitles.some(t => t.includes('行情设置'))) fail(`market page lost 行情设置 (found: ${settingsTitles})`);
  if (!settingsTitles.some(t => t.includes('量能设置'))) fail(`market page lost 量能设置 (found: ${settingsTitles})`);
  const appendix = await one('[data-page="market"] details:has(summary)');
  const summaryText = await appendix.locator('summary').first().textContent();
  if (!summaryText.includes('研究说明')) fail(`market appendix summary mismatch: ${summaryText}`);

  if (errors.length) fail(`runtime errors on Chromium:\n${errors.join('\n')}`);
  return 'PASS v5-config';
}
