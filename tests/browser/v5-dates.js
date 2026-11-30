// Run against the rebuilt candidate on http://127.0.0.1:8788/.
async page => {
  const check=(condition,message)=>{if(!condition) throw new Error(message);};
  const errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  await page.goto('http://127.0.0.1:8788/');
  const go=topic=>page.locator(`[data-nav="topics"] [data-route="${topic}"]`).click();
  const range=label=>page.getByRole('form',{name:label,exact:true});
  const field=(label,edge)=>range(label).getByLabel(`${label}${edge}日期`,{exact:true});
  async function setRange(label,start,end) {
    await field(label,'开始').fill(start);
    await field(label,'结束').fill(end);
    await field(label,'结束').press('Enter');
  }
  const publicLabel='公共观察期', marketLabel='行情观察期', chipLabel='单券分析窗口';
  const market=page.locator('[data-page="market"]');
  const chips=page.locator('[data-page="chips"]');
  await range(publicLabel).waitFor();
  check(await field(publicLabel,'开始').inputValue()==='2019-01-01','public start must default to full coverage');
  check(await field(publicLabel,'结束').inputValue()==='2026-10-31','public end must default to full coverage');
  await go('market');
  await market.locator('svg[data-observatory-plot="market"]').waitFor({timeout:45000});
  check(await market.getAttribute('data-range-start')==='2019-01-01','market initially covers full history');
  await setRange(marketLabel,'20240301','2024-03-31');
  await market.locator('[data-price-mark][data-date^="2024-03"]').first().waitFor({timeout:45000});
  await field(marketLabel,'开始').fill('20240230');
  await field(marketLabel,'开始').press('Enter');
  await range(marketLabel).getByRole('alert').waitFor();
  check(await market.getAttribute('data-range-start')==='2024-03-01','invalid date must preserve the applied window');
  await go('config');
  await setRange(publicLabel,'2025-02-01','20250531');
  await go('chips');
  await chips.getByText(/可配对 346 个券日/).waitFor({timeout:45000});
  await setRange(chipLabel,'20240301','20240331');
  await chips.getByText(/已加载区间：2024-03-01 至 2024-03-31/).waitFor({timeout:45000});
  await chips.getByRole('img',{name:/Wind 日成交均价.*日成交面额/}).waitFor();
  await chips.getByRole('button',{name:'分组比较',exact:true}).click();
  await chips.getByRole('button',{name:'增加组',exact:true}).click();
  const second=chips.locator('[data-chip-group="2"]');
  await second.getByRole('checkbox',{name:/23珠华01/}).check();
  await setRange('组 1窗口','2024-03-01','2024-03-31');
  await setRange('组 2窗口','20250211','20250211');
  await second.getByText('2,000',{exact:true}).first().waitFor({timeout:45000});
  check(await field('组 1窗口','开始').inputValue()==='2024-03-01','group dates must remain independent');
  check(await field('组 2窗口','结束').inputValue()==='2025-02-11','compact group dates must be normalized');
  await go('market');
  check(await market.getAttribute('data-range-start')==='2024-03-01','market override must survive chip edits');
  await range(marketLabel).getByRole('button',{name:'用公共日期'}).click();
  check(await field(marketLabel,'开始').inputValue()==='2025-02-01','use public dates must restore inheritance');
  check(errors.length===0,errors.join('\n'));
  return 'PASS v5-dates';
}
