// Task 3 browser acceptance: 行情默认值、主体图例与点位读数 (market defaults, issuer legend, point readouts).
// Run against the built candidate served at http://127.0.0.1:8788/ :
//   playwright-cli -s=bond-v5-review run-code --filename tests/browser/v5-market.js
// The file must evaluate to a single async page => { ... } expression.
async page => {
  const BASE = 'http://127.0.0.1:8788/';
  const errors = [];
  page.on('console', message => {
    if (message.type() === 'error' && !message.text().includes('Failed to load resource')) errors.push('console.error: ' + message.text());
  });
  page.on('pageerror', err => errors.push('pageerror: ' + err.message));

  const fail = message => { throw new Error('v5-market: ' + message); };
  const one = async selector => {
    const count = await page.locator(selector).count();
    if (count !== 1) fail(`expected exactly 1 element for ${selector}, found ${count}`);
    return page.locator(selector);
  };
  const waitFor = (fn, arg, step) => page.waitForFunction(fn, arg, {timeout: 15000})
    .catch(() => fail(step));
  const waitCount = async (selector, expected, step) => {
    // Poll through the Playwright locator engine so :has-text()/:text-is() selectors stay valid.
    const deadline = Date.now() + 15000;
    for (;;) {
      if (await page.locator(selector).count() === expected) return;
      if (Date.now() > deadline) fail(`${step}: expected ${expected} of ${selector}`);
      await page.waitForTimeout(200);
    }
  };

  const MARKET = '[data-page="market"]';
  const SETTINGS = MARKET + ' .bo-settings:has(h3:text-is("行情设置"))';
  // Version-agnostic locator: matches the pre-change markup (wrapping <label>指标<select>) and the
  // post-change markup alike, so the FIRST assertion fails on the metric VALUE, never on a locator.
  const metricSelect = SETTINGS + ' label:has-text("指标") select';
  const benchmarkSelect = SETTINGS + ' select[aria-label="共同基准"]';
  const gapInput = SETTINGS + ' label:has-text("最大缺口") input[type="number"]';
  const interpolateBox = SETTINGS + ' label:has-text("成交中位数插值") input[type="checkbox"]';
  const marksSelector = MARKET + ' [data-price-mark][data-value]';

  const expectMarketReady = async () => {
    await waitCount(MARKET + ' [data-legend-id]', 6, 'initial legend rows');
    await waitFor(sel => document.querySelectorAll(sel).length > 50, MARKET + ' [data-price-mark]',
      'market marks did not load');
  };
  await page.goto(BASE);
  // Readiness gate: split snapshot + React mount need a beat before nav is interactive.
  await waitFor(() => {
    const nav = document.querySelector('[data-nav="topics"]');
    return !!nav && nav.querySelectorAll('a[data-route]').length === 3;
  }, undefined, 'topic nav with three tabs did not render after load');
  await page.click('[data-nav="topics"] a[data-route="market"]');
  await expectMarketReady();

  // -- 1. defaults: metric=收益率, scatter, trades + valuations on, interpolation off;
  //        enabling interpolation reveals a max-gap input defaulting to 30.
  if (await page.locator(metricSelect).inputValue() !== 'yield') {
    fail(`default market metric should be yield (收益率), got ${await page.locator(metricSelect).inputValue()}`);
  }
  const pressed = (await page.locator(SETTINGS + ' .bo-mode button[aria-pressed="true"]').textContent()).trim();
  if (pressed !== '散点') fail(`default chart mode should be 散点, got ${pressed}`);
  const checkState = async (label, expected, step) => {
    const box = page.locator(`${SETTINGS} label:has-text("${label}") input[type="checkbox"]`);
    const actual = await box.isChecked();
    if (actual !== expected) fail(`${step}: checkbox ${label} should be ${expected ? 'checked' : 'unchecked'}, got ${actual ? 'checked' : 'unchecked'}`);
  };
  await checkState('成交及成交日汇总', true, 'default trades');
  await checkState('独立估值', true, 'default valuations');
  await checkState('成交中位数插值', false, 'default interpolation');
  await page.locator(interpolateBox).check();
  await waitCount(gapInput, 1, 'max-gap input appears with interpolation');
  if (await page.locator(gapInput).inputValue() !== '30') {
    fail(`default max gap should be 30, got ${await page.locator(gapInput).inputValue()}`);
  }
  await page.locator(interpolateBox).uncheck();
  await waitCount(gapInput, 0, 'max-gap input hides again');
  await expectMarketReady();

  // -- 2. the 共同基准 select stays visible (常驻) in net-price, yield and spread modes alike.
  for (const [value, name] of [['yield', '收益率'], ['price', '净价'], ['spread', '共同基准利差']]) {
    await page.locator(metricSelect).selectOption(value);
    await waitCount(benchmarkSelect, 1, `共同基准 select must stay visible in ${name} mode`);
  }
  await page.locator(metricSelect).selectOption('yield');
  await expectMarketReady();

  // -- 3. switching the benchmark in yield mode must not move any visible yield mark:
  //        the same batch of marks keeps identical data-value before/after.
  await waitFor(sel => document.querySelectorAll(sel).length > 50, marksSelector,
    'yield marks carrying data-value did not render');
  const collectMarks = () => page.evaluate(selector => [...document.querySelectorAll(selector)]
    .map(m => [m.getAttribute('data-issuer'), m.getAttribute('data-date'), m.getAttribute('data-value')]), marksSelector);
  const before = await collectMarks();
  if (before.length < 50) fail(`expected >=50 yield marks with data-value, got ${before.length}`);
  if (before.some(([issuer, date]) => !issuer || !date)) fail('every price mark must carry data-issuer and data-date');
  const families = await page.locator(benchmarkSelect + ' option').evaluateAll(os => os.map(o => o.value));
  if (!families.length) fail('共同基准 select has no options');
  const current = await page.locator(benchmarkSelect).inputValue();
  const other = families.find(f => f !== current) || current;
  await page.locator(benchmarkSelect).selectOption(other);
  const after = await collectMarks();
  if (after.length !== before.length) fail(`mark count changed after benchmark switch: ${before.length} -> ${after.length}`);
  for (let i = 0; i < before.length; i++) {
    if (before[i][0] !== after[i][0] || before[i][1] !== after[i][1]) fail(`mark ${i} identity moved after benchmark switch: ${before[i]} -> ${after[i]}`);
    if (before[i][2] !== after[i][2]) fail(`data-value changed after benchmark switch at ${after[i][0]} ${after[i][1]}: ${before[i][2]} -> ${after[i][2]}`);
  }
  await page.locator(benchmarkSelect).selectOption(current);

  // -- 4. legend keeps code + remaining tenor and adds the yield-basis field (YTM/YTE/口径待核).
  const row = await one(MARKET + ' [data-legend-id="148438.SZ"]');
  const rowText = await row.textContent();
  if (!rowText.includes('148438.SZ')) fail(`legend row lost the bond code: ${rowText}`);
  if (!/(\d+(\.\d+)?\s*(Y|D))|期限待核|参考期限/.test(rowText)) fail(`legend row lost the remaining tenor: ${rowText}`);
  // A bond may display several yield series (per basis), so the row must list ALL of them.
  const basisText = (await row.locator('[data-legend-basis]').textContent()).trim();
  const basisTokens = basisText.split('·').map(t => t.trim()).filter(Boolean);
  if (!basisTokens.length) fail('legend yield basis field is empty');
  for (const token of basisTokens) {
    if (!['YTM', 'YTE', '口径待核'].includes(token)) fail(`legend yield basis tokens should be YTM/YTE/口径待核, got ${basisText}`);
  }

  // -- 5. issuer focus: hovering a card dims the others (legend cards + chart groups),
  //        leaving restores; Enter locks, Esc clears, a repeated Enter unlocks.
  const cardsSelector = MARKET + ' .bo-legend > section';
  const cardCount = await page.locator(cardsSelector).count();
  if (cardCount < 2) fail(`expected at least 2 issuer cards for focus dimming, got ${cardCount}`);
  const dimState = () => page.evaluate(([cardsSelector, groupsSelector]) => ({
    cards: [...document.querySelectorAll(cardsSelector)].map(c => c.classList.contains('bo-dim')),
    groups: [...document.querySelectorAll(groupsSelector)]
      .map(g => (g.getAttribute('data-issuer') || '') + ':' + (g.classList.contains('bo-dim') ? 'dim' : 'lit')),
  }), [cardsSelector, MARKET + ' svg[data-observatory-plot="market"] g[data-issuer]']);
  const heading = page.locator(cardsSelector).first().locator('.bo-legend-heading');
  const firstIssuer = (await heading.textContent()).trim();
  await heading.hover();
  await waitFor(([cardsSelector, first]) => {
    const cards = [...document.querySelectorAll(cardsSelector)];
    return cards.length && !cards[0].classList.contains('bo-dim') && cards.slice(1).every(c => c.classList.contains('bo-dim'));
  }, [cardsSelector, firstIssuer], 'hovering an issuer card must dim the other cards');
  const state = await dimState();
  const litIssuers = state.groups.filter(entry => entry.endsWith('lit')).map(entry => entry.slice(0, -4));
  if (litIssuers.some(issuer => issuer !== firstIssuer)) {
    fail(`hover must dim chart groups of other issuers; lit groups: ${state.groups.join(', ')}`);
  }
  if (!litIssuers.length) fail(`hover must keep the hovered issuer's chart groups lit: ${state.groups.join(', ')}`);
  await page.mouse.move(8, 320); // leave the legend entirely
  await waitFor(([cardsSelector]) => ![...document.querySelectorAll(cardsSelector)].some(c => c.classList.contains('bo-dim')),
    [cardsSelector], 'pointer leave must restore every card');
  await heading.focus();
  await page.keyboard.press('Enter');
  await page.mouse.move(8, 320);
  await waitFor(([cardsSelector]) => {
    const cards = [...document.querySelectorAll(cardsSelector)];
    return cards.length && !cards[0].classList.contains('bo-dim') && cards.slice(1).every(c => c.classList.contains('bo-dim'));
  }, [cardsSelector], 'Enter must lock the issuer highlight after the pointer leaves');
  await page.keyboard.press('Escape');
  await waitFor(([cardsSelector]) => ![...document.querySelectorAll(cardsSelector)].some(c => c.classList.contains('bo-dim')),
    [cardsSelector], 'Esc must clear the locked highlight');
  await page.keyboard.press('Enter'); // lock again
  await waitFor(([cardsSelector]) => {
    const cards = [...document.querySelectorAll(cardsSelector)];
    return cards.slice(1).every(c => c.classList.contains('bo-dim'));
  }, [cardsSelector], 'second Enter must lock again');
  await page.keyboard.press('Enter'); // repeat press unlocks
  await waitFor(([cardsSelector]) => ![...document.querySelectorAll(cardsSelector)].some(c => c.classList.contains('bo-dim')),
    [cardsSelector], 'a repeated Enter must unlock the highlight');
  await page.mouse.move(8, 320);

  // -- 6. point readouts: hovering a specific valid mark presents that mark's date, the current
  //        metric name, its value and a source; clicking a blank spot of the price plot yields a
  //        same-day multi-series readout whose rows each show a value or an explicit missing state.
  const pick = await page.evaluate(selector => {
    const marks = [...document.querySelectorAll(selector)];
    const index = marks.findIndex(m => m.getAttribute('data-kind') !== 'curve' && Number.isFinite(Number(m.getAttribute('data-value'))));
    if (index < 0) return null;
    const mark = marks[index];
    return {index, date: mark.getAttribute('data-date'), value: mark.getAttribute('data-value')};
  }, marksSelector);
  if (!pick) fail('no valid yield mark available to hover');
  // force: marks are tiny and overdrawn by neighbouring series lines, so Playwright's hit-test
  // would never settle; the mouse still lands exactly on this mark's centre and raises the tooltip.
  await page.locator(marksSelector).nth(pick.index).hover({force: true});
  const hoveredTitle = await page.evaluate(([selector, index]) => {
    const mark = document.querySelectorAll(selector)[index];
    return mark ? (mark.querySelector('title')?.textContent || '') : '';
  }, [marksSelector, pick.index]);
  const fixed = Number(pick.value).toFixed(4);
  if (!hoveredTitle.includes(pick.date)) fail(`mark tooltip must show its own date ${pick.date}: ${hoveredTitle}`);
  if (!hoveredTitle.includes('收益率')) fail(`mark tooltip must show the current metric name 收益率: ${hoveredTitle}`);
  if (!hoveredTitle.includes(fixed)) fail(`mark tooltip must show its value ${fixed}: ${hoveredTitle}`);
  if (!hoveredTitle.includes('来源')) fail(`mark tooltip must show a source (来源) segment: ${hoveredTitle}`);
  const plot = await one(MARKET + ' svg[data-observatory-plot="market"]');
  const box = await plot.boundingBox();
  const clickOffsetX = box.width * 0.5;
  await page.mouse.click(box.x + clickOffsetX, box.y + 20); // blank region near the top of the price plot
  await waitFor(sel => !!document.querySelector(sel), MARKET + ' .bo-price-readout',
    'clicking the price plot area must produce the same-day readout');
  // Derive the clicked-position date by replicating the app's own mapping exactly:
  // css px -> viewBox units, then Plots.jsx dateScale.at(): a=time(start), b=time(end),
  // right=W-20, L=56, day = clamp(round(a + (x-L)/(right-L)*(b-a))), time/dateAt use UTC days.
  const derivedDate = await page.evaluate(([sel, offPx]) => {
    const svg = document.querySelector(sel);
    const width = svg.viewBox.baseVal.width; // == scale.width
    const rect = svg.getBoundingClientRect();
    const vx = offPx / rect.width * width;   // the app maps click px -> scale.width the same way
    const pageEl = svg.closest('[data-page]');
    const DAY = 86400000;
    const time = d => Date.parse(d + 'T00:00:00Z') / DAY;
    const a = time(pageEl.getAttribute('data-range-start')), b = time(pageEl.getAttribute('data-range-end'));
    const right = width - 20;
    const day = Math.min(b, Math.max(a, Math.round(a + (vx - 56) / (right - 56) * (b - a))));
    return new Date(day * DAY).toISOString().slice(0, 10);
  }, [MARKET + ' svg[data-observatory-plot="market"]', clickOffsetX]);
  const header = (await page.locator(MARKET + ' .bo-price-readout strong').textContent()).trim();
  if (header !== derivedDate + ' · 收益率') fail(`readout heading must show the clicked-position date (${derivedDate} · 收益率), got ${header}`);
  // Extra cross-check: the pinned-date guide line inside the plot sits at the clicked x.
  // Guide x1 is in viewBox units; convert to CSS px via renderedWidth/viewBoxWidth before comparing.
  const guide = await page.evaluate(sel => {
    const line = document.querySelector(sel);
    if (!line) return null;
    const svg = line.ownerSVGElement;
    return {x1: Number(line.getAttribute('x1')), viewBoxWidth: svg.viewBox.baseVal.width, cssWidth: svg.getBoundingClientRect().width};
  }, MARKET + ' svg[data-observatory-plot="market"] line[opacity=".5"]');
  if (!guide) fail('pinned-date guide line is missing after clicking the price plot');
  const guideCssX = guide.x1 / guide.viewBoxWidth * guide.cssWidth;
  if (Math.abs(guideCssX - clickOffsetX) > 6) fail(`readout date must be the clicked date: guide x1=${guideCssX} css px vs clicked x=${clickOffsetX} css px`);
  const readoutRows = await page.locator(MARKET + ' .bo-price-readout > div').allTextContents();
  if (readoutRows.length < 2) fail(`same-day readout should list multiple series rows, got ${readoutRows.length}`);
  for (const row of readoutRows) {
    if (/NaN|Infinity/.test(row)) fail(`readout row contains a non-finite value: ${row}`);
    const hasValue = /-?\d+(?:\.\d+)?\s*(?:%|BP|元)(?![\dA-Za-z])/.test(row); // finite number + unit token
    const claimsValue = /·\s*(?:观测|PCHIP 估算)/.test(row); // status keyword as its own ' · ' segment
    const hasReason = /当日无|缺少|无适用|无图值/.test(row);
    if (claimsValue && !hasValue) fail(`row claims 观测/估算 but has no finite number+unit: ${row}`);
    if (hasValue && !claimsValue) fail(`row shows a number+unit but no status keyword: ${row}`);
    if (!claimsValue && !hasReason) fail(`readout row lacks a value or an explicit missing state: ${row}`);
  }
  await page.keyboard.press('Escape');
  await waitFor(sel => !document.querySelector(sel), MARKET + ' .bo-price-readout', 'Esc must clear the price readout');

  // -- 7. a lock on an issuer whose bonds all leave the basket must not dim anything,
  //        and re-adding the issuer must not resurrect the stale lock.
  const lockHeading = page.locator(cardsSelector).first().locator('.bo-legend-heading');
  await lockHeading.focus();
  await page.keyboard.press('Enter'); // lock the first issuer
  await page.mouse.move(8, 320); // pointer away: only the lock can keep the others dimmed
  await waitFor(([cardsSelector]) => {
    const cards = [...document.querySelectorAll(cardsSelector)];
    return cards.length && !cards[0].classList.contains('bo-dim') && cards.slice(1).every(c => c.classList.contains('bo-dim'));
  }, [cardsSelector], 'scenario 7: Enter must lock the first issuer before it loses its bonds');
  const removedIds = await page.evaluate(
    sel => [...document.querySelectorAll(sel + ' [data-legend-id]')].map(r => r.getAttribute('data-legend-id')),
    MARKET + ' .bo-legend > section:first-of-type');
  if (!removedIds.length) fail('scenario 7: first issuer card has no bond rows to remove');
  await page.click('[data-nav="topics"] a[data-route="config"]');
  for (const id of removedIds) {
    await page.locator(`[data-page="config"] [data-picker-id="${id}"] input[type="checkbox"]`).check();
    await page.locator('[data-page="config"] [data-picker-embedded] button', {hasText: '移出'}).click();
  }
  await page.click('[data-nav="topics"] a[data-route="market"]');
  await waitCount(MARKET + ' [data-legend-id]', 6 - removedIds.length, 'scenario 7: legend after removing the locked issuer');
  const noDim = ([cardsSelector, groupsSelector]) => {
    const cards = [...document.querySelectorAll(cardsSelector)];
    const groups = [...document.querySelectorAll(groupsSelector)];
    return cards.length > 0 && cards.every(c => !c.classList.contains('bo-dim'))
      && groups.every(g => !g.classList.contains('bo-dim'));
  };
  await waitFor(noDim, [cardsSelector, MARKET + ' svg[data-observatory-plot="market"] g[data-issuer]'],
    'scenario 7: removing every visible bond of the locked issuer must clear all dimming');
  // restore the basket; the pruned lock must not resurrect
  await page.click('[data-nav="topics"] a[data-route="config"]');
  for (const id of removedIds) {
    await page.locator(`[data-page="config"] [data-picker-id="${id}"] input[type="checkbox"]`).check();
    await page.locator('[data-page="config"] [data-picker-embedded] button', {hasText: '移入'}).click();
  }
  await waitCount(MARKET + ' [data-legend-id]', 6, 'scenario 7: legend restored');
  await page.click('[data-nav="topics"] a[data-route="market"]');
  await waitFor(noDim, [cardsSelector, MARKET + ' svg[data-observatory-plot="market"] g[data-issuer]'],
    'scenario 7: re-adding the issuer must not resurrect the stale lock');
  await page.mouse.move(8, 320);

  // -- layout: issuer cards wrap naturally, one row per bond inside each card.
  const layout = await page.evaluate(cardsSelector => {
    const legend = document.querySelector('[data-page="market"] .bo-legend');
    const cards = [...legend.querySelectorAll(':scope > section')];
    return {
      flexWrap: getComputedStyle(legend).flexWrap,
      cards: cards.length,
      oneLineRows: cards.every(c => [...c.querySelectorAll('[data-legend-id]')]
        .every(r => r.getBoundingClientRect().height < 32)),
    };
  }, cardsSelector);
  if (layout.flexWrap !== 'wrap') fail(`legend container must auto-wrap cards, got flexWrap=${layout.flexWrap}`);
  if (!layout.oneLineRows) fail('each bond must render as one row inside its issuer card (no wrapped rows)');

  if (errors.length) fail(`runtime errors on Chromium:\n${errors.join('\n')}`);
  return 'PASS v5-market';
}
