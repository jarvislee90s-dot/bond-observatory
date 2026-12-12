import React,{useEffect,useState} from 'react';

export function tradeDetailRows(observations,members,start,end){
  const names=new Map(members.map(item=>[item.id,item.name]));
  return observations.filter(row=>row.kind==='trade'&&!row.summaryMetric&&names.has(row.id)&&row.date>=start&&row.date<=end).map(row=>({债券简称:names.get(row.id),债券代码:row.id,日期:row.date,成交时点:row.source?.时点||row.date,渠道:row.source?.渠道||row.source?.来源||row.basis,净价:row.price,收益率:row.yieldPct,口径:row.yieldBasis}));
}

export function TradeDetails({rows,onExport,total=rows.length,page=1,pageSize=100,onPageChange,loading=false,error=''}){
  const pages=Math.max(1,Math.ceil(total/pageSize));
  return <section aria-label="逐笔成交明细" data-detail-count={rows.length}>{loading&&<p role="status">逐笔成交加载中…</p>}{error&&<p role="alert" className="error">{error}</p>}<p>{total?`区间内逐笔成交 ${total.toLocaleString()} 笔，当前第 ${page} 页（每页 ${pageSize} 笔）。`:'当前范围无可用逐笔成交。'}</p>{rows.length>0&&<>{onExport&&<button className="btn" onClick={()=>onExport(rows)}>导出本页逐笔 CSV</button>}<div className="bo-detail-scroll"><table><thead><tr>{Object.keys(rows[0]).map(key=><th key={key}>{key}</th>)}</tr></thead><tbody>{rows.map((row,index)=><tr key={index}>{Object.entries(row).map(([key,value])=><td className={typeof value==='number'?'num':undefined} key={key}>{value??'—'}</td>)}</tr>)}</tbody></table></div>{onPageChange&&<div className="bo-controls"><button className="btn" disabled={page<=1} onClick={()=>onPageChange(page-1)}>上一页</button><span className="mono">{page} / {pages}</span><button className="btn" disabled={page>=pages} onClick={()=>onPageChange(page+1)}>下一页</button></div>}</>}</section>;
}

export function PaginatedTradeDetails({adapter,members,start,end,onExport}){
  const bonds=members.filter(item=>item.kind!=='curve');
  const [bondCode,setBondCode]=useState(bonds[0]?.id||''),[page,setPage]=useState(1),[result,setResult]=useState(null),[loading,setLoading]=useState(false),[error,setError]=useState('');
  const active=bonds.some(item=>item.id===bondCode)?bondCode:bonds[0]?.id||'';
  useEffect(()=>{setPage(1);setResult(null)},[active,start,end]);
  useEffect(()=>{if(!active)return;const controller=new AbortController();setLoading(true);setError('');adapter.getTradesPage({bondCode:active,start,end,page,pageSize:100,signal:controller.signal}).then(value=>{if(!controller.signal.aborted)setResult(value)}).catch(reason=>{if(!controller.signal.aborted)setError(reason.message||'逐笔读取失败')}).finally(()=>{if(!controller.signal.aborted)setLoading(false)});return()=>controller.abort()},[adapter,active,start,end,page]);
  const rows=result?tradeDetailRows(result.items,bonds,start,end):[];
  return <section><div className="bo-controls"><label>逐笔债券<select value={active} onChange={event=>setBondCode(event.target.value)}>{bonds.map(item=><option value={item.id} key={item.id}>{item.name} · {item.id}</option>)}</select></label></div><TradeDetails rows={rows} total={result?.total||0} page={page} pageSize={100} onPageChange={setPage} loading={loading} error={error} onExport={onExport}/></section>;
}
