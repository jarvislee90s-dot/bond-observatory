async page => {
  const assert=(ok,message)=>{if(!ok) throw new Error(message);};
  const measurements=[];
  const errors=[];
  const browser=page.context().browser();
  const url=port=>'http://127.0.0.1:'+port+'/';
  const go=(p,tab)=>p.locator('[data-route="'+tab+'"]').click();
  const market=p=>p.locator('[data-page="market"]');
  const chips=p=>p.locator('[data-page="chips"]');
  const records=(p,since=0)=>p.evaluate(t=>performance.getEntriesByType('resource')
    .filter(e=>e.startTime>=t&&e.name.includes('/data/')&&e.name.endsWith('.json'))
    .map(e=>({path:new URL(e.name).pathname,bytes:e.encodedBodySize})),since);
  const now=p=>p.evaluate(()=>performance.now());
  const form=(p,label)=>p.getByRole('form',{name:label,exact:true});
  async function setRange(p,label,start,end) {
    const control=form(p,label);
    await control.getByLabel(label+'开始日期',{exact:true}).fill(start);
    const input=control.getByLabel(label+'结束日期',{exact:true});
    await input.fill(end);
    await input.press('Enter');
  }
  async function fresh(port,count) {
    const ctx=await browser.newContext({viewport:{width:1440,height:1000}});
    const p=await ctx.newPage();
    p.on('pageerror',error=>errors.push(port+': '+error.message));
    const cdp=await ctx.newCDPSession(p);
    await cdp.send('Network.enable');
    await cdp.send('Network.setCacheDisabled',{cacheDisabled:true});
    await cdp.send('Network.emulateNetworkConditions',{offline:false,latency:25,downloadThroughput:1500000,uploadThroughput:750000});
    await p.goto(url(port),{waitUntil:'domcontentloaded'});
    await p.locator('[data-nav="topics"]').waitFor();
    const first=await p.evaluate(()=>({
      ms:performance.now(),
      entries:[performance.getEntriesByType('navigation')[0],...performance.getEntriesByType('resource')]
        .filter(e=>e.encodedBodySize).map(e=>({path:new URL(e.name).pathname,bytes:e.encodedBodySize})),
    }));
    assert((await records(p)).length===0,'public config fetched market data');
    if(count===1) {
      const right=p.locator('[data-picker-side="right"]');
      for(const input of await right.locator('[data-picker-id]:not([data-picker-id="149975.SZ"]) input').all()) await input.check();
      await p.getByRole('button',{name:'← 移出',exact:true}).click();
      await right.locator('[data-picker-id="149975.SZ"]').waitFor();
      assert(await right.locator('[data-picker-id]').count()===1,'single bond selection did not settle');
    }
    await setRange(p,'公共观察期','2025-02-01','2025-05-31');
    return {p,ctx,first};
  }
  async function openMarket(p) {
    const started=await now(p);
    await go(p,'market');
    await market(p).locator('[data-price-mark]').first().waitFor({timeout:60000});
    const end=await now(p);
    const resources=await records(p,started);
    return {ms:end-started, requests:resources.length,bytes:resources.reduce((n,r)=>n+r.bytes,0),resources};
  }
  const figures=p=>market(p).locator('[data-price-mark][data-date][data-value]').evaluateAll(els=>
    els.map(e=>[e.getAttribute('data-kind'),e.getAttribute('data-date'),Number(e.getAttribute('data-value'))])
      .sort((a,b)=>a[0].localeCompare(b[0])||a[1].localeCompare(b[1])||a[2]-b[2]));
  let expected;
  for(let run=0;run<3;run++) {
    for(const count of [1,6]) {
      for(const port of (run%2?[8796,8795]:[8795,8796])) {
        const {p,ctx,first}=await fresh(port,count);
        const result=await openMarket(p);
        const opt=port===8796;
        if(opt) {
          assert(result.resources.filter(e=>e.path.includes('-daily-')).length===count,'wrong daily file count');
          assert(!result.resources.some(e=>e.path.includes('-details-')),'first chart requested trades');
        }
        if(run===0&&count===1) {
          if(!opt) {
            await market(p).getByRole('button',{name:'中位数',exact:true}).click();
            expected=await figures(p);
            assert(expected.length>0,'missing baseline series');
          } else {
            const actual=await figures(p);
            assert(actual.length===expected.length&&actual.every((v,i)=>v[0]===expected[i][0]&&v[1]===expected[i][1]&&Math.abs(v[2]-expected[i][2])<1e-9),'daily and raw median points differ');
          }
        }
        measurements.push({run:run+1,count,port,initialMs:first.ms,initialRequests:first.entries.length,
          initialBytes:first.entries.reduce((n,r)=>n+r.bytes,0),marketMs:result.ms,requests:result.requests,bytes:result.bytes});
        await ctx.close();
      }
    }
  }
  {
    const {p,ctx}=await fresh(8796,1);
    await openMarket(p);
    let t=await now(p);
    await setRange(p,'行情观察期','2024-12-01','2025-02-28');
    await market(p).locator('[data-price-mark][data-date^="2024"]').first().waitFor();
    await market(p).locator('[data-price-mark][data-date^="2025"]').first().waitFor();
    assert((await records(p,t)).length===0,'cross-year date change fetched another file');
    await setRange(p,'行情观察期','2025-02-01','2025-05-31');
    await market(p).locator('[data-price-mark]').first().waitFor();
    t=await now(p);
    await market(p).getByRole('button',{name:'散点',exact:true}).click();
    await p.waitForFunction(()=>performance.getEntriesByType('resource').some(r=>r.name.includes('-details-')));
    await market(p).locator('[data-price-mark][data-kind="trade"], [data-dense-count]').first().waitFor();
    assert((await records(p,t)).filter(e=>e.path.includes('-details-')).length===1,'scatter did not fetch exactly one detail asset');
    await market(p).getByRole('button',{name:'箱线',exact:true}).click();
    await market(p).getByLabel('箱线周期',{exact:false}).waitFor();
    await market(p).getByRole('checkbox',{name:'同日双序列量尺'}).check();
    await p.waitForFunction(()=>performance.getEntriesByType('resource').some(r=>r.name.includes('/data/curve-')));
    await ctx.close();
  }
  for(const topic of ['details','chips','source']) {
    const {p,ctx}=await fresh(8796,1);
    if(topic!=='chips') await openMarket(p);
    const t=await now(p);
    if(topic==='details') {
      await market(p).getByRole('button',{name:'查看逐笔明细'}).click();
      await p.waitForFunction(()=>Number(document.querySelector('[data-detail-count]')?.dataset.detailCount)>0);
      await market(p).getByRole('button',{name:'导出逐笔 CSV'}).waitFor();
    } else if(topic==='chips') {
      await go(p,'chips');
      await chips(p).locator('[data-chip-price-date]').first().waitFor();
    } else {
      await market(p).getByRole('button',{name:'成交与估值走势 actions'}).click();
      await p.getByRole('menuitem',{name:'View data source'}).click();
      await p.getByRole('complementary',{name:'Data source for 成交与估值走势'}).waitFor();
    }
    assert((await records(p,t)).filter(e=>e.path.includes('-details-')).length===1,topic+' did not fetch one detail file');
    await ctx.close();
  }
  assert(errors.length===0,errors.join('\n'));
  return JSON.stringify({measurements,interactions:'daily parity, cross-year cache, scatter, box, ruler, details, chips, source inspector'});
}
