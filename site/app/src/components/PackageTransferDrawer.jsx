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

const BOND_EXPORT_SHEETS=[
  ['bonds','基本要素（bonds）'],
  ['dm_valuations','DM 估值（dm_valuations）'],
  ['dm_trades','DM 成交明细（dm_trades）'],
  ['wind_interbank_daily','Wind 银行间日频（wind_interbank_daily）'],
  ['dm_exchange_daily','DM 交易所日频（dm_exchange_daily）'],
  ['historical_outstanding','历史存续余额（historical_outstanding）'],
];
const PUBLIC_EXPORT_SHEETS=[
  ['market_calendar','交易日历（market_calendar）'],
  ['curve_registry','曲线登记（curve_registry）'],
  ['benchmark_curves','基准曲线（benchmark_curves）'],
];
const ALL_BOND_SHEET_KEYS=BOND_EXPORT_SHEETS.map(([key])=>key);
const ALL_PUBLIC_SHEET_KEYS=PUBLIC_EXPORT_SHEETS.map(([key])=>key);
const ALL_EXPORT_SHEET_KEYS=[...ALL_BOND_SHEET_KEYS,...ALL_PUBLIC_SHEET_KEYS];
const PUBLIC_SHEET_SET=new Set(ALL_PUBLIC_SHEET_KEYS);

function ExportPanel({
  format,setFormat,scope,setScope,selectedTables,setSelectedTables,
  chineseHeaders,setChineseHeaders,includeDictionary,setIncludeDictionary,
  selectedCount,pageCount,filteredCount,libraryCount,scopeSummary,
  busy,canExport,onExport,scopesLoading,activeSheetHint,
}){
  const toggleTable=key=>setSelectedTables(prev=>prev.includes(key)?prev.filter(item=>item!==key):[...prev,key]);
  const onlyBondSelected=selectedTables.length>0&&selectedTables.every(key=>!PUBLIC_SHEET_SET.has(key));
  return <>
    <div className="bo-controls">
      <label>格式<select aria-label="导出格式" value={format} onChange={event=>setFormat(event.target.value)}><option value="xlsx">.xlsx（Excel 工作簿，推荐）</option><option value="sqlite">.sqlite（批量备份 / 高速）</option></select></label>
      <label>债券范围<select aria-label="导出范围" value={scope} onChange={event=>setScope(event.target.value)}>
        <option value="selected">已勾选债券（{selectedCount}）</option>
        <option value="page" disabled={scopesLoading}>当前页（{scopesLoading?'读取中':pageCount}）</option>
        <option value="filtered" disabled={scopesLoading}>全部筛选结果（{scopesLoading?'读取中':filteredCount}）</option>
        <option value="all" disabled={scopesLoading}>本地全库（{scopesLoading?'读取中':libraryCount}，不受筛选影响）</option>
      </select></label>
      <button className="btn primary" disabled={busy||!canExport} onClick={onExport}>导出并选择保存位置</button>
    </div>
    {format==='xlsx'&&<div className="bo-controls" style={{marginTop:'4px',fontSize:'12.5px'}}>
      <label><input type="checkbox" checked={chineseHeaders} onChange={event=>setChineseHeaders(event.target.checked)}/>第 1 行中文表头 + 第 2 行英文变量名（兼顾人工阅读与 AI 对齐）</label>
      <label><input type="checkbox" checked={includeDictionary} onChange={event=>setIncludeDictionary(event.target.checked)}/>附带「字段字典」工作表（中英文映射 + 数据源 + 单位说明）</label>
    </div>}
    <fieldset className="bo-export-sheets" style={{border:'1px solid var(--border)',borderRadius:'8px',padding:'10px 12px',margin:'8px 0'}}>
      <legend style={{padding:'0 6px',fontSize:'12px',color:'var(--text-2)'}}>选择要导出的工作表（可多选，仅选 1 张即为单表导出）</legend>
      <div className="btn-row" style={{marginBottom:'8px',flexWrap:'wrap'}}>
        <button type="button" className="btn small" onClick={()=>setSelectedTables(ALL_BOND_SHEET_KEYS)}>全选债券表</button>
        <button type="button" className="btn small" onClick={()=>setSelectedTables(ALL_EXPORT_SHEET_KEYS)}>全选（含公共表）</button>
        {activeSheetHint&&<button type="button" className="btn small" onClick={()=>setSelectedTables([activeSheetHint])}>仅当前表</button>}
        <button type="button" className="btn small" onClick={()=>setSelectedTables([])}>清空</button>
      </div>
      <div style={{display:'grid',gridTemplateColumns:'repeat(auto-fill,minmax(230px,1fr))',gap:'4px 12px',fontSize:'12.5px'}}>
        {BOND_EXPORT_SHEETS.map(([key,label])=><label key={key} style={{display:'flex',alignItems:'center',gap:'6px',cursor:'pointer'}}><input type="checkbox" checked={selectedTables.includes(key)} onChange={()=>toggleTable(key)}/><span>{label}</span></label>)}
      </div>
      <div style={{borderTop:'1px solid var(--border)',marginTop:'8px',paddingTop:'8px',display:'grid',gridTemplateColumns:'repeat(auto-fill,minmax(230px,1fr))',gap:'4px 12px',fontSize:'12.5px'}}>
        {PUBLIC_EXPORT_SHEETS.map(([key,label])=><label key={key} style={{display:'flex',alignItems:'center',gap:'6px',cursor:'pointer'}}><input type="checkbox" checked={selectedTables.includes(key)} onChange={()=>toggleTable(key)}/><span>{label}</span></label>)}
      </div>
    </fieldset>
    <p className="sub" data-scope-summary>{scopeSummary}</p>
    {!selectedTables.length&&<p className="sub">请至少勾选 1 张要导出的工作表。</p>}
    {selectedTables.length>0&&!onlyBondSelected&&!selectedTables.some(key=>!PUBLIC_SHEET_SET.has(key))&&<p className="sub">当前仅勾选了公共参考表，将直接导出所选公共表。</p>}
    {!canExport&&selectedTables.length>0&&<p className="sub">当前范围没有可导出的券；请勾选债券，或在“全部筛选结果 / 本地全库”之间明确选择。</p>}
  </>;
}

export default function PackageTransferDrawer({open,onClose,onBusyChange,adapter,selectedCodes=[],currentPageCodes=[],filterQuery={},directoryReady=true,onCommitted,dataRevision=0,exportPreset=null}){
  const [tab,setTab]=useState('export');
  const [format,setFormat]=useState('xlsx');
  const [scope,setScope]=useState('selected');
  const [selectedTables,setSelectedTables]=useState(ALL_EXPORT_SHEET_KEYS);
  const [chineseHeaders,setChineseHeaders]=useState(true);
  const [includeDictionary,setIncludeDictionary]=useState(true);
  const [file,setFile]=useState(null);
  const [preview,setPreview]=useState(null);
  const [busy,setBusy]=useState(false);
  const [committing,setCommitting]=useState(false);
  const [error,setError]=useState('');
  const [success,setSuccess]=useState('');
  const [savedPath,setSavedPath]=useState('');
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
    setFile(null);setPreview(null);setBusy(false);setCommitting(false);setError('');setSuccess('');setSavedPath('');
  },[open]);

  // Apply quick-export preset when opened from the workbook or public reference panel.
  useEffect(()=>{
    if(!open||!exportPreset)return;
    setTab('export');
    if(exportPreset.format)setFormat(exportPreset.format);
    if(exportPreset.scope)setScope(exportPreset.scope);
    if(Array.isArray(exportPreset.tables)&&exportPreset.tables.length)setSelectedTables(exportPreset.tables);
    setError('');setSuccess('');setSavedPath('');
  },[open,exportPreset]);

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
  const hasPublicTables=selectedTables.some(key=>PUBLIC_SHEET_SET.has(key));
  const hasBondTables=selectedTables.some(key=>!PUBLIC_SHEET_SET.has(key));
  const scopeTruncated=hasBondTables&&(scope==='filtered'?Boolean(scopes?.filtered_truncated):scope==='all'?Boolean(scopes?.library_truncated):false);
  const scopeCodes=exportPreset?.bondCodes?.length&&scope==='preset'
    ? exportPreset.bondCodes
    : scope==='all'?null:scope==='filtered'?filteredCodes:scope==='page'?currentPageCodes:selectedCodes;
  const bondScopeOk=!hasBondTables||(scope==='all'?Boolean(scopes?.library_total):Boolean(scopeCodes&&scopeCodes.length));
  const canExport=selectedTables.length>0&&!scopeTruncated&&bondScopeOk;
  const publicCount=selectedTables.filter(key=>PUBLIC_SHEET_SET.has(key)).length;
  const bondTableCount=selectedTables.length-publicCount;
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
      : hasBondTables
        ? `本次导出：${scopeLabels[scope]||''} · ${bondTableCount} 张债券表${publicCount?` + ${publicCount} 张公共表`:''}。`
        : `本次导出：${publicCount} 张公共参考表（不依赖债券勾选）。`;

  async function run(action){
    setBusy(true);setError('');setSuccess('');setSavedPath('');
    try{await action()}
    catch(reason){setError(reason.message||'操作失败')}
    finally{setBusy(false)}
  }

  const doExport=()=>run(async()=>{
    if(!canExport)throw new Error('请先选择要导出的工作表及债券范围。');
    const result=await adapter.exportPackage({
      format,
      bond_codes:hasBondTables?scopeCodes:[],
      include_public:hasPublicTables,
      tables:selectedTables,
      chinese_headers:format==='xlsx'?chineseHeaders:false,
      include_dictionary:format==='xlsx'?includeDictionary:false,
    });
    const codePart=hasBondTables&&Array.isArray(scopeCodes)&&scopeCodes.length===1?scopeCodes[0]+'-':'';
    const sheetPart=selectedTables.length===1?selectedTables[0]:`${selectedTables.length}sheets`;
    const fileName=codePart?`${codePart}${sheetPart}.${format}`:`bond-observatory-${sheetPart}.${format}`;
    if(adapter.saveExportFile){
      const saved=await adapter.saveExportFile(fileName,result.blob);
      if(saved.cancelled){
        setSuccess('已取消导出。');
        return;
      }
      if(saved.mode==='desktop'&&saved.path){
        setSavedPath(saved.path);
        setSuccess(`导出成功！文件已保存至：${saved.path}`);
        return;
      }
    }
    saveBlob(result.blob,fileName);
    setSuccess(`已开始下载：${fileName}（请在浏览器下载目录查看）。`);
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

  return <section className="card package-drawer" id="package-drawer" aria-label="导入与导出数据">
    <div className="card-head"><div><h2>导入 / 导出数据</h2><p className="sub">默认导出 Excel 工作簿（.xlsx），可自由勾选多张或单张工作表；导入时新券须具备 DM 数据，同键差异不覆盖。</p></div><button className="btn" disabled={committing} onClick={closeDrawer}>收起</button></div>
    <div className="tabs"><button aria-pressed={tab==='export'} disabled={committing} onClick={()=>switchTab('export')}>导出</button><button aria-pressed={tab==='import'} disabled={committing} onClick={()=>switchTab('import')}>导入预检</button></div>
    {tab==='export'?<ExportPanel
      format={format} setFormat={setFormat}
      scope={scope} setScope={setScope}
      selectedTables={selectedTables} setSelectedTables={setSelectedTables}
      chineseHeaders={chineseHeaders} setChineseHeaders={setChineseHeaders}
      includeDictionary={includeDictionary} setIncludeDictionary={setIncludeDictionary}
      selectedCount={selectedCodes.length} pageCount={currentPageCodes.length}
      filteredCount={filteredCodes.length} libraryCount={scopes?.library_total}
      scopeSummary={scopeSummary} busy={locked} canExport={canExport} onExport={doExport}
      scopesLoading={scopesLoading||!directoryReady}
      activeSheetHint={exportPreset?.activeSheet||''}
    />:<div>
      <div className="bo-controls"><input aria-label="选择数据包" type="file" accept=".xlsx,.sqlite" disabled={committing} onChange={chooseFile}/><button className="btn" disabled={!file||busy||committing} onClick={doPreview}>上传并校验</button></div>
      {preview&&<div><PreviewSummary preview={preview}/><button className="btn primary" disabled={locked||!preview.appendable_count} onClick={doCommit}>确认写入有效数据</button></div>}
    </div>}
    {busy&&<p role="status">处理中…</p>}
    {error&&<p role="alert" className="error">{error}</p>}
    {success&&<div role="status" className="status-banner" style={{marginTop:'8px',display:'flex',alignItems:'center',justifyContent:'space-between',gap:'12px',flexWrap:'wrap'}}>
      <span>{success}</span>
      {savedPath&&adapter.revealFileInFolder&&<button type="button" className="btn small" onClick={()=>adapter.revealFileInFolder(savedPath).catch(err=>setError(err.message||'无法打开文件夹'))}>打开所在文件夹</button>}
    </div>}
  </section>;
}
