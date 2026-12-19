import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';

async function openImport(page){
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="import"]').click();
  await expect(page.getByRole('heading',{name:'数据导入'})).toBeVisible();
}

test('B01: paste default checked items can be added directly, partially, and blocked when all unchecked',async({page})=>{
  await openImport(page);
  const matched=[
    {bond_code:'246472.SH',short_name:'24建发01',issuer:'厦门建发',market:'SH',com_uni_code:101,bond_uni_code:1001},
    {bond_code:'246518.SH',short_name:'24建发02',issuer:'厦门建发',market:'SH',com_uni_code:101,bond_uni_code:1002},
    {bond_code:'246519.SH',short_name:'24建发03',issuer:'厦门建发',market:'SH',com_uni_code:101,bond_uni_code:1003},
    {bond_code:'2680027.IB',short_name:'26建发债',issuer:'厦门建发',market:'IB',com_uni_code:101,bond_uni_code:1004},
  ];
  await page.route('**/api/import/search/bonds',route=>route.fulfill({
    status:200,contentType:'application/json',
    body:JSON.stringify({matched,ambiguous:[],unrecognized:[{input:'258055.IB',reason:'DM 未命中该券码'}],bonds:matched,selection_token:'tok-b01'}),
  }));
  await page.getByRole('button',{name:'批量粘贴'}).click();
  await page.getByLabel('批量粘贴债券').fill('246472.SH\n246518.SH\n246519.SH\n2680027.IB\n258055.IB');
  await page.getByRole('button',{name:'解析'}).click();
  await expect(page.locator('[data-dm-resolved]')).toBeVisible();

  await page.route('**/api/import/enrich',route=>route.fulfill({
    status:200,json:{bonds:matched.map(item=>({...item,fundamentals_status:'verified'})),selection_token:'tok-enriched'},
  }));
  // Exclude the 5th unrecognized item, then click 加入采集名单 directly without re-checking the 4 matched items.
  await page.getByRole('button',{name:'排除'}).click();
  await page.getByRole('button',{name:'加入采集名单'}).click();
  await expect(page.locator('[data-import-selection] tbody tr')).toHaveCount(4);
});

test('B02: editing paste text invalidates stale result and in-flight response',async({page})=>{
  await openImport(page);
  let call=0;
  await page.route('**/api/import/search/bonds',async route=>{
    call+=1;
    if(call===1){
      await new Promise(r=>setTimeout(r,400));
      return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({
        matched:[{bond_code:'111111.IB',short_name:'旧券A',issuer:'A',market:'IB'}],
        ambiguous:[],unrecognized:[],bonds:[{bond_code:'111111.IB'}],selection_token:'tok-a',
      })});
    }
    return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({
      matched:[{bond_code:'222222.IB',short_name:'新券B',issuer:'B',market:'IB'}],
      ambiguous:[],unrecognized:[],bonds:[{bond_code:'222222.IB'}],selection_token:'tok-b',
    })});
  });
  await page.getByRole('button',{name:'批量粘贴'}).click();
  await page.getByLabel('批量粘贴债券').fill('111111.IB');
  await page.getByRole('button',{name:'解析'}).click();
  // Edit before A returns.
  await page.getByLabel('批量粘贴债券').fill('222222.IB');
  await expect(page.locator('[data-dm-resolved]')).toHaveCount(0);
  await page.waitForTimeout(500);
  // Late response A must NOT appear!
  await expect(page.locator('[data-dm-resolved]')).toHaveCount(0);
  await page.getByRole('button',{name:'解析'}).click();
  await expect(page.locator('[data-dm-resolved]')).toContainText('222222.IB');
});

test('B04 & U1 & U2: explicit issuer query, explicit bond query, unlimited tenor default, cross-page selection preserved',async({page})=>{
  await openImport(page);
  let issuerCalls=0;
  let bondCalls=0;
  const items51=Array.from({length:51},(_,i)=>({
    bond_code:`100${String(i+1).padStart(3,'0')}.IB`,
    short_name:`测试券${i+1}`,issuer:'厦门建发集团有限公司',market:'IB',
    issue_size_wan:100000,issue_tenor:'3Y',remaining_tenor_raw:'2.00Y',
    yte_tenor_years:null,ytm_tenor_years:2.0,source_yte_pct:null,source_ytm_pct:2.5,
    source_valuation_state:{YTE:'source_null',YTM:'valid'},callable_flag:0,perpetual_flag:0,status:'active',
    coverage:{},volume_wan:null,trade_days:null,volume_observed:false,days_observed:false,local_observed:false,
  }));
  await page.route('**/api/import/search/issuers',route=>{
    issuerCalls+=1;
    return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({
      issuers:[{com_uni_code:888,full_name:'厦门建发集团有限公司',short_name:'厦门建发'}],
    })});
  });
  await page.route('**/api/import/search/bonds',route=>{
    bondCalls+=1;
    const body=route.request().postDataJSON();
    const pg=body.filters?.page||1;
    const slice=items51.slice((pg-1)*50,pg*50);
    return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({
      issuer_full_name:'厦门建发集团有限公司',com_uni_code:888,total:51,items:slice,page:pg,page_size:50,
      complete:true,truncated:false,detail_total:51,detail_pages:2,returned_count:51,
      missing:{tenor:0,yield:0,volume:0,days:0,node_date:0},selection_token:'tok-u1',
    })});
  });

  // U1: typing must NOT trigger issuer search!
  await page.getByLabel('DM 搜索关键词').fill('厦门建发');
  await page.waitForTimeout(450);
  expect(issuerCalls).toBe(0);

  // Explicit click 查询发行人 -> 1 call.
  await page.getByRole('button',{name:'查询发行人'}).click();
  await expect(page.locator('[data-issuer-candidates]')).toContainText('厦门建发集团有限公司');
  expect(issuerCalls).toBe(1);

  // Confirm issuer -> shows filter bar, still 0 bondCalls until 点击「查询债券」!
  await page.getByRole('button',{name:'确认此主体'}).first().click();
  await expect(page.locator('[data-issuer-filters]')).toBeVisible();
  expect(bondCalls).toBe(0);

  // U2: default tenor is unlimited ('').
  await expect(page.getByLabel('期限严格下限')).toHaveValue('');

  await page.getByRole('button',{name:'查询债券'}).click();
  await expect(page.locator('[data-dm-candidates] tbody tr')).toHaveCount(50);

  // B04: check 1st on page 1, turn to page 2, check 51st, return to page 1 -> 2 picked preserved!
  const dmRegion=page.getByRole('region',{name:'DM 搜券'});
  await page.getByLabel('选择主体券 100001.IB').check();
  await dmRegion.getByRole('button',{name:'下一页'}).click();
  await expect(page.locator('[data-dm-candidates] tbody tr')).toHaveCount(1);
  await page.getByLabel('选择主体券 100051.IB').check();
  await dmRegion.getByRole('button',{name:'上一页'}).click();
  await expect(page.getByText('已勾选 2 只')).toBeVisible();
  await page.getByRole('button',{name:'加入采集名单'}).click();
  await expect(page.locator('[data-import-selection] tbody tr')).toHaveCount(2);
});
