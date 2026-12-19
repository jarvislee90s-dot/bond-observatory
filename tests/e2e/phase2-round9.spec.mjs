import {test,expect} from '../../site/app/node_modules/@playwright/test/index.mjs';

async function openImport(page){
  await page.goto('/index.local.html');
  await page.locator('[data-nav-item="import"]').click();
  await expect(page.getByRole('heading',{name:'数据导入'})).toBeVisible();
}

test('R05: mixed SKIP reasons must not claim full coverage or start a plan',async({page})=>{
  const fakePlan={
    plan_id:'r9-skip-only',
    status:'COMPLETED',
    channel_mode:'DM_ONLY',
    backfill_wind_gaps:0,
    date_start:'2026-11-01',
    date_end:'2026-11-10',
    total_bonds:3,
    completed_bonds:3,
    failed_bonds:0,
    skipped_bonds:3,
    done_bonds:0,
    summary:{
      raw_inputs:3,confirmed_bonds:3,written_bonds:0,skipped_bonds:3,
      zero_write_bonds:0,failed_bonds:0,pending_bonds:0,excluded_inputs:0,duplicate_inputs:0,all_covered:true,
    },
    items:[
      {bond_code:'246472.SH',action_type:'SKIP',status:'SKIPPED',skip_reason:'未到上市日（2026-12-21）',error_message:null,checkpoint_json:'{}'},
      {bond_code:'246518.SH',action_type:'SKIP',status:'SKIPPED',skip_reason:'区间内已有完整数据',error_message:null,checkpoint_json:'{}'},
      {bond_code:'246519.SH',action_type:'SKIP',status:'SKIPPED',skip_reason:'区间内已有完整数据',error_message:null,checkpoint_json:'{}'},
    ],
  };
  await page.route('**/api/import/plans/active',route=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(null)}));
  await page.route('**/api/import/search/bonds',route=>route.fulfill({
    status:200,contentType:'application/json',
    body:JSON.stringify({
      matched:fakePlan.items.map((i,idx)=>({bond_code:i.bond_code,short_name:`券${idx}`,issuer:'建发',market:'SH',com_uni_code:1,bond_uni_code:idx+1})),
      ambiguous:[],unrecognized:[],bonds:[],selection_token:'tok-r05',
    }),
  }));
  await page.route('**/api/import/enrich',route=>route.fulfill({
    status:200,contentType:'application/json',
    body:JSON.stringify({bonds:fakePlan.items.map((i,idx)=>({bond_code:i.bond_code,short_name:`券${idx}`,issuer:'建发',market:'SH',issue_date:'2026-11-10'})),selection_token:'tok-r05-e'}),
  }));
  await page.route('**/api/import/estimate',route=>route.fulfill({
    status:200,contentType:'application/json',
    body:JSON.stringify({
      total_bonds:3,dm_missing_total:0,wind_missing_total:0,estimated_seconds:0,estimate_fingerprint:'fp-skip',
      counts:{FULL:0,INCREMENTAL:0,WIND_GAP_ONLY:0,SKIP:3},
      attempted_bonds:0,
      plans:fakePlan.items.map(i=>({bond_code:i.bond_code,action_type:'SKIP',skip_reason:i.skip_reason,target_start:null,target_end:null,dm_missing_dates:[],wind_ib_missing_dates:[],wind_out_missing_dates:[]})),
    }),
  }));
  const unexpectedPlans=[];
  page.on('request',req=>{if(req.method()==='POST'&&req.url().endsWith('/api/import/plans'))unexpectedPlans.push(req.url())});
  await page.route('**/api/import/plans/latest-result',route=>route.fulfill({json:{
    ...fakePlan,items:fakePlan.items.map(item=>({...item,skip_reason:'已有覆盖'})),
  }}));

  await openImport(page);
  await page.getByRole('button',{name:'查看最近一次采集结果'}).click();
  await expect(page.locator('[data-plan-summary]')).toContainText('无需新增写入（已覆盖 3 只）');
  await expect(page.locator('[data-plan-summary]')).not.toContainText('已完成 3');
  await page.getByRole('button',{name:'收起最近结果'}).click();
  await page.getByRole('button',{name:'批量粘贴'}).click();
  await page.getByLabel('批量粘贴债券').fill('246472.SH\n246518.SH\n246519.SH');
  await page.getByRole('button',{name:'解析'}).click();
  await page.getByRole('button',{name:'加入采集名单'}).click();
  await page.getByRole('button',{name:'下一步：设定周期'}).click();
  await page.getByRole('button',{name:'计算缺口并预估'}).click();
  await expect(page.getByRole('button',{name:'确认执行'})).toBeDisabled();
  await expect(page.locator('[data-all-skip]')).not.toContainText('数据已完整');
  await expect(page.locator('[data-import-estimate]')).toContainText('未到上市日（2026-12-21）');
  await expect(page.locator('[data-import-estimate]')).toContainText('区间内已有完整数据');
  await page.route('**/api/import/estimate',route=>route.fulfill({json:{
    total_bonds:3,attempted_bonds:0,counts:{FULL:0,INCREMENTAL:0,WIND_GAP_ONLY:0,SKIP:3},
    plans:fakePlan.items.map(i=>({...i,skip_reason:'已有覆盖',dm_missing_dates:[],wind_ib_missing_dates:[],wind_out_missing_dates:[]})),
  }}));
  await page.getByRole('button',{name:'返回配置'}).click();
  await page.getByRole('button',{name:'计算缺口并预估'}).click();
  await expect(page.locator('[data-all-skip]')).toContainText('数据已完整');
  await expect(page.getByRole('button',{name:'确认执行'})).toBeDisabled();
  expect(unexpectedPlans).toEqual([]);
});

test('R06 & R07 & R09: 5-input paste enriches disambiguated bond, records outcomes, and isolates 1 fail / 1 write',async({page})=>{
  let enrichPayload=null;
  let createPayload=null;
  const finalPlan={
    plan_id:'r9-mixed',
    status:'PAUSED_USER',
    channel_mode:'DM_WIND',
    backfill_wind_gaps:1,
    date_start:'2026-11-20',
    date_end:'2026-11-25',
    total_bonds:2,
    completed_bonds:1,
    failed_bonds:1,
    skipped_bonds:0,
    done_bonds:1,
    summary:{
      raw_inputs:5,confirmed_bonds:2,written_bonds:1,skipped_bonds:0,
      zero_write_bonds:0,failed_bonds:1,pending_bonds:0,excluded_inputs:2,duplicate_inputs:1,all_covered:false,
    },
    input_outcomes:[
      {raw_input:'246472.SH',decision:'confirmed',final_code:'246472.SH',reason:'精确匹配',entered_plan:true},
      {raw_input:'246472.SH(dup)',decision:'duplicate',final_code:'246472.SH',reason:'与已选券重复去重',entered_plan:false},
      {raw_input:'2680027',decision:'confirmed',final_code:'2680027.IB',reason:'歧义人工选定',entered_plan:true},
      {raw_input:'BAD_1',decision:'excluded',final_code:null,reason:'未识别已排除',entered_plan:false},
      {raw_input:'BAD_2',decision:'excluded',final_code:null,reason:'未识别已排除',entered_plan:false},
    ],
    items:[
      {bond_code:'246472.SH',action_type:'FULL',status:'DONE',written_rows:12,error_message:null,checkpoint_json:'{"written_rows":12}'},
      {bond_code:'2680027.IB',action_type:'FULL',status:'FAILED',error_message:'INCOMPLETE_DM_VALUATIONS_FOR_GAP',checkpoint_json:'{}'},
    ],
  };

  await page.route('**/api/import/plans/active',route=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(null)}));
  await page.route('**/api/import/search/bonds',route=>route.fulfill({
    status:200,contentType:'application/json',
    body:JSON.stringify({
      matched:[
        {input:'246472.SH',bond_code:'246472.SH',short_name:'24建发01',issuer:'建发',market:'SH',com_uni_code:1,bond_uni_code:11},
        {input:'246472.SH(dup)',bond_code:'246472.SH',short_name:'24建发01',issuer:'建发',market:'SH',com_uni_code:1,bond_uni_code:11},
      ],
      ambiguous:[{
        input:'2680027',
        candidates:[
          {bond_code:'2680027.IB',short_name:'26首发债02',issuer:'首开',market:'IB',com_uni_code:2,bond_uni_code:14},
          {bond_code:'2680027.SH',short_name:'26首发SH',issuer:'首开',market:'SH',com_uni_code:2,bond_uni_code:15},
        ],
      }],
      unrecognized:[{input:'BAD_1',reason:'未命中'},{input:'BAD_2',reason:'未命中'}],
      bonds:[],
      selection_token:'tok-r06',
    }),
  }));
  await page.route('**/api/import/enrich',async route=>{
    enrichPayload=route.request().postDataJSON();
    return route.fulfill({
      status:200,contentType:'application/json',
      body:JSON.stringify({
        bonds:enrichPayload.bonds.map(b=>({...b,list_date:'2026-11-20',maturity_date:'2029-11-20',fundamentals_status:'verified'})),
        selection_token:'tok-r06-enriched',
      }),
    });
  });
  await page.route('**/api/import/estimate',route=>route.fulfill({
    status:200,contentType:'application/json',
    body:JSON.stringify({
      total_bonds:2,dm_missing_total:4,wind_missing_total:2,estimated_seconds:20,estimate_fingerprint:'fp-r06',
      counts:{FULL:2,INCREMENTAL:0,WIND_GAP_ONLY:0,SKIP:0},
      attempted_bonds:2,
      plans:[
        {bond_code:'246472.SH',action_type:'FULL',target_start:'2026-11-20',target_end:'2026-11-25',dm_missing_dates:['2026-11-20'],wind_ib_missing_dates:[],wind_out_missing_dates:[]},
        {bond_code:'2680027.IB',action_type:'FULL',target_start:'2026-11-20',target_end:'2026-11-25',dm_missing_dates:['2026-11-20'],wind_ib_missing_dates:[],wind_out_missing_dates:[]},
      ],
    }),
  }));
  await page.route('**/api/import/plans',route=>{
    if(route.request().method()==='POST'){
      createPayload=route.request().postDataJSON();
      return route.fulfill({status:200,contentType:'application/json',body:JSON.stringify({...finalPlan,status:'DRAFT'})});
    }
    return route.continue();
  });
  await page.route('**/api/import/plans/r9-mixed/start',route=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(finalPlan)}));
  await page.route('**/api/import/plans/r9-mixed',route=>route.fulfill({status:200,contentType:'application/json',body:JSON.stringify(finalPlan)}));

  await openImport(page);
  await page.getByRole('button',{name:'批量粘贴'}).click();
  await page.getByLabel('批量粘贴债券').fill('246472.SH\n246472.SH(dup)\n2680027\nBAD_1\nBAD_2');
  await page.getByRole('button',{name:'解析'}).click();
  await page.getByRole('radio',{name:'选择 2680027.IB',exact:true}).check();
  const excl=page.getByRole('button',{name:'排除',exact:true});
  await excl.nth(0).click();
  await excl.nth(1).click();
  await page.getByRole('button',{name:'加入采集名单'}).click();

  expect(enrichPayload).not.toBeNull();
  expect(enrichPayload.bonds.map(b=>b.bond_code)).toEqual(['246472.SH','2680027.IB']);

  await page.getByRole('button',{name:'下一步：设定周期'}).click();
  await page.getByRole('button',{name:'计算缺口并预估'}).click();
  await page.getByRole('button',{name:'确认执行'}).click();
  await page.getByRole('button',{name:'确认并开始'}).click();

  expect(createPayload.input_outcomes).toHaveLength(5);
  await expect(page.locator('[data-plan-summary]')).toContainText('本次写入 1 只 · 失败 1 只');
  await expect(page.locator('[data-import-items]')).toContainText('已写入 12 行');
  await expect(page.locator('[data-input-outcomes]')).toContainText('共 5 条输入');
});
