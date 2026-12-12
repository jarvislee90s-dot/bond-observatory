import React,{useEffect,useRef,useState} from 'react';

function saveBlob(blob,name){
  const url=URL.createObjectURL(blob),link=document.createElement('a');
  link.href=url;link.download=name;link.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}

const KEY_LABELS={bond_code:'债券',trade_date:'日期',dedup_hash:'去重键',market:'市场',curve_id:'曲线',tenor_years:'期限'};

function value(input){
  return typeof input==='object'?JSON.stringify(input):String(input??'—');
}

// The backend sends the complete primary key as an object. Rendering every component keeps
// same-bond multi-day conflicts auditable; showing only the bond code hid the valuation date.
export function conflictKeyText(key){
  if(key===null||key===undefined)return '—';
  if(typeof key!=='object')return String(key);
  const entries=Object.entries(key);
  if(!entries.length)return '—';
  return entries.map(([field,entry])=>`${KEY_LABELS[field]||field}=${entry??'—'}`).join(' · ');
}

function ConflictTable({conflicts}){
  if(!conflicts.length)return null;
  return <div className="table-scroll"><table data-conflict-table><thead><tr><th>债券代码</th><th>业务表</th><th>主键</th><th>字段</th><th>本地库端值</th><th>导入包端值</th><th>处理策略</th></tr></thead>
    <tbody>{conflicts.slice(0,50).map((item,index)=><tr key={`${item.table||''}-${item.field||''}-${index}`}>
      <td className="mono">{item.bondCode||item.code||'公共表'}</td>
      <td><code>{item.table}</code></td>
      <td className="mono">{conflictKeyText(item.key)}</td>
      <td><code>{item.field}</code></td>
      <td>{value(item.localValue)}</td>
      <td>{value(item.incomingValue??item.packageValue)}</td>
      <td><span className="pill warn">冲突跳过</span></td>
    </tr>)}</tbody></table></div>;
}

function PreviewSummary({preview}){
  const newBonds=preview.new_bonds||[],blocked=preview.blocked_new_bonds||[];
  const conflicts=preview.conflicts_preview||[];
  return <>
    <div className="package-sections">
      <section className="card"><h3>新券完整性</h3><p>通过 {newBonds.length} 只；拦截 {blocked.length} 只。</p>{blocked.map(item=><p className="error" key={item.bondCode}><b>{item.bondCode}</b>：{item.reason}</p>)}</section>
      <section className="card"><h3>可写入差量</h3><p className="num">{(preview.appendable_count||0).toLocaleString()} 行</p><p className="sub">已存在主键不会覆盖；仅插入本地缺失记录。</p></section>
      <section className="card"><h3>同键冲突</h3><p>共检测到 {preview.total_conflicts||0} 处同键冲突{preview.truncated?'（当前展示前 50 条，入库将保留本地库原值不覆盖）':'，入库保留本地原值'}。</p></section>
    </div>
    <ConflictTable conflicts={conflicts}/>
  </>;
}

function ExportPanel({format,setFormat,scope,setScope,includePublic,setIncludePublic,selectedCount,pageCount,busy,canExport,onExport}){
  return <div className="bo-controls">
    <label>格式<select value={format} onChange={event=>setFormat(event.target.value)}><option value="sqlite">.sqlite（批量高速）</option><option value="xlsx">.xlsx（肉眼核对）</option></select></label>
    <label>范围<select value={scope} onChange={event=>setScope(event.target.value)}><option value="selected">勾选券（{selectedCount}）</option><option value="page">当前页（{pageCount}）</option><option value="all">全部券</option></select></label>
    <label><input type="checkbox" checked={includePublic} onChange={event=>setIncludePublic(event.target.checked)}/>包含 3 张公共表</label>
    <button className="btn primary" disabled={busy||!canExport} onClick={onExport}>生成并下载</button>
    {!canExport&&<span className="sub">当前范围没有可导出的券；请勾选债券，或明确改为“当前页 / 全部券”。</span>}
  </div>;
}

export default function PackageTransferDrawer({open,onClose,adapter,selectedCodes=[],currentPageCodes=[],onCommitted}){
  const [tab,setTab]=useState('export');
  const [format,setFormat]=useState('sqlite');
  const [scope,setScope]=useState('selected');
  const [includePublic,setIncludePublic]=useState(true);
  const [file,setFile]=useState(null);
  const [preview,setPreview]=useState(null);
  const [busy,setBusy]=useState(false);
  const [committing,setCommitting]=useState(false);
  const [error,setError]=useState('');
  const [success,setSuccess]=useState('');
  // An empty selection must never be widened to the whole library: only the explicit
  // "全部券" option maps to null (all bonds), "当前页/勾选券" stay exact arrays.
  const previewSeq=useRef(0);

  // Closing through the parent toggle also drops any stale preview/token and file choice,
  // so reopening the drawer always starts from a clean preflight state.
  useEffect(()=>{
    if(open)return;
    previewSeq.current+=1;
    setFile(null);setPreview(null);setBusy(false);setCommitting(false);setError('');setSuccess('');
  },[open]);

  if(!open)return null;

  const scopeCodes=scope==='all'?null:scope==='page'?currentPageCodes:selectedCodes;
  const canExport=scope==='all'||Boolean(scopeCodes&&scopeCodes.length);

  async function run(action){
    setBusy(true);setError('');setSuccess('');
    try{await action()}
    catch(reason){setError(reason.message||'操作失败')}
    finally{setBusy(false)}
  }

  const doExport=()=>run(async()=>{
    if(!canExport)throw new Error('当前范围没有可导出的券；请先勾选债券，或明确改为“全部券”。');
    const result=await adapter.exportPackage({format,bond_codes:scopeCodes,include_public:includePublic});
    saveBlob(result.blob,`bond-observatory-package.${format}`);
    setSuccess('数据包已生成并开始下载。');
  });

  // A new file choice (and each preview request) invalidates every in-flight preview so a
  // delayed response from the previous package can never repopulate the conflict list.
  // Choosing a file stays available while a preview is in flight; only the commit is exclusive.
  const chooseFile=event=>{
    if(committing)return;
    previewSeq.current+=1;
    setFile(event.target.files?.[0]||null);
    setPreview(null);
    setBusy(false);
    setError('');
    setSuccess('');
  };

  // Any started preflight drops the previous token first: a failed or delayed response must
  // never leave an old preview whose token could still be committed.
  const doPreview=()=>{
    if(!file){setError('请先选择 .xlsx 或 .sqlite 文件');return;}
    const seq=++previewSeq.current,chosen=file;
    setPreview(null);
    setBusy(true);setError('');setSuccess('');
    adapter.previewPackage(chosen).then(result=>{
      if(seq===previewSeq.current)setPreview(result);
    }).catch(reason=>{
      if(seq!==previewSeq.current)return;
      setPreview(null);
      setError(reason.message||'操作失败');
    }).finally(()=>{
      if(seq===previewSeq.current)setBusy(false);
    });
  };

  const switchTab=next=>{
    if(committing||tab===next)return;
    previewSeq.current+=1;
    setTab(next);
    setFile(null);setPreview(null);setBusy(false);setError('');setSuccess('');
  };

  const closeDrawer=()=>{
    if(committing)return;
    previewSeq.current+=1;
    setPreview(null);setFile(null);
    onClose?.();
  };

  const doCommit=()=>{
    // Only one commit per preview token: guard against double clicks and stale closures.
    if(!preview||committing)return;
    const token=preview.preview_token;
    // Invalidate concurrent preview responses without discarding the token being committed.
    previewSeq.current+=1;
    setCommitting(true);setBusy(true);setError('');setSuccess('');
    adapter.commitPackage(token).then(result=>{
      setSuccess(`已写入 ${result.inserted_rows.toLocaleString()} 行；同键冲突均保留本地原值。`);
      setPreview(null);
      setFile(null);
      onCommitted?.(result);
    }).catch(reason=>{
      // A failed commit may have consumed or expired its token; force a fresh preflight.
      setPreview(null);
      setError(reason.message||'操作失败');
    }).finally(()=>{
      setCommitting(false);setBusy(false);
    });
  };

  const locked=busy||committing;

  return <section className="card package-drawer" aria-label="本地数据包流转">
    <div className="card-head"><div><h2>本地数据包流转（.xlsx / .sqlite）</h2><p className="sub">新券须具备 DM 数据；已有券仅补差量，同键差异不覆盖。</p></div><button className="btn" disabled={committing} onClick={closeDrawer}>收起</button></div>
    <div className="tabs"><button aria-pressed={tab==='export'} disabled={committing} onClick={()=>switchTab('export')}>导出</button><button aria-pressed={tab==='import'} disabled={committing} onClick={()=>switchTab('import')}>导入预检</button></div>
    {tab==='export'?<ExportPanel
      format={format} setFormat={setFormat}
      scope={scope} setScope={setScope}
      includePublic={includePublic} setIncludePublic={setIncludePublic}
      selectedCount={selectedCodes.length} pageCount={currentPageCodes.length}
      busy={locked} canExport={canExport} onExport={doExport}
    />:<div>
      <div className="bo-controls"><input aria-label="选择数据包" type="file" accept=".xlsx,.sqlite" disabled={committing} onChange={chooseFile}/><button className="btn" disabled={!file||busy||committing} onClick={doPreview}>上传并校验</button></div>
      {preview&&<div><PreviewSummary preview={preview}/><button className="btn primary" disabled={locked||!preview.appendable_count} onClick={doCommit}>确认写入有效数据</button></div>}
    </div>}
    {busy&&<p role="status">处理中…</p>}
    {error&&<p role="alert" className="error">{error}</p>}
    {success&&<p role="status" className="success">{success}</p>}
  </section>;
}
