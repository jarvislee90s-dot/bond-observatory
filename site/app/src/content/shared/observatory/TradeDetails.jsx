import React from 'react';

export function tradeDetailRows(observations,members,start,end) {
  const names=new Map(members.map(item=>[item.id,item.name]));
  return observations.filter(row=>row.kind==='trade'&&!row.summaryMetric&&
    names.has(row.id)&&row.date>=start&&row.date<=end).map(row=>({
      债券简称:names.get(row.id),债券代码:row.id,日期:row.date,
      成交时点:row.source?.时点||row.date,渠道:row.source?.源||row.basis,
      净价:row.price,收益率:row.yieldPct,口径:row.yieldBasis
    }));
}

export function TradeDetails({rows,onExport}) {
  return <section aria-label="逐笔成交明细" data-detail-count={rows.length}>
    <p>{rows.length?`区间内逐笔成交 ${rows.length.toLocaleString()} 笔${rows.length>100?'，显示前 100 笔':''}。`:'当前范围无可用逐笔成交。'}</p>
    {rows.length>0&&<>{onExport&&<button type="button" onClick={()=>onExport(rows)}>导出逐笔 CSV</button>}
      <div className="bo-detail-scroll"><table><thead><tr>{Object.keys(rows[0]).map(key=><th key={key}>{key}</th>)}</tr></thead>
        <tbody>{rows.slice(0,100).map((row,i)=><tr key={i}>{Object.entries(row).map(([key,value])=><td key={key}>{value??'—'}</td>)}</tr>)}</tbody>
      </table></div></>}
  </section>;
}
