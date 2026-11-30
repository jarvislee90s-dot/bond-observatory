// Review-fix browser acceptance: P1-2 blank-click crash, P2-3 audit bases/benchmarks per column,
// P2-4 dense single-point hover. Run against the built candidate served at http://127.0.0.1:8788/ :
//   playwright-cli -s=bond-v5-review run-code --filename tests/browser/v5-fixes.js
// The file must evaluate to a single async page => { ... } expression.
async page => {
  const BASE = 'http://127.0.0.1:8788/';
  const errors = [];
  page.on('console', message => {
    if (message.type() === 'error' && !message.text().includes('Failed to load resource')) errors.push('console.error: ' + message.text());
  });
  page.on('pageerror', err => errors.push('pageerror: ' + err.message));

  const fail = message => { throw new Error('v5-fixes: ' + message); };
  // waitFor runs an IN-PAGE predicate (document.* only); waitNode polls a NODE-side async check.
  const waitFor = (fn, arg, step) => page.waitForFunction(fn, arg, {timeout: 20000})
    .catch(() => fail(step));
  const waitNode = async (fn, step) => {
    const deadline = Date.now() + 20000;
    for (;;) {
      if (await fn()) return;
      if (Date.now() > deadline) fail(step);
      await page.waitForTimeout(200);
    }
  };
  const waitCount = async (selector, expected, step) => {
    const deadline = Date.now() + 20000;
    for (;;) {
      if (await page.locator(selector).count() === expected) return;
      if (Date.now() > deadline) fail(`${step}: expected ${expected} of ${selector}`);
      await page.waitForTimeout(200);
    }
  };

  const MARKET = '[data-page="market"]';
  const SETTINGS = MARKET + ' .bo-settings:has(h3:text-is("行情设置"))';
  const metricSelect = SETTINGS + ' label:has-text("指标") select';
  const benchmarkSelect = SETTINGS + ' select[aria-label="共同基准"]';
  const MARKET_SVG = MARKET + ' [data-observatory-plot="market"]';
  const marksSelector = MARKET + ' [data-price-mark]';
  const RULER = MARKET + ' .bo-ruler';
  const rulerBox = RULER + ' label:has-text("同日双序列量尺") input[type="checkbox"]';
  const rulerDateInput = RULER + ' label:has-text("比较日") input[type="date"]';
  const auditRows = '.bo-audit tbody tr';

  const expectMarketReady = async () => {
    await waitCount(MARKET + ' [data-legend-id]', 6, 'legend rows');
    await waitFor(sel => document.querySelectorAll(sel).length > 50, marksSelector, 'market marks did not load');
  };
  const gotoMarket = async () => {
    await page.goto(BASE);
    await waitFor(() => {
      const nav = document.querySelector('[data-nav="topics"]');
      return !!nav && nav.querySelectorAll('a[data-route]').length === 3;
    }, undefined, 'topic nav did not render');
    await page.click('[data-nav="topics"] a[data-route="market"]');
    await expectMarketReady();
  };
  const check = async (label, expected, step) => {
    const box = page.locator(`${SETTINGS} label:has-text("${label}") input[type="checkbox"]`);
    if (await box.isChecked() !== expected) {
      if (expected) await box.check(); else await box.uncheck();
    }
    if (await box.isChecked() !== expected) fail(`${step}: checkbox ${label} should end ${expected ? 'checked' : 'unchecked'}`);
  };
  const rowFor = async code => page.locator(auditRows).filter({hasText: code}).first();

  // ================================================================= P1-2
  // Uncheck both sources → the chart has NO series; clicking the blank plot must not crash:
  // no pageerror, the frame survives, the readout renders explicit missing reasons; re-enabling
  // the sources restores marks and observed readout rows.
  await gotoMarket();
  await check('成交及成交日汇总', false, 'P1-2 disable trades');
  await check('独立估值', false, 'P1-2 disable valuations');
  await waitFor(() => document.querySelectorAll('[data-page="market"] [data-price-mark]').length === 0,
    undefined, 'P1-2 marks should disappear with both sources off');
  await page.locator(MARKET_SVG).click({position: {x: 400, y: 180}});
  await page.waitForTimeout(300);
  if (errors.length) fail('P1-2 blank click raised runtime errors: ' + errors.join(' | '));
  const readout = MARKET + ' .bo-price-readout';
  await waitCount(readout, 1, 'P1-2 readout should render on blank click');
  const readoutText = await page.locator(readout).textContent();
  if (!readoutText.includes('无适用来源序列')) fail('P1-2 readout should show the explicit missing reason, got: ' + readoutText);
  await waitCount(MARKET_SVG, 1, 'P1-2 chart frame must survive');
  await waitCount(MARKET + ' [data-legend-id]', 6, 'P1-2 legend must survive');
  await check('成交及成交日汇总', true, 'P1-2 restore trades');
  await check('独立估值', true, 'P1-2 restore valuations');
  await expectMarketReady();
  const restored = await page.locator(readout).textContent();
  if (!restored.includes('观测')) fail('P1-2 readout should show observed rows after sources return, got: ' + restored);

  // ================================================================= P2-4 (range part 1)
  // 全区间 on the config page makes dense series; hovering 22万科05 dense trades must pick the
  // actual single observation with 券名/日期/指标/值/来源.
  await page.click('[data-nav="topics"] a[data-route="config"]');
  await page.click('[data-page="config"] button:has-text("全区间")');
  await page.click('[data-nav="topics"] a[data-route="market"]');
  await waitFor(() => {
    const section = document.querySelector('[data-page="market"]');
    return section?.getAttribute('data-range-start') === '2019-01-01'
      && section?.getAttribute('data-range-end') === '2026-10-31';
  }, undefined, 'P2-4 full range should apply to the market page');
  await expectMarketReady();
  const denseCount = await page.locator(MARKET + ' [data-dense-count]').count();
  if (denseCount < 1) fail(`P2-4 expected at least one dense series over the full range, found ${denseCount}`);
  const denseBox = await page.locator(MARKET + ' [data-dense-count]').first().boundingBox();
  if (!denseBox) fail('P2-4 dense path has no bounding box');
  let pickedText = null;
  for (const fraction of [0.55, 0.45, 0.35, 0.62, 0.5, 0.68, 0.4, 0.58, 0.48, 0.52]) {
    await page.mouse.move(denseBox.x + denseBox.width * fraction, denseBox.y + denseBox.height * 0.45);
    await page.waitForTimeout(120);
    if (await page.locator(MARKET + ' [data-picked-point]').count() === 1) {
      pickedText = (await page.locator(MARKET + ' [data-picked-point]').textContent()).replace(/\s+/g, ' ').trim();
      break;
    }
  }
  if (!pickedText) fail('P2-4 hovering dense trades never produced a picked-point tooltip');
  if (!/22万科05 · \d{4}-\d{2}-\d{2}/.test(pickedText)) fail('P2-4 picked tooltip should carry 券名+日期, got: ' + pickedText);
  if (!pickedText.includes('收益率') || !pickedText.includes('来源')) fail('P2-4 picked tooltip should carry 指标+来源, got: ' + pickedText);

  // ================================================================= P2-3
  // Ruler audit on real data: price mode keeps known YTE basis + usable same-day benchmark in 元;
  // trade/valuation cells each show their own tenor/benchmark; switching the 共同基准 hides the
  // previous benchmark's value and provenance until the new curve lands.
  await page.locator(rulerBox).check();
  await waitCount(RULER + ' .bo-audit', 1, 'P2-3 audit table should open');
  await page.locator(rulerDateInput).fill('2025-04-22');
  await waitFor(() => {
    const table = document.querySelector('.bo-audit');
    return !!table && !table.textContent.includes('基准加载中');
  }, undefined, 'P2-3 audit rows for 2025-04-22');
  await page.locator(metricSelect).selectOption('price');
  await page.waitForTimeout(500);
  // Price mode keeps real bases, so a bond may list YTM and YTE rows; assert the YTE row.
  const van0422 = page.locator(auditRows).filter({hasText: '23珠华01'}).filter({hasText: 'YTE'}).first();
  if (await van0422.count() !== 1) fail('P2-3 missing YTE audit row for 23珠华01 (148438.SZ)');
  const priceRowText = (await van0422.textContent()).replace(/\s+/g, ' ');
  if (!priceRowText.includes('元')) fail('P2-3 price mode should show 元 in the 148438.SZ row, got: ' + priceRowText);
  if (!priceRowText.includes('YTE')) fail('P2-3 price mode should keep the known YTE basis, got: ' + priceRowText);
  if (!/基准 \d+\.\d{4} %/.test(priceRowText)) fail('P2-3 price mode should show a same-day benchmark, got: ' + priceRowText);
  await waitNode(async () => (await page.locator(auditRows).filter({hasText: '22万科05'}).count()) >= 1,
    'P2-3 missing audit row for 149975.SZ');
  // barrier: hold the AA- family shards so the quiet swap cannot complete mid-assertion
  const AA_MINUS_SHARDS = '**/data/curve-f46814c55293f9-*.json';
  const heldRoutes = [];
  let holdBarrier = true;
  const releaseBarrier = async () => {
    holdBarrier = false;
    for (const route of heldRoutes.splice(0)) await route.continue().catch(() => {});
    await page.unroute(AA_MINUS_SHARDS).catch(() => {});
  };
  try {
    await page.route(AA_MINUS_SHARDS, async route => {
      if (holdBarrier) { heldRoutes.push(route); return; }
      await route.continue();
    });
    const van0307Rows = page.locator(auditRows).filter({hasText: '22万科05'});
    const van0307 = van0307Rows.first();
    if (await van0307Rows.count() < 1) fail('P2-3 missing audit row for 22万科05 (149975.SZ)');
    const anyRowShows = async pattern => {
      const n = await van0307Rows.count();
      for (let i = 0; i < n; i++) if (pattern(await van0307Rows.nth(i).textContent())) return true;
      return false;
    };
    await page.locator(rulerDateInput).fill('2023-03-07');
    await waitFor(() => {
      const table = document.querySelector('.bo-audit');
      return !!table && table.textContent.includes('2023-03-07');
    }, undefined, 'P2-3 audit should switch to 2023-03-07');
    await page.waitForTimeout(800);
    if (!await anyRowShows(text => /基准 \d+\.\d{4} %/.test(text)))
      fail('P2-3 2023-03-07 rows should show per-column benchmarks');
    await page.locator(benchmarkSelect).selectOption({label: '中债中短期票据收益率曲线(AA-)'});
    await waitNode(async () => heldRoutes.length > 0, 'P2-3 barrier never engaged');
    await page.waitForTimeout(400);
    if (!await anyRowShows(text => text.includes('基准加载中')))
      fail('P2-3 benchmark column should show 基准加载中 during flight');
    if (await anyRowShows(text => /\d+\.\d{4} %/.test(text) || text.includes('来源')))
      fail('P2-3 previous benchmark numbers and provenance must hide during flight');
    await releaseBarrier();
    await waitNode(async () => await anyRowShows(text => /基准 \d+\.\d{4} %/.test(text)) && !await anyRowShows(text => text.includes('加载')),
      'P2-3 benchmark should return numerically after the new curve lands');
    // multi-record disclosure: click a 源 button, the note lists 期限/基准 per record
    const sourceButton = page.locator(auditRows).filter({hasText: '22万科05'}).first().locator('.bo-audit-src').first();
    if (await sourceButton.count() >= 1) {
      await sourceButton.click();
      const note = await page.locator(auditRows).filter({hasText: '22万科05'}).first().locator('.bo-audit-src-detail').first().textContent();
      if (!note.includes('期限') || !note.includes('基准')) fail('P2-3 disclosure should list 期限+基准 per record, got: ' + note);
    }
  } finally {
    await releaseBarrier();
  }
  await page.locator(metricSelect).selectOption('yield');
  if (errors.length) fail('P2-3 raised runtime errors: ' + errors.join(' | '));

  // ================================================================= P2-4 (restore + sparse)
  // Back to the default range: sparse marks keep native titles (no dense path), the click readout
  // still works, and enabling interpolation still shows 锚点 for in-gap pins.
  // Close the ruler first: its date (2023-03-07) extends the request window past the default
  // range, which legitimately keeps 22万科05 dense — the sparse check needs the default window.
  await page.locator(rulerBox).uncheck();
  await page.click('[data-nav="topics"] a[data-route="config"]');
  await page.click('[data-page="config"] button:has-text("恢复初始对照")');
  await page.click('[data-nav="topics"] a[data-route="market"]');
  await waitFor(() => {
    const section = document.querySelector('[data-page="market"]');
    return section?.getAttribute('data-range-start') === '2025-02-01'
      && section?.getAttribute('data-range-end') === '2025-05-31';
  }, undefined, 'P2-4 restore should reapply the default range');
  await expectMarketReady();
  // NOTE: with the real distressed-bond trade data, several default-range series legitimately
  // exceed the 1500-point dense threshold — dense paths existing here is expected, not a bug.

  // -- P2-4b: a cursor DIRECTLY on a rendered valuation mark wins over the dense proximity
  //    picker (no picked tooltip with a neighbouring trade's value; the native title keeps the
  //    actual record), and the dense-pick tooltip renders white text inside the plot bounds.
  const valSel = `${MARKET} [data-price-mark][data-kind="valuation"]`;
  await waitNode(async () => (await page.locator(valSel).count()) >= 1, 'P2-4b expected at least one valuation mark');
  const val = page.locator(valSel).first();
  const valValue = await val.getAttribute('data-value');
  const valDate = await val.getAttribute('data-date');
  await val.hover({force: true});
  await page.waitForTimeout(300);
  const pickedNow = await page.locator(MARKET + ' [data-picked-point]').count();
  if (pickedNow !== 0) {
    const t = (await page.locator(MARKET + ' [data-picked-point]').textContent()).replace(/\s+/g, ' ');
    if (pickedNow === 1 && !t.includes(Number(valValue).toFixed(4)))
      fail(`P2-4b direct valuation hit (${valDate}, ${valValue}) was masked by the proximity picker: tooltip "${t}"`);
  }
  const valTitle = await val.evaluate(el => el.querySelector('title')?.textContent || '');
  if (!valTitle.includes(Number(valValue).toFixed(4))) fail(`P2-4b valuation native title lost its value: ${valTitle}`);
  let tipBox = null;
  for (const fraction of [0.55, 0.45, 0.35, 0.62]) {
    await page.mouse.move(denseBox.x + denseBox.width * fraction, denseBox.y + denseBox.height * 0.45);
    await page.waitForTimeout(150);
    if (await page.locator(MARKET + ' [data-picked-point]').count() === 1) { tipBox = true; break; }
  }
  if (!tipBox) fail('P2-4b dense pick tooltip never appeared');
  const tip = page.locator(MARKET + ' [data-picked-point]');
  const textColor = await tip.locator('text').first().evaluate(el => getComputedStyle(el).fill);
  if (textColor !== 'rgb(255, 255, 255)') fail(`P2-4b tooltip text must stay white on the dark card, got ${textColor}`);
  const svgBox = await page.locator(MARKET_SVG).boundingBox();
  tipBox = await tip.boundingBox();
  const corners = [[tipBox.x, tipBox.y], [tipBox.x + tipBox.width, tipBox.y], [tipBox.x, tipBox.y + tipBox.height], [tipBox.x + tipBox.width, tipBox.y + tipBox.height]];
  for (const [cx, cy] of corners)
    if (cx < svgBox.x - 1 || cx > svgBox.x + svgBox.width + 1 || cy < svgBox.y - 1 || cy > svgBox.y + svgBox.height + 1)
      fail(`P2-4b tooltip overflows the plot: tip ${tipBox.width}x${tipBox.height} @ (${tipBox.x.toFixed(0)},${tipBox.y.toFixed(0)}) vs svg ${svgBox.width}x${svgBox.height}`);
  await page.mouse.move(8, 320);
  await page.waitForTimeout(400);
  // The restore swapped the DataComponent subtree for a reload skeleton, so pin the chart again
  // (retry until the readout renders in the CURRENT tree) before asserting its rows.
  let sparseReadout = null;
  for (let attempt = 0; attempt < 4 && !sparseReadout; attempt++) {
    await page.locator(MARKET_SVG).click({position: {x: 500, y: 200}});
    await page.waitForTimeout(700);
    const box = page.locator(MARKET + ' .bo-price-readout');
    if (await box.count() === 1) sparseReadout = await box.textContent();
  }
  if (!sparseReadout) fail('P2-4 sparse-range click readout never rendered');
  if (!sparseReadout.includes('观测')) fail('P2-4 sparse-range click readout should show observed rows, got: ' + sparseReadout);
  await check('成交中位数插值', true, 'P2-4 enable interpolation');
  let anchorSeen = false;
  for (const x of [200, 260, 320, 380, 440, 500, 560, 620, 680, 740, 820]) {
    await page.locator(MARKET_SVG).click({position: {x, y: 210}});
    await page.waitForTimeout(150);
    const text = await page.locator(MARKET + ' .bo-price-readout').textContent();
    if (text.includes('锚点')) { anchorSeen = true; break; }
  }
  if (!anchorSeen) fail('P2-4 interpolated pin never showed 锚点 anchors in the readout');
  if (errors.length) fail('P2-4 raised runtime errors: ' + errors.join(' | '));

  // -- P2-4c: dense batch paths and decorative lines must not swallow pointer events — the
  //    2025-02-10 valuation point of 22万科05 (20.8757 %) receives the hover DIRECTLY
  //    (elementFromPoint hits the mark), and the proximity picker never masks it with the
  //    neighbouring H1万科02 trade (20.9988 %).
  const valSel2 = `${MARKET} [data-price-mark][data-kind="valuation"][data-date="2025-02-10"][data-value="20.8757"]`;
  await waitCount(valSel2, 1, 'P2-4c expected the 2025-02-10 valuation mark of 22万科05');
  const val2 = page.locator(valSel2).first();
  await val2.hover({force: true});
  await page.waitForTimeout(300);
  const hit = await page.evaluate(([sel]) => {
    const box = document.querySelector(sel)?.getBoundingClientRect();
    if (!box) return null;
    const el = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
    return el ? {tag: el.tagName, value: el.getAttribute?.('data-value') ?? null,
      kind: el.getAttribute?.('data-kind') ?? null,
      insideMark: !!el.closest('[data-price-mark][data-value]')} : null;
  }, [valSel2]);
  if (!hit || !hit.insideMark) fail(`P2-4c elementFromPoint at the valuation centre must hit the mark itself, got ${JSON.stringify(hit)}`);
  if (hit.value !== '20.8757') fail(`P2-4c elementFromPoint hit value ${hit.value}, expected the valuation 20.8757`);
  const pickedNow2 = await page.locator(MARKET + ' [data-picked-point]').count();
  if (pickedNow2 === 1) {
    const t = (await page.locator(MARKET + ' [data-picked-point]').textContent()).replace(/\s+/g, ' ');
    if (t.includes('20.9988')) fail(`P2-4c proximity picker masked the direct valuation hit: tooltip "${t}"`);
    if (!t.includes('20.8757')) fail(`P2-4c tooltip should carry the hit valuation value, got "${t}"`);
  }
  const valTitle2 = await val2.evaluate(el => el.querySelector('title')?.textContent || '');
  if (!valTitle2.includes('20.8757')) fail(`P2-4c valuation native title lost its value: ${valTitle2}`);

  if (errors.length) fail('runtime errors collected: ' + errors.join(' | '));
  return 'PASS v5-fixes';
}
