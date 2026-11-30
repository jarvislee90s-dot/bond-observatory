async page=>{
 await page.setViewportSize({width:1600,height:1000});
 const check=(v,m)=>{if(!v)throw Error(m)};
 const requests=[],errors=[];
 page.on('request',r=>requests.push(r.url()));
 page.on('pageerror',e=>errors.push(e.message));
 await page.goto('http://127.0.0.1:8797/');
 const cfg=page.locator('[data-page="config"]'), market=page.locator('[data-page="market"]');
 await cfg.getByRole('heading',{name:/候选池/}).waitFor();
 check(!requests.some(x=>x.includes('/data/')),'initial config fetched market');
 const picker=cfg.locator('[data-picker-side="left"]');
 const search=cfg.getByRole('searchbox',{name:'搜索'});
 await search.fill('102480879.IB');
 await picker.locator('[data-picker-id="102480879.IB"] input').check();
 await cfg.getByRole('button',{name:'移入 →',exact:true}).click();
 await cfg.locator('[data-picker-side="right"] [data-picker-id="102480879.IB"]').waitFor();
 await page.locator('[data-route="market"]').click();
 await market.locator('svg[data-observatory-plot="market"]').waitFor({timeout:50000});
 check(await market.getByRole('combobox',{name:'量能指标'}).inputValue()==='face','default volume metric');
 check(await market.getByLabel('分行').inputValue()==='issuer','default stacking');
 check(await market.getByLabel('面额单位').inputValue()==='万元','default unit');
 const cards=market.locator('.bo-volume-card');
 const headings=()=>market.locator('.bo-volume-heading strong').allTextContents();
 const order=await headings();
 const n=requests.length;
 await cards.first().getByRole('button',{name:/置底/}).click();
 check((await headings()).at(-1)===order[0],'issuer reorder failed');
 check(!requests.slice(n).some(x=>x.includes('/data/')),'reorder fetched');
 await market.getByLabel('面额单位').selectOption('亿元');
 check((await headings()).every(x=>x.endsWith('亿元')),'unit not synchronized');
 await market.getByRole('button',{name:'折叠量能'}).click();
 check(await cards.count()===0,'volume not collapsed');
 await market.getByRole('button',{name:'展开量能'}).click();
 check((await headings()).at(-1)?.endsWith('亿元'),'volume options lost');
 await market.getByRole('group',{name:'行情比较篮'}).getByRole('checkbox',{name:/149358\.SZ/}).uncheck();
 const comparison=market.getByRole('region',{name:'同日比较'});
 const at=requests.length;
 const title=comparison.getByRole('heading',{name:'同日比较',exact:true});
 await title.waitFor();
 check(await comparison.getByLabel('参考券 A').isVisible(),'comparison should be open by default');
 check(await comparison.getByRole('button',{name:'折叠同日比较'}).getAttribute('aria-expanded')==='true','default disclosure state');
 const settings=await market.evaluate(el=>[...el.querySelectorAll('.bo-settings')].map(node=>{
  const css=getComputedStyle(node);
  return [css.maxHeight,css.overflowY,node.scrollHeight-node.clientHeight];
 }));
 check(settings.every(([height,overflow,extra])=>height==='none'&&overflow==='visible'&&extra<=1),JSON.stringify(settings));
 const typography=await market.evaluate(el=>['.bo-compare-heading h3','.bo-volume-settings h3'].map(selector=>{
  const css=getComputedStyle(el.querySelector(selector));
  return [css.fontSize,css.fontWeight].join('/');
 }));
 check(typography[0]===typography[1],'comparison heading should match volume settings');
 await comparison.getByLabel('参考券 A').selectOption('149975.SZ');
 await comparison.getByRole('checkbox',{name:/H1万科02/}).check();
 await comparison.getByRole('checkbox',{name:/23珠华01/}).check();
 await comparison.getByLabel('比较日').fill('2025-05-07');
 await comparison.getByRole('button',{name:'应用比较日'}).click();
 await comparison.getByText(/参考券 22万科05 · 2025-05-07/).waitFor();
 const comparisons=comparison.locator('.bo-compare-result > table > tbody > tr');
 check(await comparisons.count()===2,'two comparisons not shown');
 await comparison.getByRole('button',{name:'折叠同日比较'}).click();
 check(!await comparison.getByLabel('参考券 A').isVisible(),'collapsed controls visible');
 check(!await comparison.locator('.bo-compare-result').isVisible(),'collapsed results visible');
 await comparison.getByRole('button',{name:'展开同日比较'}).click();
 check(await comparison.getByLabel('参考券 A').inputValue()==='149975.SZ','collapse lost reference bond');
 check(await comparisons.count()===2,'collapse lost checked comparison bonds');
 const layout=await market.evaluate(el=>{
  const bounds=selector=>el.querySelector(selector).getBoundingClientRect();
  const cards=bounds('.bo-volume-card'), readout=bounds('.bo-readout'), result=bounds('.bo-compare-result');
  const settings=bounds('.bo-compare-settings'), volumeSettings=bounds('.bo-volume-settings');
  return {
   aligned:[readout,result].every(rect=>Math.abs(cards.left-rect.left)<1&&Math.abs(cards.right-rect.right)<1),
   settingsAligned:Math.abs(settings.left-volumeSettings.left)<1&&Math.abs(settings.right-volumeSettings.right)<1,
   fits:[...el.querySelectorAll('.bo-compare-settings input,.bo-compare-settings select')].every(input=>input.getBoundingClientRect().right<=settings.right),
  };
 });
 check(layout.aligned&&layout.settingsAligned&&layout.fits,JSON.stringify(layout));
 await comparison.getByText('高级双序列比较',{exact:true}).click();
 check(await comparison.locator('.bo-compare-settings').getByLabel('序列 1').count()===1,'advanced settings outside left column');
 check(await comparison.locator('.bo-compare-result').getByRole('region',{name:'高级双序列结果'}).count()===1,'advanced result outside right card');
 check(!requests.slice(at).some(x=>x.includes('/data/curve-')),'comparison fetched a curve');
 const before=await comparisons.allTextContents();
 let releaseCurve;
 const gate=new Promise(resolve=>{releaseCurve=resolve});
 await page.route('**/data/curve-*.json',async route=>{await gate;await route.continue()});
 await market.getByRole('combobox',{name:'行情指标'}).selectOption('spread');
 check(JSON.stringify(before)===JSON.stringify(await comparisons.allTextContents()),'comparison unmounted during delayed spread request');
 releaseCurve();
 await market.locator('svg[data-observatory-plot="market"]').waitFor({timeout:50000});
 await market.getByRole('combobox',{name:'共同基准'}).selectOption({index:1});
 await market.locator('svg[data-observatory-plot="market"]').waitFor({timeout:50000});
 check(JSON.stringify(before)===JSON.stringify(await comparisons.allTextContents()),'comparison changed with spread family');
 await comparison.getByRole('checkbox',{name:/23珠华01/}).uncheck();
 await comparisons.first().waitFor();
 check(await comparisons.count()===1,'uncheck failed');
 await page.setViewportSize({width:430,height:900});
 check(await comparison.evaluate(el=>getComputedStyle(el).gridTemplateColumns.split(' ').length===1),'comparison grid does not wrap on narrow screen');
 check(!errors.length,errors.join('\n'));
 return 'PASS V2 sorting/volume/no-curve comparison/narrow layout';
}
