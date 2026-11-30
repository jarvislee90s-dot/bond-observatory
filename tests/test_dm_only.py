from workflow.dm_only import valuations


def test_values_preserve_option_types_and_sources():
    date='2026-11-11'
    rows=[{'valuationDate':date,'valuationType':1,'reliabilityType':0,'valuationYield':'4.1','valuationNetPrice':'99.1','remainingTenorYear':'3.2'},
          {'valuationDate':date,'valuationType':2,'reliabilityType':1,'valuationYield':'3.7','valuationNetPrice':'99.4','remainingTenorYear':'1.2'}]
    result=valuations('1.IB',{},rows,'data/imports/1.IB/d/evidence/v.json','hash')
    assert len(result)==1
    assert result[0]['basis']=='DM 中债独立估值'
    assert result[0]['price']==99.4 and result[0]['yieldPct']==3.7
    assert [item['yieldBasis'] for item in result[0]['yields']]==['YTM','YTE']
    assert result[0]['source']['row']==2


def test_identical_valuation_copies_and_perpetual_excludes_ytm():
    row={'valuationDate':'2026-11-11','valuationType':1,'reliabilityType':1,'valuationYield':'4.1','valuationNetPrice':'99.1','remainingTenorYear':'3.2'}
    result=valuations('1.IB',{},[row,row],'file','hash')
    assert len(result)==1 and result[0]['yieldPct']==4.1
    result=valuations('1.IB',{'perpetual':True},[row],'file','hash')
    assert result[0]['yields']==[] and 'yieldPct' not in result[0]


def test_recommended_valuation_mirror_does_not_replace_other_basis():
    row={'valuationDate':'2025-12-04','valuationType':2,'reliabilityType':1,
         'valuationYield':'2.3219','valuationNetPrice':'101.1147','remainingTenorYear':'1.0712'}
    ytm=dict(row,valuationType=1,reliabilityType=0,valuationYield='2.5477',
             valuationNetPrice='101.1152',remainingTenorYear='2.0712')
    result=valuations('102485596.IB',{},[row,ytm,dict(row,valuationType=1)],'file','hash')
    assert [(r['yieldBasis'],r['yieldPct']) for r in result[0]['yields']]==[('YTM',2.5477),('YTE',2.3219)]
