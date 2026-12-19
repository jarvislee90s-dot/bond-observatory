import React,{useCallback,useEffect,useRef,useState} from 'react';

function saveBlob(blob,name){
  const url=URL.createObjectURL(blob),link=document.createElement('a');
  link.href=url;link.download=name;link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}

const TABLE_LABELS={wind_interbank_daily:'银行间日量价',historical_outstanding:'精确存量'};

/** Wind gap template drawer.
 *
 * Mirrors PackageTransferDrawer's request-number discipline: a late preview for a file the
 * user already replaced must never be committable, so the sequence number is bumped on every
 * file change, re-validation, failure and close.
 */
export default function WindTemplateDrawer({open,onClose,adapter,onCommitted}){
  const [format,setFormat]=useState('xlsx');
  const [file,setFile]=useState(null);
  const [preview,setPreview]=useState(null);
  const [busy,setBusy]=useState(false);
  const [committing,setCommitting]=useState(false);
  const [error,setError]=useState('');
  const [success,setSuccess]=useState('');
  const seq=useRef(0);

  const reset=useCallback(()=>{
    seq.current+=1;
    setFile(null);setPreview(null);setBusy(false);setCommitting(false);setError('');setSuccess('');
  },[]);

  useEffect(()=>{if(!open)reset()},[open,reset]);

  if(!open)return null;

  const download=async()=>{
    setError('');
    try{
      const result=await adapter.downloadWindTemplate(format);
      saveBlob(result.blob,`wind-gap-template.${format}`);
      setSuccess(`模板已下载（.${format}）。仅可填写本地已收录的银行间债券。`);
    }catch(reason){setError(reason.message||'模板下载失败')}
  };

  const choose=event=>{
    if(committing)return;
    seq.current+=1;
    setFile(event.target.files?.[0]||null);
    setPreview(null);setBusy(false);setError('');setSuccess('');
    // Previously issued preview tokens belong to the old file; best-effort server invalidation.
    adapter.cancelWindTemplatePreview?.().catch(()=>{});
  };

  const validate=()=>{
    if(!file){setError('请先选择 .xlsx 或 .csv 文件');return}
    const current=++seq.current,chosen=file;
    setPreview(null);setBusy(true);setError('');setSuccess('');
    adapter.validateWindTemplate(chosen).then(result=>{
      if(current===seq.current)setPreview(result);
    }).catch(reason=>{
      if(current!==seq.current)return;
      setPreview(null);setError(reason.message||'预检失败');
    }).finally(()=>{
      if(current===seq.current)setBusy(false);
    });
  };

  const commit=()=>{
    if(!preview||committing)return;
    const token=preview.preview_token;
    seq.current+=1;
    setCommitting(true);setBusy(true);setError('');setSuccess('');
    adapter.commitWindTemplate(token).then(result=>{
      setSuccess(`已写入银行间日量价 ${result.wind_interbank_daily} 行 · 精确存量 ${result.historical_outstanding} 行 · 升级近似 ${result.upgraded_approx} 行。`);
      setPreview(null);setFile(null);
      onCommitted?.(result);
    }).catch(reason=>{
      setPreview(null);
      setError(reason.message||'入库失败');
    }).finally(()=>{
      setCommitting(false);setBusy(false);
    });
  };

  const close=()=>{if(committing)return;seq.current+=1;adapter.cancelWindTemplatePreview?.().catch(()=>{});setPreview(null);onClose?.()};
  const blocked=preview&&!preview.can_commit;
  const ready=Boolean(preview?.can_commit&&preview?.preview_token);

  return <section className="card package-drawer" aria-label="Wind 缺口模板补数" data-wind-template-drawer>
    <div className="card-head"><div><h2>Wind 缺口模板补数</h2><p className="sub">无 Wind 环境也能补齐两张 Wind 相关表；本地未收录的券会整包拦截。</p></div>
      <button type="button" className="btn" disabled={committing} onClick={close}>收起</button></div>
    <div className="bo-controls">
      <label>模板格式<select aria-label="模板格式" value={format} onChange={event=>setFormat(event.target.value)}>
        <option value="xlsx">.xlsx</option><option value="csv">.csv</option>
      </select></label>
      <button type="button" className="btn" disabled={busy} onClick={download}>下载模板</button>
    </div>
    <div className="bo-controls">
      <label>选择文件<input aria-label="选择 Wind 模板文件" type="file" accept=".xlsx,.csv" disabled={committing} onChange={choose}/></label>
      <button type="button" className="btn primary" disabled={busy||!file} onClick={validate}>{busy&&!committing?'预检中…':'预检'}</button>
      <button type="button" className="btn primary" disabled={busy||!ready} onClick={commit}>{committing?'入库中…':'确认入库'}</button>
    </div>
    {error&&<div className="status-banner warn" role="alert"><span>{error}</span></div>}
    {success&&<div className="status-banner" role="status"><span>{success}</span></div>}
    {preview&&<>
      <div className={`status-banner ${preview.can_commit?'':'warn'}`} role="status" data-wind-template-preview>
        <div>
          <strong>{preview.can_commit?'预检通过，可入库':'预检未通过，已拦截入库'}</strong>
          <span className="sub"> · 共 {preview.total_rows} 行 · 可写入 {preview.accepted_rows} 行 · 错误 {preview.error_rows} 行</span>
        </div>
      </div>
      {!!preview.blocked_unknown_bonds?.length&&<div className="status-banner warn" role="alert" data-wind-template-blocked>
        <div><strong>本地未收录的债券（整包拦截）</strong>
          <span className="sub"> · {preview.blocked_unknown_bonds.map(code=><code key={code} style={{marginRight:8}}>{code}</code>)}</span>
        </div>
      </div>}
      <div className="table-scroll" style={{maxHeight:260}}>
        <table data-wind-template-tables aria-label="Wind 模板分表校验">
          <thead><tr><th>表</th><th className="num">可写入</th><th className="num">重复跳过</th><th className="num">冲突</th><th className="num">错误</th><th>错误位置</th></tr></thead>
          <tbody>{Object.entries(preview.tables||{}).map(([table,value])=><tr key={table}>
            <td><code>{TABLE_LABELS[table]||table}</code></td>
            <td className="num">{value.accepted}</td>
            <td className="num">{value.skipped_duplicate}</td>
            <td className="num">{value.conflict}</td>
            <td className="num">{value.errors?.length||0}</td>
            <td className="sub">{(value.errors||[]).slice(0,8).map(error=>`第 ${error.row} 行：${error.reason}`).join('；')||'—'}</td>
          </tr>)}</tbody></table>
      </div>
    </>}
    <p className="sub">已有精确存量与已查到的 OK / NO_TRADE 行不会被覆盖；近似存量会升级为精确值。
      存量（outstanding_wan）与量价面额/金额均为万元，模板按万元填写。OK 行须同时具备正数的均价、面额与金额且价额量一致；预检令牌 15 分钟内有效（≥900 秒过期），换文件或关闭抽屉后旧预览失效。</p>
  </section>;
}
