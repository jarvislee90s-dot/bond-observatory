import React,{useState} from 'react';

export default function CoverageBanner({alerts}){
  const [explain,setExplain]=useState(false);
  const approx=alerts?.approxOutstanding||[],missing=alerts?.missingWindInterbank||[];
  if(!approx.length&&!missing.length)return null;
  return <aside className="status-banner warn" data-coverage-banner aria-label="数据口径提示"><div><strong>口径提示：</strong>{approx.map(item=><span key={`a-${item.bondCode}`}> <b className="mono">{item.bondCode}</b> 使用 DM 发行规模近似存量；</span>)}{missing.map(item=><span key={`m-${item.bondCode}`}> <b className="mono">{item.bondCode}</b> 缺失 Wind 银行间日量价 <b className="num">{item.missingDays}</b> 个交易日；</span>)} <button className="btn" onClick={()=>setExplain(true)}>口径说明</button></div>{explain&&<div className="modal-backdrop" onClick={event=>{if(event.target===event.currentTarget)setExplain(false)}}><section className="modal" role="dialog" aria-modal="true" aria-label="Wind 数据口径说明"><h2>Wind 数据三态</h2><p><b>OK</b>：已取得当日有效量价。</p><p><b>NO_TRADE</b>：已查询并确认当日无成交，数值留空，不属于缺数据，不触发告警。</p><p><b>未采集</b>：已有 Wind OK 覆盖的债券在 DM 估值日期缺少对应 Wind 行，才计入缺失区间。</p><p>DM 发行规模近似存量与 Wind 精确存量分开标记，不互相冒充。</p><button className="btn" onClick={()=>setExplain(false)}>关闭</button></section></div>}</aside>;
}
