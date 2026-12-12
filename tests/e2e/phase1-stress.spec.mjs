import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';
import {mkdirSync} from 'node:fs';
const screenshots=new URL('../../docs/superpowers/acceptance-screenshots/',import.meta.url).pathname;mkdirSync(screenshots,{recursive:true});

test('50k catalog keeps 50-row pages, virtual DOM, debounce and short main-thread tasks',async({page})=>{
  const bodies=[];page.on('request',request=>{if(request.url().includes('/basket/query'))bodies.push({body:request.postDataJSON(),time:Date.now()})});
  await page.goto('/index.local.html');await expect(page.locator('[data-member-id]')).toHaveCount(4);
  await expect(page.locator('[data-picker-viewport] [data-picker-id]')).toHaveCount(13);
  expect(bodies.every(entry=>entry.body.page_size===50)).toBeTruthy();
  await page.evaluate(()=>{
    window.__phase1LongTasks=[];
    window.__phase1Observer=new PerformanceObserver(list=>window.__phase1LongTasks.push(...list.getEntries().map(entry=>entry.duration)));
    window.__phase1Observer.observe({entryTypes:['longtask']});
  });
  const search=page.getByRole('searchbox',{name:'搜索债券'}),started=Date.now();
  const searched=page.waitForResponse(response=>response.url().includes('/basket/query')&&response.request().postDataJSON().search==='合成发行人0001');
  await search.fill('合成发行人0001');await searched;
  await expect(page.locator('[data-picker-id^="SYN-"]').first()).toBeVisible();
  const matching=bodies.find(entry=>entry.body.search==='合成发行人0001');
  expect(matching).toBeTruthy();expect(matching.time-started).toBeGreaterThanOrEqual(200);
  expect(await page.locator('[data-picker-viewport] [data-picker-id]').count()).toBeLessThanOrEqual(25);
  await search.fill('');await page.getByLabel('市场').selectOption('IB');
  await expect(page.locator('[data-picker-viewport] [data-picker-id]')).toHaveCount(13);
  await Promise.all([page.waitForResponse(response=>response.url().includes('/basket/query')&&response.request().postDataJSON().page===2),page.getByRole('button',{name:'下一页',exact:true}).click()]);
  await expect(page.getByText('第 2 /', {exact:false})).toBeVisible();
  expect(await page.locator('[data-picker-viewport] [data-picker-id]').count()).toBeLessThanOrEqual(25);
  const longTasks=await page.evaluate(()=>{window.__phase1Observer.disconnect();return window.__phase1LongTasks});
  expect(longTasks).toEqual([]);
  const domRows=await page.locator('[data-picker-viewport] [data-picker-id]').count();
  await page.screenshot({path:screenshots+'09-stress-50k-picker.png',animations:'disabled'});
  console.log('STRESS_BROWSER_EVIDENCE='+JSON.stringify({page:2,pageSize:50,domRows,longTasks,screenshot:'09-stress-50k-picker.png'}));
});
