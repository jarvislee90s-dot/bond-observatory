import React,{useCallback,useEffect,useMemo,useRef,useState} from 'react';

const PAGE_SIZE=100;

export function tradeDetailRows(observations,members,start,end){
  const names=new Map(members.map(item=>[item.id,item.name]));
  return observations
    .filter(row=>row.kind==='trade'&&!row.summaryMetric&&names.has(row.id)&&row.date>=start&&row.date<=end)
    .map(row=>({
      债券简称:names.get(row.id),债券代码:row.id,日期:row.date,
      成交时点:row.source?.时点||row.date,
      渠道:row.source?.渠道||row.source?.来源||row.basis,
      净价:row.price,收益率:row.yieldPct,口径:row.yieldBasis,
    }));
}

function DetailTable({rows}){
  if(!rows.length)return null;
  const columns=Object.keys(rows[0]);
  // The identifying field is 日期, not the first column (债券简称); freezing by name
  // keeps the promise the toolbar makes.
  const freeze=columns.includes('日期')?'日期':columns[0];
  return <div className="table-scroll" data-scroll-region="trades"><table data-detail-table data-freeze="field" style={{'--freeze-width':'104px','--freeze-left':'0px'}}>
    <thead><tr>{columns.map(key=><th className={key===freeze?'freeze-field':undefined} key={key}>{key}</th>)}</tr></thead>
    <tbody>{rows.map((row,index)=><tr key={index}>{columns.map(key=><td className={[typeof row[key]==='number'?'num':undefined,key===freeze?'freeze-field mono':undefined].filter(Boolean).join(' ')||undefined} key={key}>{row[key]??'—'}</td>)}</tr>)}</tbody>
  </table></div>;
}

export function TradeDetails({rows,onExport,total=rows.length,page=1,pageSize=PAGE_SIZE,onPageChange,loading=false,error=''}){
  const pages=Math.max(1,Math.ceil(total/pageSize));
  return <section aria-label="逐笔成交明细" data-detail-count={rows.length}>
    {loading&&<p role="status">逐笔成交加载中…</p>}
    {error&&<p role="alert" className="error">{error}</p>}
    <p>{total?`区间内逐笔成交 ${total.toLocaleString()} 笔，当前第 ${page} 页（每页 ${pageSize} 笔）。`:'当前范围无可用逐笔成交。'}</p>
    {rows.length>0&&<>
      {onExport&&<div className="btn-row"><button type="button" className="btn" onClick={()=>onExport(rows)}>导出本页逐笔 CSV</button><span className="sub">表头固定，日期列在横向滚动时保持可见。</span></div>}
      <DetailTable rows={rows}/>
      {onPageChange&&<div className="pager">
        <span className="pager-info">共 <b className="num">{total.toLocaleString()}</b> 笔 · 第 {page} / {pages} 页</span>
        <span className="pager-controls">
          <button type="button" className="btn small" disabled={page<=1} onClick={()=>onPageChange(page-1)}>上一页</button>
          <span className="pager-page mono">{page} / {pages}</span>
          <button type="button" className="btn small" disabled={page>=pages} onClick={()=>onPageChange(page+1)}>下一页</button>
        </span>
      </div>}
    </>}
  </section>;
}

export function PaginatedTradeDetails({adapter,members,start,end,onExport}){
  const bonds=useMemo(()=>members.filter(item=>item.kind!=='curve'),[members]);
  const [bondCode,setBondCode]=useState('');
  const [page,setPage]=useState(1);
  const [result,setResult]=useState(null);
  const [loading,setLoading]=useState(false);
  const [error,setError]=useState('');
  // Guards the bond/date/page switch: a slow page from the previous bond may never render
  // under the newly selected bond (which would show an empty or wrong detail table).
  const requestSeq=useRef(0);

  const active=bonds.some(item=>item.id===bondCode)?bondCode:bonds[0]?.id||'';

  useEffect(()=>{
    if(!active)setBondCode('');
    else if(active!==bondCode)setBondCode(active);
  },[active,bondCode]);

  useEffect(()=>{setPage(1)},[active,start,end]);

  useEffect(()=>{
    const seq=++requestSeq.current;
    if(!active){
      setResult(null);setLoading(false);setError('');
      return undefined;
    }
    const controller=new AbortController();
    setResult(null);setLoading(true);setError('');
    adapter.getTradesPage({bondCode:active,start,end,page,pageSize:PAGE_SIZE,signal:controller.signal})
      .then(value=>{if(seq===requestSeq.current&&!controller.signal.aborted)setResult(value)})
      .catch(reason=>{if(seq===requestSeq.current&&!controller.signal.aborted)setError(reason.message||'逐笔读取失败')})
      .finally(()=>{if(seq===requestSeq.current)setLoading(false)});
    return()=>controller.abort();
  },[adapter,active,start,end,page]);

  const rows=useMemo(()=>result?tradeDetailRows(result.items||[],bonds,start,end):[],[result,bonds,start,end]);
  const changeBond=useCallback(value=>{requestSeq.current+=1;setBondCode(value);setPage(1);setResult(null);setError('')},[]);

  return <section>
    <div className="bo-controls">
      <label>逐笔债券<select value={active} onChange={event=>changeBond(event.target.value)}>
        {bonds.map(item=><option value={item.id} key={item.id}>{item.name} · {item.id}</option>)}
      </select></label>
      <span className="sub">每只券独立分页，切换债券会重新从第 1 页读取。</span>
    </div>
    <TradeDetails rows={rows} total={result?.total||0} page={page} pageSize={PAGE_SIZE} onPageChange={setPage} loading={loading} error={error} onExport={onExport}/>
  </section>;
}
