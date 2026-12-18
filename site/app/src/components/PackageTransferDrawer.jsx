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
  // A bond can have dozens of same-sheet conflicts on different dates, so the frozen
  // columns must carry the whole identifying key — code, table and the key itself (which
  // includes the date) — not just the code.
  return <div className="table-scroll" data-scroll-region="conflicts"><table data-conflict-table data-freeze="multi" style={{'--freeze-w-0':'132px','--freeze-l-0':'0px','--freeze-w-1':'170px','--freeze-l-1':'132px','--freeze-w-2':'320px','--freeze-l-2':'302px'}}><thead><tr><th className="freeze-field freeze-col-0">债券代码</th><th className="freeze-field freeze-col-1">业务表</th><th className="freeze-field freeze-col-2">主键（含日期）</th><th>字段</th><th>本地库端值</th><th>导入包端值</th><th>处理策略</th></tr></thead>
    <tbody>{conflicts.slice(0,50).map((item,index)=><tr key={`${item.table||''}-${item.field||''}-${index}`}>
      <td className="mono freeze-field freeze-col-0">{item.bondCode||item.code||'公共表'}</td>
      <td className="freeze-field freeze-col-1"><code>{item.table}</code></td>
      <td className="mono freeze-field freeze-col-2">{conflictKeyText(item.key)}</td>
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
    {preview.unit_warning&&<div className="status-banner warn" role="alert" data-package-unit-warning><span><strong>存量单位版本提示：</strong>{preview.unit_warning}</span></div>}
    <div className="package-sections">
      <section className="card"><h3>新券完整性</h3><p>通过 {newBonds.length} 只；拦截 {blocked.length} 只。</p>{blocked.map(item=><p className="error" key={item.bondCode}><b>{item.bondCode}</b>：{item.reason}</p>)}</section>
      <section className="card"><h3>可写入差量</h3><p className="num">{(preview.appendable_count||0).toLocaleString()} 行</p><p className="sub">已存在主键不会覆盖；仅插入本地缺失记录。</p></section>
      <section className="card"><h3>同键冲突</h3><p>共检测到 {preview.total_conflicts||0} 处同键冲突{preview.truncated?'（当前展示前 50 条，入库将保留本地库原值不覆盖）':'，入库保留本地原值'}。</p></section>
    </div>
    <ConflictTable conflicts={conflicts}/>
  </>;
}

function ExportPanel({format,setFormat,scope,setScope,includePublic,setIncludePublic,selectedCount,pageCount,filteredCount,libraryCount,scopeSummary,busy,canExport,onExport,scopesLoading}){
  return <>
    <div className="bo-controls">
      <label>格式<select value={format} onChange={event=>setFormat(event.target.value)}><option value="sqlite">.sqlite（批量高速）</option><option value="xlsx">.xlsx（肉眼核对）</option></select></label>
      <label>范围<select aria-label="导出范围" value={scope} onChange={event=>setScope(event.target.value)}>
        <option value="selected">已勾选债券（{selectedCount}）</option>
        <option value="page" disabled={scopesLoading}>当前页（{scopesLoading?'读取中':pageCount}）</option>
        <option value="filtered" disabled={scopesLoading}>全部筛选结果（{scopesLoading?'读取中':filteredCount}）</option>
        <option value="all" disabled={scopesLoading}>本地全库（{scopesLoading?'读取中':libraryCount}，不受筛选影响）</option>
      </select></label>
      <label><input type="checkbox" checked={includePublic} onChange={event=>setIncludePublic(event.target.checked)}/>包含 3 张公共表</label>
      <button className="btn primary" disabled={busy||!canExport} onClick={onExport}>生成并下载</button>
    </div>
    <p className="sub" data-scope-summary>{scopeSummary}</p>
    {!canExport&&<p className="sub">当前范围没有可导出的券；请勾选债券，或在“全部筛选结果 / 本地全库”之间明确选择。</p>}
  </>;
}

export default function PackageTransferDrawer({open,onClose,onBusyChange,adapter,selectedCodes=[],currentPageCodes=[],filterQuery={},directoryReady=true,onCommitted,dataRevision=0}){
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
  // Exact export scopes resolved by the backend; declared here so every hook runs before
  // the early return below (Rules of Hooks).
  const [scopes,setScopes]=useState(null);
  const [scopesError,setScopesError]=useState('');
  const [scopesRevision,setScopesRevision]=useState(0);
  // An empty selection must never be widened to the whole library: only the explicit
  // "本地全库" option maps to null (all bonds); every other scope is an exact array.
  const previewSeq=useRef(0);
  const scopeRequest=useRef(0);

  // Closing through the parent toggle also drops any stale preview/token and file choice,
  // so reopening the drawer always starts from a clean preflight state.
  useEffect(()=>{
    if(open)return;
    previewSeq.current+=1;
    setFile(null);setPreview(null);setBusy(false);setCommitting(false);setError('');setSuccess('');
  },[open]);

  // Tell the page when a commit is in flight so its own toggle cannot close the drawer.
  useEffect(()=>{onBusyChange?.(committing)},[committing,onBusyChange]);

  // The label and the written file must describe the same set, so the code lists come
  // from one backend query rather than from the paged UI.
  //
  // The dependency is the *serialized* filter, never the object: callers that omit
  // filterQuery (the settings page) would otherwise hand a fresh `{}` to every render and
  // the effect would re-fire forever. A closed drawer keeps no scope, so reopening after a
  // filter change can never briefly reuse the previous list.
  const filterKey=JSON.stringify({q:filterQuery?.q||'',market:filterQuery?.market||'',coverage:filterQuery?.coverage||''});
  useEffect(()=>{
    if(!open){return undefined}
    setScopes(null);
    const seq=++scopeRequest.current;let live=true;
    setScopesError('');
    adapter.getExportScope(JSON.parse(filterKey))
      .then(value=>{if(live&&seq===scopeRequest.current)setScopes(value)})
      .catch(reason=>{if(live&&seq===scopeRequest.current){setScopes(null);setScopesError(reason.message||'导出范围读取失败')}});
    return ()=>{live=false};
  },[adapter,open,scopesRevision,filterKey,dataRevision]);

  // Closing invalidates any in-flight scope query so a reopened drawer cannot inherit it.
  useEffect(()=>{if(!open)scopeRequest.current+=1},[open]);

  if(!open)return null;

  const scopesLoading=!scopes&&!scopesError;
  const filteredCodes=scopes?.filtered_codes||[];
  // A scope the backend had to truncate is refused outright: exporting a silent prefix
  // would be worse than asking the user to narrow the filter.
  const scopeTruncated=scope==='filtered'?Boolean(scopes?.filtered_truncated):scope==='all'?Boolean(scopes?.library_truncated):false;
  const scopeCodes=scope==='all'?null:scope==='filtered'?filteredCodes:scope==='page'?currentPageCodes:selectedCodes;
  const canExport=!scopeTruncated&&(scope==='all'?Boolean(scopes?.library_total):Boolean(scopeCodes&&scopeCodes.length));
  const scopeLabels={
    selected:`已勾选 ${selectedCodes.length} 只`,
    page:`当前页 ${currentPageCodes.length} 只`,
    filtered:`全部筛选结果 ${filteredCodes.length} 只`,
    all:`本地全库 ${scopes?.library_total ?? '—'} 只（不受当前搜索与筛选影响）`,
  };
  const scopeSummary=scopesError
    ? scopesError
    : scopeTruncated
      ? `当前${scope==='all'?'全库':'筛选'}数量 ${scopes?.[scope==='all'?'library_total':'filtered_total']?.toLocaleString('zh-CN')} 只，超过单次导出上限 ${scopes?.export_limit?.toLocaleString('zh-CN')} 只，已拒绝导出。请缩小筛选范围后重试。`
      : `本次导出：${scopeLabels[scope]||''}${includePublic?'，并包含 3 张公共表':''}${scope==='all'?'。筛选条件确定不会改变导出内容。':''}`;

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
    setSuccess(`数据包已生成并开始下载：${scopeLabels[scope]}${includePublic?'，含 3 张公共表':''}。`);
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
      // Staying in the import tab, immediately refresh the export scope so switching to
      // the filtered scope includes newly imported bonds instead of the old code list.
      setScopes(null);
      setScopesRevision(value=>value+1);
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

  return <section className="card package-drawer" id="package-drawer" aria-label="本地数据包流转">
    <div className="card-head"><div><h2>本地数据包流转（.xlsx / .sqlite）</h2><p className="sub">新券须具备 DM 数据；已有券仅补差量，同键差异不覆盖。</p></div><button className="btn" disabled={committing} onClick={closeDrawer}>收起</button></div>
    <div className="tabs"><button aria-pressed={tab==='export'} disabled={committing} onClick={()=>switchTab('export')}>导出</button><button aria-pressed={tab==='import'} disabled={committing} onClick={()=>switchTab('import')}>导入预检</button></div>
    {tab==='export'?<ExportPanel
      format={format} setFormat={setFormat}
      scope={scope} setScope={setScope}
      includePublic={includePublic} setIncludePublic={setIncludePublic}
      selectedCount={selectedCodes.length} pageCount={currentPageCodes.length}
      filteredCount={filteredCodes.length} libraryCount={scopes?.library_total}
      scopeSummary={scopeSummary} busy={locked} canExport={canExport} onExport={doExport}
      scopesLoading={scopesLoading||!directoryReady}
    />:<div>
      <div className="bo-controls"><input aria-label="选择数据包" type="file" accept=".xlsx,.sqlite" disabled={committing} onChange={chooseFile}/><button className="btn" disabled={!file||busy||committing} onClick={doPreview}>上传并校验</button></div>
      {preview&&<div><PreviewSummary preview={preview}/><button className="btn primary" disabled={locked||!preview.appendable_count} onClick={doCommit}>确认写入有效数据</button></div>}
    </div>}
    {busy&&<p role="status">处理中…</p>}
    {error&&<p role="alert" className="error">{error}</p>}
    {success&&<p role="status" className="success">{success}</p>}
  </section>;
}
