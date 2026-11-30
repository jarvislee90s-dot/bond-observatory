// Task 5 browser acceptance: 量尺同日核对表 (ruler same-day evidence table + BP/元 diff units).
// Run against the built candidate served at http://127.0.0.1:8788/ :
//   playwright-cli -s=bond-v5-review run-code --filename tests/browser/v5-ruler.js
// The file must evaluate to a single async page => { ... } expression.
async page => {
  const BASE = 'http://127.0.0.1:8788/';
  const MARKET = '[data-page="market"]';
  const SETTINGS = MARKET + ' .bo-settings:has(h3:text-is("行情设置"))';
  const metricSelect = SETTINGS + ' label:has-text("指标") select';
  const RULER = MARKET + ' .bo-ruler';
  const rulerToggle = RULER + ' label:has-text("同日双序列量尺") input[type="checkbox"]';
  const rulerDateInput = RULER + ' label:has-text("比较日") input[type="date"]';
  const AUDIT = RULER + ' table.bo-audit';
  const AUDIT_ROWS = AUDIT + ' tbody tr';
  const legSelect = n => RULER + ` label:has-text("序列 ${n}") select`;
  const errors = [];
  page.on('console', message => {
    if (message.type() === 'error' && !message.text().includes('Failed to load resource')) errors.push('console.error: ' + message.text());
  });
  page.on('pageerror', err => errors.push('pageerror: ' + err.message));

  const fail = message => { throw new Error('v5-ruler: ' + message); };
  const waitFor = (fn, arg, step) => page.waitForFunction(fn, arg, {timeout: 15000})
    .catch(() => fail(step));
  const waitCount = async (selector, expected, step) => {
    const deadline = Date.now() + 15000;
    for (;;) {
      if (await page.locator(selector).count() === expected) return;
      if (Date.now() > deadline) fail(`${step}: expected ${expected} of ${selector}, found ${await page.locator(selector).count()}`);
      await page.waitForTimeout(200);
    }
  };
  // Audit table cells in column order: 债券 期限 口径 笔数 成交 估值 基准 状态.
  const auditRowFor = async (bond, basis) => {
    const rows = await page.locator(AUDIT_ROWS).all();
    for (const row of rows) {
      const cells = await row.locator('td').allTextContents();
      if (cells[0] && cells[0].includes(bond) && (basis == null || (cells[2] || '').trim() === basis)) return cells;
    }
    return null;
  };
  const waitAuditRow = async (bond, basis, step) => {
    const deadline = Date.now() + 15000;
    for (;;) {
      const cells = await auditRowFor(bond, basis);
      if (cells) return cells;
      if (Date.now() > deadline) {
        const all = await page.locator(AUDIT_ROWS).allTextContents();
        fail(`${step}: no audit row for ${bond}${basis ? ' 口径 ' + basis : ''}; rows: ${JSON.stringify(all)}`);
      }
      await page.waitForTimeout(200);
    }
  };
  const expectCell = async (bond, basis, index, checker, step) => {
    const cells = await waitAuditRow(bond, basis, step);
    const value = (cells[index] || '').trim();
    const ok = typeof checker === 'string' ? value === checker : checker.test ? checker.test(value) : checker(value);
    if (!ok) fail(`${step}: cell ${index} of ${bond}${basis ? ' 口径 ' + basis : ''} should match ${typeof checker === 'string' ? checker : checker.source || checker.name}, got "${value}" (row: ${cells.join(' | ')})`);
    return cells;
  };
  const optionValues = async selector => (await page.locator(selector + ' option').evaluateAll(os => os.map(o => ({v: o.value, t: o.textContent}))))
    .filter(o => o.v && !o.t.includes('未显示')).map(o => o.v);
  // waitForFunction predicates run IN THE PAGE: they must be plain functions over their args,
  // so the caption/date waits poll through a page-side query instead of a Playwright locator.
  const waitCaption = async wanted => {
    const read = ([sel, d]) => {
      const c = document.querySelector(sel + ' caption');
      return !!c && c.textContent.includes(d);
    };
    await page.waitForFunction(read, [AUDIT, wanted], {timeout: 15000}).catch(async () => {
      const actual = await page.evaluate(sel => {
        const c = document.querySelector(sel + ' caption');
        return c ? c.textContent : '(no caption)';
      }, AUDIT);
      fail(`audit caption must show the ruler date ${wanted}, got "${actual}"`);
    });
  };
  const bindLeg = async (n, prefix, step) => {
    const values = await optionValues(legSelect(n));
    const match = values.filter(v => v.startsWith(prefix));
    if (!match.length) fail(`${step}: no series option starting with ${prefix}; options: ${values.join(', ')}`);
    await page.locator(legSelect(n)).selectOption(match[0]);
    return match[0];
  };
  // Parse "序列 1 减序列 2 · <delta> <unit>" and the two leg readings, then verify the arithmetic.
  const readLeg = async n => {
    const text = (await page.locator(legSelect(n)).locator('xpath=following-sibling::span[1]').textContent()).trim();
    const match = text.match(/(-?\d+(?:\.\d+)?)\s*(%|元|BP)/);
    if (!match) fail(`leg ${n} reading shows no finite value+unit, got "${text}"`);
    return {value: Number(match[1]), unit: match[2]};
  };
  const checkDelta = async (unit, step) => {
    const a = await readLeg(1), b = await readLeg(2);
    const out = (await page.locator(RULER + ' output').textContent()).trim();
    const match = out.match(/(-?\d+(?:\.\d+)?)\s*(%|元|BP)/);
    if (!match) fail(`${step}: diff output shows no finite value+unit, got "${out}"`);
    const delta = Number(match[1]), shown = match[2];
    if (shown !== unit) fail(`${step}: diff unit should be ${unit}, got ${shown} (${out})`);
    const expected = (a.value - b.value) * (unit === 'BP' ? 100 : 1);
    if (Math.abs(delta - expected) > 0.011) fail(`${step}: diff ${delta} should equal A−B in ${unit} (A=${a.value}${a.unit}, B=${b.value}${b.unit} → ${expected.toFixed(4)}), output "${out}"`);
    return {a, b, delta, out};
  };

  await page.goto(BASE);
  // Readiness gate: split snapshot + React mount need a beat before nav is interactive.
  await waitFor(() => {
    const nav = document.querySelector('[data-nav="topics"]');
    return !!nav && nav.querySelectorAll('a[data-route]').length === 3;
  }, undefined, 'topic nav with three tabs did not render after load');
  await page.click('[data-nav="topics"] a[data-route="market"]');
  await waitFor(sel => document.querySelectorAll(sel + ' [data-legend-id]').length === 6
    && document.querySelectorAll(sel + ' [data-price-mark]').length > 50,
  MARKET, 'market pane did not load legend rows and price marks');

  // -- 1. opening the ruler raises the same-day audit table bound to the ruler date.
  await page.locator(rulerToggle).check();
  await waitCount(AUDIT, 1, 'opening the ruler must render the same-day audit table');
  const headers = (await page.locator(AUDIT + ' thead th').allTextContents()).map(t => t.trim());
  for (const needed of ['债券', '期限', '口径', '笔数', '成交', '估值', '基准', '状态']) {
    if (!headers.some(h => h.includes(needed))) fail(`audit table header must include ${needed}; headers: ${headers.join(' | ')}`);
  }
  const defaultDate = await page.locator(rulerDateInput).inputValue();
  await waitCaption(defaultDate);

  // -- 2. changing the ruler date moves every dated cell: 2025-04-22 has 珠华01 trade+valuation evidence.
  await page.locator(rulerDateInput).fill('2025-04-22');
  await waitCaption('2025-04-22');
  await expectCell('23珠华01', 'YTE', 2, 'YTE', 'yield rows carry the yield basis');
  await expectCell('23珠华01', 'YTE', 3, '1', '23珠华01 has exactly 1 逐笔 trade on 2025-04-22');
  await expectCell('23珠华01', 'YTE', 4, v => v.includes('2.2865') && v.includes('%'), 'trade cell shows the same-day median 2.2865 %');
  await expectCell('23珠华01', 'YTE', 5, v => v.includes('2.3408') && v.includes('%'), 'valuation cell shows 2.3408 %');
  await expectCell('23珠华01', 'YTE', 6, v => /\d+(?:\.\d+)?\s*%/.test(v), 'benchmark cell shows a same-day reference %');
  await expectCell('23珠华01', 'YTE', 7, v => v.includes('观测'), 'status marks 观测 on a fully evidenced day');
  // 24珠华01 has only an independent valuation that day: 笔数 0, 成交 缺失, 估值 present.
  await expectCell('24珠华01', 'YTE', 3, '0', '24珠华01 has no 逐笔 trade on 2025-04-22');
  await expectCell('24珠华01', 'YTE', 4, v => v.includes('缺失'), 'missing trade cell states 缺失 explicitly');
  await expectCell('24珠华01', 'YTE', 5, v => v.includes('2.4994') && v.includes('%'), '24珠华01 valuation 2.4994 % still listed');

  // -- 3. an empty day (2025-05-01 holiday: no trades, no valuations, no curve nodes) shows explicit
  //        缺失 markers, never fabricated numbers.
  await page.locator(rulerDateInput).fill('2025-05-01');
  await waitCaption('2025-05-01');
  await expectCell('23珠华01', 'YTE', 3, '0', 'empty day trade count is 0');
  await expectCell('23珠华01', 'YTE', 4, v => v.includes('缺失'), 'empty day trade is 缺失');
  await expectCell('23珠华01', 'YTE', 5, v => v.includes('缺失'), 'empty day valuation is 缺失');
  await expectCell('23珠华01', 'YTE', 6, v => v.includes('缺失') || v.includes('—'), 'empty day benchmark is 缺失, not a fabricated number');
  await expectCell('23珠华01', 'YTE', 7, v => v.includes('缺失'), 'empty day status marks 缺失');

  // -- 4. same bond on both legs with different sources: yield metric diff reads in BP and equals A−B ×100.
  await page.locator(rulerDateInput).fill('2025-04-22');
  await waitCaption('2025-04-22');
  await bindLeg(1, '148438.SZ|trade|', 'bind leg 1 to the 23珠华01 trade series');
  await bindLeg(2, '148438.SZ|valuation|', 'bind leg 2 to the 23珠华01 valuation series');
  const yieldDelta = await checkDelta('BP', 'yield metric diff must display in BP');
  if (!(yieldDelta.delta < 0)) fail(`expected trade below valuation on 2025-04-22 (negative BP diff), got ${yieldDelta.out}`);

  // -- 5. switching to 净价 re-reads the same evidence in 元 while KEEPING the known YTE basis
  //        (price mode no longer collapses bases to 待核), and the legs must be rebound to the
  //        net-price series.
  await page.locator(metricSelect).selectOption('price');
  await waitCaption('2025-04-22');
  await expectCell('23珠华01', 'YTE', 2, 'YTE', 'price metric rows keep the known YTE basis');
  await expectCell('23珠华01', 'YTE', 4, v => v.includes('101.542') && v.includes('元'), 'price trade cell shows 101.542 元');
  await expectCell('23珠华01', 'YTE', 5, v => v.includes('101.4794') && v.includes('元'), 'price valuation cell shows 101.4794 元');
  await bindLeg(1, '148438.SZ|trade|', 'rebind leg 1 to the net-price trade series');
  await bindLeg(2, '148438.SZ|valuation|', 'rebind leg 2 to the net-price valuation series');
  await checkDelta('元', 'net-price metric diff must display in 元');
  await page.locator(metricSelect).selectOption('yield');
  await expectCell('23珠华01', 'YTE', 7, v => v.includes('观测'), 'restoring the yield metric restores the YTE audit row');

  // -- 6. switching the persistent 共同基准 to a not-yet-loaded family (yield metric) must NEVER
  //        read in-flight as 同日基准缺失. Determinism: the AA- curve shard requests are HELD via
  //        page.route, so the quiet swap cannot complete mid-assertion — the benchmark cell must
  //        show 基准加载中 while 成交/估值 evidence stays, and after release the exact AA-
  //        referenceYield at the traded tenor (1Y=2.6204, 2Y=2.721, tenor 1.34 → 2.6546 %).
  const benchSelect = SETTINGS + ' select[aria-label="共同基准"]';
  const AA_MINUS_SHARDS = '**/data/curve-f46814c55293f9-*.json'; // 中债中短期票据收益率曲线(AA-) shards
  // EXACT manifest family name — a loose 'AA-' match could pick 中债城投债收益率曲线(AA-).
  const familyValues = await page.locator(benchSelect + ' option').evaluateAll(os => os.map(o => o.value));
  const currentFamily = await page.locator(benchSelect).inputValue();
  const nextFamily = familyValues.find(f => f === '中债中短期票据收益率曲线(AA-)');
  if (!nextFamily) fail('expected the exact 中债中短期票据收益率曲线(AA-) option as the not-yet-loaded switch target');
  // Exact AA- referenceYield at the traded tenor 1.34Y: 2.6204 + (2.721-2.6204)*(1.34-1)/(2-1).
  const expectedBenchmark = 2.6204 + (2.721 - 2.6204) * (1.34 - 1) / (2 - 1);
  const heldRoutes = [];
  let holdBarrier = true;
  // Idempotent cleanup: releases every held request, then drops the route. Runs on the success
  // path (before the post-release assertions continue) AND in finally, so an assertion failure or
  // timeout can never leave held requests or a registered route behind; the original assertion
  // error propagates unchanged.
  const releaseBarrier = async () => {
    holdBarrier = false;
    for (const route of heldRoutes.splice(0)) await route.continue().catch(() => {});
    await page.unroute(AA_MINUS_SHARDS).catch(() => {});
  };
  await page.route(AA_MINUS_SHARDS, async route => {
    if (holdBarrier) { heldRoutes.push(route); return; } // keep the request pending until released
    await route.continue();
  });
  // BARRIER ENGAGEMENT: an in-flight assertion is only deterministic once a request has actually
  // been intercepted and held — poll for that signal (node-side) before asserting.
  const waitBarrierEngaged = async step => {
    const deadline = Date.now() + 15000;
    for (;;) {
      if (heldRoutes.length > 0) return;
      if (Date.now() > deadline) fail(`${step}`);
      await page.waitForTimeout(100);
    }
  };
  try {
    const auditCellOf = async (bond, basis, index) => (await waitAuditRow(bond, basis, 'family switch: audit row'))[index].trim();
    const benchBefore = await auditCellOf('23珠华01', 'YTE', 6);
    if (!/\d/.test(benchBefore)) fail(`expected a numeric benchmark before the family switch, got "${benchBefore}"`);
    await page.locator(benchSelect).selectOption(nextFamily);
    await waitBarrierEngaged('family swap must engage the request barrier (no intercepted AA- request)');
    await waitFor(([sel]) => {
      const row = [...document.querySelectorAll(sel + ' tbody tr')]
        .find(r => r.children[0]?.textContent.includes('23珠华01') && (r.children[2]?.textContent || '').trim() === 'YTE');
      return !!row && (row.children[6]?.textContent || '').includes('加载');
    }, [AUDIT], 'held family swap must deterministically show 基准加载中 on the benchmark cell');
    const inFlight = await auditCellOf('23珠华01', 'YTE', 6);
    if (inFlight.includes('缺失')) fail(`family swap in flight must not show 缺失 on the benchmark cell, got "${inFlight}"`);
    await expectCell('23珠华01', 'YTE', 4, v => v.includes('2.2865') && v.includes('%'), 'trade evidence retained during the family flight');
    await expectCell('23珠华01', 'YTE', 5, v => v.includes('2.3408') && v.includes('%'), 'valuation evidence retained during the family flight');
    await expectCell('23珠华01', 'YTE', 7, v => v.includes('观测') && !v.includes('缺失'), 'status stays 观测 (no missing reason) during the family flight');

    // -- 7. flipping the metric to spread MID-FLIGHT must switch atomically: the served data still
    //        belongs to the old family, so the view shows the full loading skeleton — never spread
    //        values computed against the wrong family's nodes (which would read all-missing).
    await page.locator(metricSelect).selectOption('spread');
    await waitCount(MARKET + ' .component-skeleton', 1, 'spread mid-flight must show the loading skeleton');
    await waitCount(AUDIT, 0, 'no half-computed audit table while the spread flight resolves');
    await releaseBarrier();
    await waitFor(sel => document.querySelectorAll(sel + ' .component-skeleton').length === 0
      && document.querySelectorAll(sel + ' [data-price-mark][data-value]').length > 50,
    MARKET, 'spread view did not return with marks after the family flight resolved');
    await expectCell('23珠华01', 'YTE', 7, v => v.includes('观测'), 'audit returns after the spread flight resolves');
    await expectCell('23珠华01', 'YTE', 6, v => {
      const n = Number.parseFloat(v);
      return Number.isFinite(n) && Math.abs(n - expectedBenchmark) < 0.0001;
    }, `benchmark must equal the AA- referenceYield ${expectedBenchmark.toFixed(4)} % (pre-switch was ${benchBefore})`);
    await expectCell('23珠华01', 'YTE', 4, v => v.includes('BP'), 'spread metric reads the trade evidence in BP');
    // tidy end state: back to the default family (spread mode reloads atomically via the skeleton)
    await page.locator(benchSelect).selectOption(currentFamily);
    await waitFor(([sel]) => {
      const row = [...document.querySelectorAll(sel + ' tbody tr')]
        .find(r => r.children[0]?.textContent.includes('23珠华01') && (r.children[2]?.textContent || '').trim() === 'YTE');
      return !!row && /\d+(?:\.\d+)?\s*%/.test((row.children[6]?.textContent || '').trim());
    }, [AUDIT], 'benchmark did not return to a numeric % after restoring the family');
  } finally {
    await releaseBarrier();
  }

  // -- 8. a FAILED family reload must be recoverable in place: abort the AA- shard requests once,
  //        observe the error state (chart subtree incl. the family select replaced, retry
  //        affordance present via DataComponent onRetry), then click retry with the route released
  //        → data returns and the audit benchmark cell shows the AA- referenceYield again.
  await page.locator(metricSelect).selectOption('yield');
  await expectCell('23珠华01', 'YTE', 7, v => v.includes('观测'), 'yield restored before the failure scenario');
  let abortBarrier = true;
  let abortedRequests = 0;
  await page.route(AA_MINUS_SHARDS, async route => {
    if (abortBarrier) { abortedRequests++; await route.abort(); return; }
    await route.continue();
  });
  try {
    await page.locator(benchSelect).selectOption(nextFamily);
    const deadline = Date.now() + 15000;
    for (;;) {
      if (abortedRequests > 0) break;
      if (Date.now() > deadline) fail('abort barrier never engaged (no intercepted AA- request)');
      await page.waitForTimeout(100);
    }
    // Error state: the chart subtree — audit table AND the family select with it — is replaced,
    // and the DataComponent retry affordance (wired via onRetry) is present.
    await waitCount(AUDIT, 0, 'failed reload must replace the subtree (audit table gone)');
    await waitCount(benchSelect, 0, 'failed reload must replace the subtree (family select gone)');
    await waitCount(MARKET + ' button:has-text("Try again")', 1, 'failed reload must offer the retry affordance');
    await page.unroute(AA_MINUS_SHARDS); // release: the retry request must succeed
    await page.locator(MARKET + ' button:has-text("Try again")').click();
    await waitFor(([sel, bond]) => {
      const row = [...document.querySelectorAll(sel + ' tbody tr')]
        .find(r => r.children[0]?.textContent.includes(bond) && (r.children[2]?.textContent || '').trim() === 'YTE');
      return !!row && /\d+(?:\.\d+)?\s*%/.test((row.children[6]?.textContent || '').trim());
    }, [AUDIT, '23珠华01'], 'retry did not bring the audit benchmark back');
    await expectCell('23珠华01', 'YTE', 6, v => {
      const n = Number.parseFloat(v);
      return Number.isFinite(n) && Math.abs(n - expectedBenchmark) < 0.0001;
    }, `benchmark after retry must equal the AA- referenceYield ${expectedBenchmark.toFixed(4)} %`);
  } finally {
    abortBarrier = false;
    await page.unroute(AA_MINUS_SHARDS).catch(() => {});
  }

  if (errors.length) fail(`runtime errors on Chromium:\n${errors.join('\n')}`);
  return 'PASS v5-ruler';
}
