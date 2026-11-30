// Task 4 browser acceptance: 量价联动贯穿线与面额单位 (single volume-date guide overlay + face amounts in 百万元).
// Run against the built candidate served at http://127.0.0.1:8788/ :
//   playwright-cli -s=bond-v5-review run-code --filename tests/browser/v5-volume.js
// The file must evaluate to a single async page => { ... } expression.
async page => {
  const BASE = 'http://127.0.0.1:8788/';
  const MARKET = '[data-page="market"]';
  const MARKET_SVG = MARKET + ' svg[data-observatory-plot="market"]';
  const LANE_SVG = MARKET + ' svg[data-observatory-plot="volume"]';
  const VOLUME_SETTINGS = MARKET + ' .bo-settings:has(h3:text-is("量能设置"))';
  const MARKET_SETTINGS = MARKET + ' .bo-settings:has(h3:text-is("行情设置"))';
  const volumeMetric = VOLUME_SETTINGS + ' select[aria-label="量能指标"]';
  const stackSelect = VOLUME_SETTINGS + ' label:has-text("分行") select';
  const ma5Box = VOLUME_SETTINGS + ' label:has-text("MA5") input[type="checkbox"]';
  const ma10Box = VOLUME_SETTINGS + ' label:has-text("MA10") input[type="checkbox"]';
  const barsSelector = LANE_SVG + ' rect';
  const GUIDE = MARKET + ' [data-guide="volume-date"]';
  const SCROLL = MARKET + ' .bo-volume-scroll';
  const errors = [];
  page.on('console', message => {
    if (message.type() === 'error' && !message.text().includes('Failed to load resource')) errors.push('console.error: ' + message.text());
  });
  page.on('pageerror', err => errors.push('pageerror: ' + err.message));

  const fail = message => { throw new Error('v5-volume: ' + message); };
  const waitFor = (fn, arg, step) => page.waitForFunction(fn, arg, {timeout: 15000})
    .catch(() => fail(step));
  const waitCount = async (selector, expected, step) => {
    // Poll through the Playwright locator engine so :has-text()/:text-is() selectors stay valid.
    const deadline = Date.now() + 15000;
    for (;;) {
      if (await page.locator(selector).count() === expected) return;
      if (Date.now() > deadline) fail(`${step}: expected ${expected} of ${selector}, found ${await page.locator(selector).count()}`);
      await page.waitForTimeout(200);
    }
  };
  // The app maps dates to viewBox x via dateScale: L=56, right=W-20, a/b from the page range attrs,
  // UTC days. Replicated here so guide geometry is checked against the app's own scale.
  const scaleInfo = () => page.evaluate(marketSel => {
    const svg = document.querySelector(marketSel);
    const pageEl = svg.closest('[data-page]');
    const DAY = 86400000;
    const time = d => Date.parse(d + 'T00:00:00Z') / DAY;
    return {
      a: time(pageEl.getAttribute('data-range-start')),
      b: time(pageEl.getAttribute('data-range-end')),
      W: svg.viewBox.baseVal.width,
      rect: svg.getBoundingClientRect(),
    };
  }, MARKET_SVG);
  // Predicates run in-page and only see their arg; they must return a BOOLEAN for waitForFunction
  // (a raw 0 distance would be falsy and poll forever), so each helper pairs a boolean predicate
  // with a numeric readout used only for the failure message.
  // Guide line screen x must sit on its data-date within 2px — polled, not single-read.
  const checkGuideX = async step => {
    const measure = ([guideSel, marketSel, rangeSel]) => {
      const guide = document.querySelector(guideSel);
      const market = document.querySelector(marketSel);
      const pageEl = market && market.closest(rangeSel);
      if (!guide || !market || !pageEl || !guide.querySelector('line')) return false;
      const DAY = 86400000;
      const time = d => Date.parse(d + 'T00:00:00Z') / DAY;
      const a = time(pageEl.getAttribute('data-range-start'));
      const b = time(pageEl.getAttribute('data-range-end'));
      const W = market.viewBox.baseVal.width;
      const date = guide.getAttribute('data-date');
      const mRect = market.getBoundingClientRect();
      const gRect = guide.querySelector('line').getBoundingClientRect();
      const expected = mRect.left + (56 + (time(date) - a) / (b - a) * (W - 20 - 56)) / W * mRect.width;
      return Math.abs(gRect.left + gRect.width / 2 - expected) <= 2;
    };
    const readError = ([guideSel, marketSel, rangeSel]) => {
      const guide = document.querySelector(guideSel);
      const market = document.querySelector(marketSel);
      const pageEl = market && market.closest(rangeSel);
      if (!guide || !market || !pageEl || !guide.querySelector('line')) return -1;
      const DAY = 86400000;
      const time = d => Date.parse(d + 'T00:00:00Z') / DAY;
      const a = time(pageEl.getAttribute('data-range-start'));
      const b = time(pageEl.getAttribute('data-range-end'));
      const W = market.viewBox.baseVal.width;
      const mRect = market.getBoundingClientRect();
      const gRect = guide.querySelector('line').getBoundingClientRect();
      const expected = mRect.left + (56 + (time(guide.getAttribute('data-date')) - a) / (b - a) * (W - 20 - 56)) / W * mRect.width;
      return Math.abs(gRect.left + gRect.width / 2 - expected);
    };
    await page.waitForFunction(measure, [GUIDE, MARKET_SVG, '[data-page]'], {timeout: 15000}).catch(async () => {
      const err = await page.evaluate(readError, [GUIDE, MARKET_SVG, '[data-page]']).catch(() => -1);
      fail(`${step}: guide line x is ${err < 0 ? 'unmeasurable' : err.toFixed(1) + 'px'} off its data-date position, tolerance 2px`);
    });
  };
  // Guide line bottom must end on the visible volume viewport bottom (≤3px) — polled so a
  // re-measurement pass must actually settle, instead of one read after a fixed sleep.
  const assertBottomGap = async step => {
    const settled = ([guideSel, scrollSel]) => {
      const guide = document.querySelector(guideSel);
      const scroll = document.querySelector(scrollSel);
      if (!guide || !scroll || !guide.querySelector('line')) return false;
      const line = guide.querySelector('line').getBoundingClientRect();
      return Math.abs(line.bottom - scroll.getBoundingClientRect().bottom) <= 3;
    };
    const readGap = ([guideSel, scrollSel]) => {
      const guide = document.querySelector(guideSel);
      const scroll = document.querySelector(scrollSel);
      if (!guide || !scroll || !guide.querySelector('line')) return -1;
      const line = guide.querySelector('line').getBoundingClientRect();
      return Math.abs(line.bottom - scroll.getBoundingClientRect().bottom);
    };
    await page.waitForFunction(settled, [GUIDE, SCROLL], {timeout: 15000}).catch(async () => {
      const gap = await page.evaluate(readGap, [GUIDE, SCROLL]).catch(() => -1);
      fail(`${step}: guide line bottom stayed ${gap < 0 ? 'unmeasurable' : gap.toFixed(1) + 'px'} off the visible volume viewport bottom, tolerance 3px`);
    });
  };
  // Capture every export blob (CSV and SVG both go through URL.createObjectURL) so assertions can
  // inspect exported content without depending on download events.
  const captureExports = () => page.evaluate(() => {
    if (window.__exports) return;
    window.__exports = [];
    const original = URL.createObjectURL.bind(URL);
    URL.createObjectURL = blob => {
      Promise.resolve(blob.text()).then(text => { window.__exports.push(text); }).catch(() => {});
      return original(blob);
    };
  });
  const exportedContaining = token => page.evaluate(tokenText => (window.__exports || []).find(t => t.includes(tokenText)) || '', token);

  await page.goto(BASE);
  // Readiness gate: split snapshot + React mount need a beat before nav is interactive.
  await waitFor(() => {
    const nav = document.querySelector('[data-nav="topics"]');
    return !!nav && nav.querySelectorAll('a[data-route]').length === 3;
  }, undefined, 'topic nav with three tabs did not render after load');
  await page.click('[data-nav="topics"] a[data-route="market"]');
  // Predicates run in-page: only the arg parameter is available, so pass the section selector in.
  await waitFor(sel => document.querySelectorAll(sel + ' [data-legend-id]').length === 6
    && document.querySelectorAll(sel + ' [data-price-mark]').length > 50,
  MARKET, 'market pane did not load legend rows and price marks');
  await captureExports();

  // -- 1. volume defaults: 日换手率 metric, per-bond lanes, MA5/MA10 off.
  if (await page.locator(volumeMetric).inputValue() !== 'turnover') {
    fail(`default volume metric should be turnover (日换手率), got ${await page.locator(volumeMetric).inputValue()}`);
  }
  if (await page.locator(stackSelect).inputValue() !== 'bond') {
    fail(`default lane grouping should be 按券 (bond), got ${await page.locator(stackSelect).inputValue()}`);
  }
  if (await page.locator(ma5Box).isChecked()) fail('default MA5 should be unchecked');
  if (await page.locator(ma10Box).isChecked()) fail('default MA10 should be unchecked');
  await waitFor(sel => document.querySelectorAll(sel).length > 0, barsSelector, 'volume bars did not render');

  // -- 2. hovering a volume bar raises exactly ONE guide line for the whole group
  //        (unique [data-guide="volume-date"] spanning market top to visible volume bottom).
  await page.locator(barsSelector).first().hover({force: true});
  await waitCount(GUIDE, 1, 'hovering a volume bar must produce exactly one volume-date guide');
  const hoverDate = await page.locator(GUIDE).getAttribute('data-date');
  if (!/^\d{4}-\d{2}-\d{2}$/.test(hoverDate || '')) fail(`guide data-date must be an ISO date, got ${hoverDate}`);
  await checkGuideX('hovered guide');

  // -- 3. clicking the bar locks the date; the guide survives pointer leave and scrolling.
  const barCenterVx = await page.evaluate(sel => {
    const rect = document.querySelector(sel);
    return rect.x.baseVal.value + rect.width.baseVal.value / 2;
  }, barsSelector);
  await page.locator(barsSelector).first().click({force: true});
  await waitCount(GUIDE, 1, 'clicked bar must keep exactly one volume-date guide');
  const info = await scaleInfo();
  const DAY = 86400000;
  const pinnedDate = await page.evaluate(([guideSel, vx, a, b, W]) => {
    const guide = document.querySelector(guideSel);
    const date = guide.getAttribute('data-date');
    const day = Date.parse(date + 'T00:00:00Z') / 86400000;
    const barDay = Math.round(a + (vx - 56) / (W - 20 - 56) * (b - a));
    return {date, sameDay: Math.abs(day - barDay) < 0.5};
  }, [GUIDE, barCenterVx, info.a, info.b, info.W]);
  if (!pinnedDate.sameDay) fail(`locked guide date ${pinnedDate.date} is not the clicked bar's date`);

  // -- 3b. 点击锁定后横移不改变 data-date: hovering a clearly different date's bar in the SAME lane
  //        while locked must leave the guide untouched (the app's if(!pin) hover guard).
  const otherBar = await page.evaluate(([sel, lockedIso, a, b, W]) => {
    const svg = document.querySelector(sel); // first lane svg = same lane as the clicked bar
    const rects = [...svg.querySelectorAll('rect')];
    const locked = Date.parse(lockedIso + 'T00:00:00Z') / 86400000;
    for (let i = rects.length - 1; i >= 0; i--) {
      const r = rects[i];
      const vx = r.x.baseVal.value + r.width.baseVal.value / 2;
      const day = Math.round(a + (vx - 56) / (W - 20 - 56) * (b - a));
      if (Math.abs(day - locked) >= 3) return {index: i};
    }
    return null;
  }, [LANE_SVG, pinnedDate.date, info.a, info.b, info.W]);
  if (!otherBar) fail('no second bar with a clearly different date found in the first lane');
  await page.locator(LANE_SVG).first().locator('rect').nth(otherBar.index).hover({force: true});
  await page.waitForTimeout(250);
  await waitCount(GUIDE, 1, 'hovering another bar while locked must keep exactly one guide');
  if (await page.locator(GUIDE).getAttribute('data-date') !== pinnedDate.date) {
    fail(`hovering while locked must not move the guide: ${pinnedDate.date} -> ${await page.locator(GUIDE).getAttribute('data-date')}`);
  }

  // -- 4. locked + scrolled: data-date unchanged, line bottom stays on the visible volume viewport bottom.
  await page.locator(SCROLL).evaluate(el => { el.scrollTop += 90; });
  await waitCount(GUIDE, 1, 'locked guide must survive scrolling the volume lanes');
  const afterScrollDate = await page.locator(GUIDE).getAttribute('data-date');
  if (afterScrollDate !== pinnedDate.date) fail(`scrolling must not change the locked data-date: ${pinnedDate.date} -> ${afterScrollDate}`);
  await assertBottomGap('scrolled locked guide');

  // -- 5. Esc clears the guide entirely.
  await page.keyboard.press('Escape');
  await waitCount(GUIDE, 0, 'Esc must clear the volume-date guide');

  // -- 6. clicking the price plot produces the market readout but must NOT move the volume guide.
  await page.locator(barsSelector).first().click({force: true});
  await waitCount(GUIDE, 1, 're-click must lock the volume-date guide again');
  const lockedDate = await page.locator(GUIDE).getAttribute('data-date');
  // Locator click with element-relative position: it scrolls the price plot into view first,
  // so the click cannot land on a stale viewport coordinate after the bar click scrolled the page.
  const plotBox = await page.locator(MARKET_SVG).boundingBox();
  await page.locator(MARKET_SVG).click({position: {x: plotBox.width * 0.5, y: 20}}); // blank region near the top of the price plot
  await waitFor(sel => !!document.querySelector(sel), MARKET + ' .bo-price-readout',
    'clicking the price plot area must produce the market readout');
  await waitCount(GUIDE, 1, 'price-plot click must not remove the volume-date guide');
  if (await page.locator(GUIDE).getAttribute('data-date') !== lockedDate) {
    fail(`price-plot click must not move the volume-date guide: ${lockedDate} -> ${await page.locator(GUIDE).getAttribute('data-date')}`);
  }
  await waitCount(LANE_SVG + ' line[opacity=".5"]', 0, 'volume lanes must not render their own segmented guides anymore');
  await checkGuideX('locked guide after price click');

  // -- 6b. a source toggle (独立估值 / 成交及成交日汇总) swaps series and readout rows, which shifts
  //        the volume viewport without touching scale/lanes/pins; the guide must re-measure its
  //        geometry and keep ending on the visible volume viewport bottom.
  const readoutRows = MARKET + ' .bo-price-readout > div';
  const rowsBefore = await page.locator(readoutRows).count();
  if (!rowsBefore) fail('price readout should list rows before the source toggle');
  const sourceBox = label => MARKET_SETTINGS + ` label:has-text("${label}") input[type="checkbox"]`;
  const waitRowsChange = async prev => {
    const deadline = Date.now() + 15000;
    for (;;) {
      if (await page.locator(readoutRows).count() !== prev) return true;
      if (Date.now() > deadline) return false;
      await page.waitForTimeout(200);
    }
  };
  let toggledLabel = null;
  for (const label of ['独立估值', '成交及成交日汇总']) {
    await page.locator(sourceBox(label)).click();
    if (await waitRowsChange(rowsBefore)) { toggledLabel = label; break; }
    await page.locator(sourceBox(label)).click(); // this source did not change the rows; revert and try the other
    await waitFor(([sel, n]) => document.querySelectorAll(sel).length === n, [readoutRows, rowsBefore],
      'reverting the ineffective source toggle did not restore the readout rows');
  }
  if (!toggledLabel) fail('toggling 独立估值 / 成交及成交日汇总 must change the readout rows while a volume date is locked');
  await waitCount(GUIDE, 1, 'source toggle must keep exactly one volume-date guide');
  if (await page.locator(GUIDE).getAttribute('data-date') !== lockedDate) {
    fail(`source toggle must not move the volume-date guide: ${lockedDate} -> ${await page.locator(GUIDE).getAttribute('data-date')}`);
  }
  // Existence alone proves nothing (the guide predates the toggle): poll until the geometry
  // actually re-settles on the moved volume viewport.
  await assertBottomGap('after source toggle the guide must follow the visible volume viewport');

  // -- 6c. SVG export must keep the locked volume-date marker: the overlay is composed back into
  //        every exported pane at the same date-scale x in that pane's viewBox coordinates.
  const exportInfo = await scaleInfo();
  const expectedX = 56 + (Date.parse(lockedDate + 'T00:00:00Z') / DAY - exportInfo.a)
    / (exportInfo.b - exportInfo.a) * (exportInfo.W - 20 - 56);
  await page.locator(MARKET_SETTINGS + ' button:has-text("导出 SVG")').click();
  await waitFor(() => (window.__exports || []).some(t => t.includes('<svg')), undefined, 'SVG export did not produce content');
  const svgExport = await exportedContaining('<svg');
  const guideInExport = await page.evaluate(([svgText, x]) => {
    const doc = new DOMParser().parseFromString(svgText, 'image/svg+xml');
    const panes = [...doc.querySelectorAll('svg[data-observatory-plot]')];
    const withGuide = panes.filter(pane => [...pane.querySelectorAll('line')]
      .some(line => line.getAttribute('opacity') === '.5' && Math.abs(Number(line.getAttribute('x1')) - x) < 0.5));
    return {panes: panes.length, withGuide: withGuide.length};
  }, [svgExport, expectedX]);
  if (!guideInExport.panes) fail('exported SVG contains no pane charts');
  if (guideInExport.withGuide !== guideInExport.panes) {
    fail(`exported SVG must carry the volume-date guide line in every pane (${guideInExport.withGuide}/${guideInExport.panes}, expected x=${expectedX.toFixed(1)})`);
  }
  await page.locator(sourceBox(toggledLabel)).click(); // restore the pre-toggle source state
  await waitFor(([sel, n]) => document.querySelectorAll(sel).length === n, [readoutRows, rowsBefore],
    'restoring the source toggle did not restore the readout rows');

  // -- 7. clicking a blank spot of the volume lanes clears the guide.
  const blank = await page.evaluate(sel => {
    const svg = document.querySelector(sel);
    const box = svg.getBoundingClientRect();
    const W = svg.viewBox.baseVal.width;
    const blocked = [...svg.querySelectorAll('rect')]
      .filter(r => r.y.baseVal.value < 14)
      .map(r => [r.x.baseVal.value - 3, r.x.baseVal.value + r.width.baseVal.value + 3]);
    for (let vx = 60; vx < W - 20; vx += 3) {
      if (!blocked.some(([lo, hi]) => vx >= lo && vx <= hi)) return {x: vx / W * box.width};
    }
    return {x: box.width * 0.5};
  }, LANE_SVG);
  await page.locator(LANE_SVG).first().click({position: {x: blank.x, y: 6}, force: true});
  await waitCount(GUIDE, 0, 'clicking a blank spot of the volume area must clear the guide');
  await page.keyboard.press('Escape'); // also drop the price readout before the narrow-window pass

  // -- 8. narrowed window: hover again, geometry must stay within 2px.
  const viewBoxBefore = await page.evaluate(sel => document.querySelector(sel).viewBox.baseVal.width, MARKET_SVG);
  await page.setViewportSize({width: 900, height: 760});
  // ResizeObserver -> width state -> rebuilt dateScale: wait for the actual re-scale, not a sleep.
  await waitFor(([sel, prev]) => {
    const svg = document.querySelector(sel);
    return !!svg && svg.viewBox.baseVal.width !== prev;
  }, [MARKET_SVG, viewBoxBefore], 'window resize did not re-scale the market svg');
  await waitFor(sel => document.querySelectorAll(sel).length > 0, barsSelector, 'volume bars did not re-render after narrowing');
  await page.locator(barsSelector).first().hover({force: true});
  await waitCount(GUIDE, 1, 'narrow window: hovering must still produce exactly one volume-date guide');
  await checkGuideX('narrow-window guide');
  await page.setViewportSize({width: 1280, height: 720});
  await page.keyboard.press('Escape');
  await waitCount(GUIDE, 0, 'Esc clears the guide after restoring the window');

  // -- 9. face metric: lane axis and CSV export both speak 百万元, and agree.
  await page.locator(volumeMetric).selectOption('face');
  await waitFor(sel => [...document.querySelectorAll(sel)].some(t => t.textContent.includes('百万元')),
    LANE_SVG + ' text', 'face mode: lane axis text must show the 百万元 unit');
  const ariaOk = await page.evaluate(sel => [...document.querySelectorAll(sel)]
    .every(svg => (svg.getAttribute('aria-label') || '').includes('百万元')), LANE_SVG);
  if (!ariaOk) fail('face mode: lane svg aria-label must carry the 百万元 unit');
  await page.locator(MARKET_SETTINGS + ' button:has-text("导出图中数据 CSV")').click();
  await waitFor(() => (window.__exports || []).some(t => t.includes('"单位"')), undefined, 'CSV export did not produce content');
  const csv = await exportedContaining('"单位"');
  if (!csv.includes('"单位"')) fail('CSV export is missing the 单位 column');
  if (!csv.includes('"百万元"')) fail('CSV export must carry the 百万元 unit for face rows');
  if (csv.includes('"万元"')) fail('CSV export must not carry a bare 万元 unit cell in face mode');
  if (!csv.includes('"face"')) fail('CSV export must contain face-metric rows (指标="face")'); // cells are fully quoted; 指标 keeps the raw metric key

  if (errors.length) fail(`runtime errors on Chromium:\n${errors.join('\n')}`);
  return 'PASS v5-volume';
}
