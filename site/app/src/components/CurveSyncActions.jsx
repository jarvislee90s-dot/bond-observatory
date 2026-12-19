import React,{useState} from 'react';

/** Public-infrastructure actions: the secondary "update from ChinaBond" is live in phase 2;
 *  the primary "sync from cloud" stays disabled and labelled as phase 3. This two-tier split
 *  is a T1 requirement of the UI spec.
 */
export default function CurveSyncActions({adapter,onSynced}){
  const [busy,setBusy]=useState(false);
  const [result,setResult]=useState(null);
  const [error,setError]=useState('');
  const [range,setRange]=useState({start:'',end:''});

  const sync=async()=>{
    setBusy(true);setError('');setResult(null);
    try{
      const payload={};
      if(range.start)payload.start=range.start;
      if(range.end)payload.end=range.end;
      const value=await adapter.syncCurves(payload);
      setResult(value);
      onSynced?.(value);
    }catch(reason){setError(reason.message||'中债曲线更新失败')}
    finally{setBusy(false)}
  };

  return <section className="card" aria-label="公共基础设施同步">
    <div className="card-head"><div><h2>公共基础设施</h2><p className="sub">日历与基准曲线分层更新；官网直连不依赖 Wind，也不访问云端。</p></div></div>
    <div className="bo-controls">
      <label>开始日期<input aria-label="曲线同步开始日期" type="text" maxLength={10} placeholder="留空=自最早缺口/连续覆盖边界" value={range.start} onChange={event=>setRange(previous=>({...previous,start:event.target.value}))}/></label>
      <label>结束日期<input aria-label="曲线同步结束日期" type="text" maxLength={10} placeholder="留空=今天" value={range.end} onChange={event=>setRange(previous=>({...previous,end:event.target.value}))}/></label>
    </div>
    <div className="btn-row">
      <button type="button" className="btn primary" disabled={busy} onClick={sync} data-curve-sync>{busy?'更新中…':'从官网更新中债曲线'}</button>
      <button type="button" className="btn" disabled title="三期开放：从云端同步日历与基准曲线">从云端同步日历与基准曲线（三期开放）</button>
    </div>
    {error&&<p className="error" role="alert">{error}</p>}
    {result&&<div className="status-banner" role="status" data-curve-sync-result>
      <div>
        <strong>中债曲线已更新</strong>
        <span className="sub"> · {result.start} ~ {result.end}（正控日 {result.control_day||'—'}，{result.windows} 个窗口，{result.families} 条曲线）</span>
        <span className="sub"> · 新增节点 <b className="num">{result.written?.benchmark_curves ?? 0}</b> · 登记更新 {result.written?.curve_registry ?? 0}</span>
      </div>
    </div>}
    <p className="sub">按家族汇总全部 31 天窗口校验应发布日与期限，仅整体末尾未发布日可暂缺；正控失败、部分期限或与已发布节点冲突时整次不写入，旧覆盖范围保持不变。超过 65 天的积压请分批同步。</p>
  </section>;
}
