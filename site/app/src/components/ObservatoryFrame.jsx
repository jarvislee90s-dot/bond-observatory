import React from 'react';

export function ObservatoryFrame({loading,error,onRetry,onOpenSource,children,sourceStatus}){
  return <section className="bo-frame" aria-label="成交与估值走势"><div className="card-head"><button className="btn" type="button" onClick={onOpenSource} disabled={loading||!!error}>查看数据来源</button>{sourceStatus&&<span role="status">{sourceStatus}</span>}</div>{loading?<div className="empty-state" role="status">正在加载选中债券的走势与量能…</div>:error?<div className="empty-state" role="alert"><p>{error}</p><button className="btn" onClick={onRetry}>重试</button></div>:children}</section>;
}

export function SourceDrawer({open,rows=[],onClose}){
  if(!open)return null;
  const shown=rows.slice(0,200),fields=[...new Set(shown.flatMap(Object.keys))];
  return <div className="modal-backdrop" onClick={event=>{if(event.target===event.currentTarget)onClose()}}><section className="modal" role="dialog" aria-modal="true" aria-label="数据来源"><div className="card-head"><h2>数据来源 · {rows.length.toLocaleString()} 行</h2><button className="btn" onClick={onClose}>关闭</button></div>{rows.length>200&&p(rows.length)}<div className="table-scroll"><table><thead><tr>{fields.map(field=><th key={field}>{field}</th>)}</tr></thead><tbody>{shown.map((row,index)=><tr key={index}>{fields.map(field=><td key={field}>{typeof row[field]==='object'?JSON.stringify(row[field]):String(row[field]??'—')}</td>)}</tr>)}</tbody></table></div></section></div>;
}
function p(total){return <p className="sub">为保证浏览流畅，仅显示前 200 行；完整来源共 {total.toLocaleString()} 行。</p>}
