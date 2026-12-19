import React,{useCallback,useEffect,useRef,useState} from 'react';
import {ThemeToggle} from '../styles/ThemeProvider.jsx';
import PackageTransferDrawer from '../components/PackageTransferDrawer.jsx';
import WindTemplateDrawer from '../components/WindTemplateDrawer.jsx';
import CurveSyncActions from '../components/CurveSyncActions.jsx';
import {TABLE_META} from '../content/shared/workbook/workbookModel.js';

function StatusPill({ok,label}){
  return <span className={`pill ${ok?'ok':'plain'}`}>{label}</span>;
}

/** DM account card.
 *
 * Credentials only ever travel to the backend's local encrypted store; the card renders the
 * masked summary and never the password. "Test connection" is a *business read* on the
 * server (a signed search plus a valuation page), so a green result means the account can
 * actually collect data — not merely that cookies were captured.
 */
function DmCard({adapter,onNotice}){
  const [status,setStatus]=useState(null);
  const [username,setUsername]=useState('');
  const [password,setPassword]=useState('');
  const [busy,setBusy]=useState(false);
  const [result,setResult]=useState(null);
  const [auth,setAuth]=useState(null);
  const [error,setError]=useState('');
  const [askClear,setAskClear]=useState(false);
  const request=useRef(0);
  const poll=useRef(null);

  const refresh=useCallback(async()=>{
    const seq=++request.current;
    try{
      const value=await adapter.getDmStatus();
      if(seq===request.current)setStatus(value);
    }catch(reason){
      if(seq===request.current)setError(reason.message||'读取 DM 状态失败');
    }
  },[]);

  useEffect(()=>{refresh();return()=>{request.current+=1;if(poll.current)clearInterval(poll.current)}},[refresh]);

  const stopPolling=()=>{if(poll.current){clearInterval(poll.current);poll.current=null}};

  async function save(event){
    event.preventDefault();
    setBusy(true);setResult(null);setError('');
    try{
      const value=await adapter.saveDmCredentials({username,password});
      setStatus(previous=>({...previous,...value}));
      setPassword('');
      setResult({ok:true,detail:'已保存，待验证。凭证已存到本机受限加密文件，密码不回显；请点“测试连接”确认当前账号业务读取成功。'});
    }catch(reason){setError(reason.message||'保存失败')}
    finally{setBusy(false)}
  }

  async function saveAndTest(event){
    event.preventDefault();
    setBusy(true);setResult(null);setError('');
    try{
      const saved=await adapter.saveDmCredentials({username,password});
      setStatus(previous=>({...previous,...saved}));
      setPassword('');
      const value=await adapter.testDmConnection();
      setResult(value);
      if(value.ok)onNotice?.('DM 授权可用，已读取真实业务数据');
      await refresh();
    }catch(reason){setError(reason.message||'保存并测试失败')}
    finally{setBusy(false)}
  }

  const startAuthWatch=()=>{
    stopPolling();
    poll.current=setInterval(async()=>{
      try{
        const state=await adapter.getDmAuthBrowser();
        setAuth(state);
        if(state.state!=='running'){
          stopPolling();
        }
      }catch{/* a transient status failure must not kill the watch */}
    },1500);
  };

  async function launchAuth(){
    setBusy(true);setError('');setResult(null);
    try{
      const state=await adapter.startDmAuthBrowser();
      setAuth(state);
      startAuthWatch();
    }catch(reason){setError(reason.message||'无法打开验证窗口')}
    finally{setBusy(false)}
  }

  async function completeAuth(){
    setBusy(true);setError('');
    try{
      const value=await adapter.completeDmAuthBrowser();
      stopPolling();
      setAuth(null);
      if(value.ok){
        setResult({ok:true,detail:`验证完成，已用真实业务数据确认授权（估值 ${value.probe?.valuation_rows ?? 0} 行）。`});
        onNotice?.('DM 会话已刷新并通过业务读取校验');
      }else{
        setResult({ok:false,detail:`验证未完成：${value.reason||'未知原因'}`});
      }
      await refresh();
    }catch(reason){setError(reason.message||'验证收口失败')}
    finally{setBusy(false)}
  }

  async function cancelAuth(){
    stopPolling();
    setBusy(true);
    try{await adapter.cancelDmAuthBrowser();setAuth(null)}
    catch(reason){setError(reason.message||'关闭验证窗口失败')}
    finally{setBusy(false)}
  }

  async function test(){
    setBusy(true);setResult(null);setError('');
    try{
      const value=await adapter.testDmConnection();
      setResult(value);
      if(value.ok)onNotice?.('DM 授权可用，已读取真实业务数据');
      await refresh();
    }catch(reason){setError(reason.message||'测试失败')}
    finally{setBusy(false)}
  }

  async function clear(){
    setBusy(true);setResult(null);setError('');
    try{
      await adapter.clearDmCredentials();
      // Fetch the full fresh status: merging the DELETE response into the old object could
      // keep a stale health/session block from the previous account.
      const value=await adapter.getDmStatus();
      setStatus(value);setAuth(null);stopPolling();setAskClear(false);
      setResult({ok:true,detail:'已删除本机保存的 DM 凭证、会话与加密密钥。'});
    }catch(reason){setError(reason.message||'清除失败')}
    finally{setBusy(false)}
  }

  const health=status?.health;
  const probe=result?.probe;
  return <section className="card" aria-label="DM 账号">
    <div className="card-head"><div><h2>DM 账号</h2><p className="sub">凭证仅存本机受限加密文件（AES-GCM，权限 0600），日志与界面均不回显明文。</p></div>
      <StatusPill ok={Boolean(status?.configured)} label={status?.configured?`已配置 ${status.username}`:'未配置'}/></div>
    {status?.storage_error&&<p className="error" role="alert">本机凭证文件无法读取：<code>{status.storage_error}</code>。请重新保存账号密码（旧版未认证加密格式已停用）。</p>}
    {health&&<p className="sub">连接状态：<b>{health.available?'可用':'未就绪'}</b> · {health.detail}</p>}
    {status?.session_valid&&<p className="sub" data-dm-verification>会话保存于 <code>{status.session_saved_at||'—'}</code>{status?.business_verified?'（已通过当前账号真实业务读取验证，可直接采集）':'（已保存，待验证：尚未通过当前账号真实业务读取验证）'}。</p>}
    <form className="bo-controls" onSubmit={save}>
      <label>用户名<input aria-label="DM 用户名" value={username} autoComplete="username" onChange={event=>setUsername(event.target.value)}/></label>
      <label>密码<input aria-label="DM 密码" type="password" value={password} autoComplete="current-password" onChange={event=>setPassword(event.target.value)}/></label>
      <button type="submit" className="btn primary" disabled={busy||!username||!password}>保存凭证</button>
      <button type="button" className="btn" disabled={busy||!username||!password} onClick={saveAndTest}>{busy?'请求中…':'保存并测试连接'}</button>
      <button type="button" className="btn" disabled={busy||!status?.configured} onClick={test}>{busy?'请求中…':'测试连接（真实业务读取）'}</button>
      <button type="button" className="btn danger" disabled={busy||!status?.configured} onClick={()=>setAskClear(true)}>清除凭证</button>
    </form>
    {askClear&&<div className="status-banner warn" role="alert" data-dm-clear-confirm>
      <div><strong>确认清除本机 DM 凭证与登录态？</strong><span className="sub"> · 清除后已保存的会话、业务验证结果与加密密钥将一并删除，需重新输入账号密码。</span></div>
      <div className="btn-row">
        <button type="button" className="btn" disabled={busy} onClick={()=>{setAskClear(false);setResult(null);setError('')}}>取消</button>
        <button type="button" className="btn danger" disabled={busy} onClick={()=>{setAskClear(false);clear()}}>确认清除</button>
      </div>
    </div>}
    {error&&<p className="error" role="alert">{error}</p>}
    {result&&<div className={result.ok?'status-banner':'status-banner warn'} role="status" data-dm-test={result.ok?'ok':'failed'}>
      <div>
        <strong>{result.ok?'连接正常':'需要处理'}</strong>
        <span className="sub"> · {result.detail||''}</span>
        {probe&&<span className="sub"> · 券 <code>{probe.target}</code> · 搜索 {probe.search_hits} 条 · 估值 {probe.valuation_rows} 行（{probe.window?.join(' ~ ')}）</span>}
      </div>
      {!result.ok&&result.requires_manual_auth&&<button type="button" className="btn primary" disabled={busy} onClick={launchAuth}>打开验证窗口</button>}
    </div>}
    {auth&&auth.state==='running'&&<div className="status-banner" role="status" data-dm-auth-window>
      <div><strong>已打开独立验证窗口</strong><span className="sub"> · 请在窗口内完成验证码/风控，然后点“我已完成验证”。窗口剩余约 {auth.expires_in??'—'} 秒。</span></div>
      <div className="btn-row">
        <button type="button" className="btn primary" disabled={busy} onClick={completeAuth}>我已完成验证</button>
        <button type="button" className="btn" disabled={busy} onClick={cancelAuth}>取消并关闭</button>
      </div>
    </div>}
    <p className="sub">存储方式：<code>{status?.storage||'—'}</code> · 独立浏览器 Profile：<code>{status?.profile_path||'—'}</code></p>
  </section>;
}

function WindCard({adapter,onTemplateOpen,onDataChanged}){
  const [status,setStatus]=useState(null);
  const [probe,setProbe]=useState(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  useEffect(()=>{adapter.getWindStatus().then(setStatus).catch(()=>{})},[adapter]);
  const redetect=async()=>{
    setBusy(true);setError('');
    try{const value=await adapter.getWindStatus({probe:true});setStatus(value);setProbe(value.probe||null)}
    catch(reason){setError(reason.message||'驱动检测失败')}
    finally{setBusy(false)}
  };
  return <section className="card" aria-label="Wind 驱动">
    <div className="card-head"><div><h2>Wind 驱动</h2><p className="sub">Wind 缺失时仍可用「仅 DM」降级模式，存量以 DM 近似标记；补齐后可升级为精确值。</p></div>
      <div className="btn-row">
        <StatusPill ok={Boolean(status?.available)} label={status?.available?'已就绪':'未检测到'}/>
        <button type="button" className="btn small" disabled={busy} onClick={redetect}>{busy?'检测中…':'重新检测'}</button>
        <button type="button" className="btn small" onClick={onTemplateOpen}>缺口模板补数</button>
      </div></div>
    <p className="sub">驱动：<code>{status?.driver||'none'}</code> · {status?.detail||'正在检测…'}</p>
    {probe&&<>
      <p className="sub">Excel：<b>{probe.excel_installed?'已安装':'未找到'}</b>{probe.excel_path&&<> · <code>{probe.excel_path}</code></>}{probe.excel_versions?.length?` · ${probe.excel_versions.join(' / ')}`:''}</p>
      <p className="sub">Wind 加载项：<b>{probe.wind_addin_present?'已安装':'未找到'}</b> · {probe.hint}</p>
    </>}
    {error&&<p className="error" role="alert">{error}</p>}
  </section>;
}

function McpCard({status}){
  const [copied,setCopied]=useState(false);
  const [copyError,setCopyError]=useState('');
  const mcp=status?.mcp;
  const dbPath=mcp?.dbPath||status?.dbPath||'';
  const fullCommand=mcp?.command?[mcp.command,...(mcp.args||[])].join(' '):'';
  const snippet=mcp?.opencodeSnippet||'';

  async function handleCopy(){
    if(!snippet)return;
    setCopyError('');
    try{
      if(navigator.clipboard?.writeText){
        await navigator.clipboard.writeText(snippet);
      }else{
        const area=document.createElement('textarea');
        area.value=snippet;
        area.style.position='fixed';
        area.style.opacity='0';
        document.body.appendChild(area);
        area.select();
        document.execCommand('copy');
        document.body.removeChild(area);
      }
      setCopied(true);
      window.setTimeout(()=>setCopied(false),2000);
    }catch(reason){
      setCopyError(reason?.message||'复制失败，请手动选中上方 JSON 复制');
    }
  }

  return <section className="card" aria-label="AI / MCP 只读接入">
    <div className="card-head">
      <div>
        <h2>AI / MCP 只读接入（OpenCode 等）</h2>
        <p className="sub">无需安装 Python 或配置 API Key，内置 3 个投研 Skill，自动遵循当前存储目录迁移。</p>
      </div>
      <button type="button" className="btn small primary" disabled={!snippet} onClick={handleCopy}>
        {copied?'已复制':'一键复制 OpenCode MCP 配置'}
      </button>
    </div>
    {mcp?<>
      <p className="sub">只读数据库：<code className="mono">{dbPath}</code></p>
      <p className="sub">启动命令：<code className="mono">{fullCommand}</code></p>
      <pre className="mono" style={{margin:'10px 0 6px',padding:'10px 12px',borderRadius:'8px',background:'var(--surface-2, var(--bg-soft, rgba(128,128,128,0.08)))',overflowX:'auto',fontSize:'12px',lineHeight:1.5}}>{snippet}</pre>
      <p className="sub">服务会自动读取当前存储目录配置（<code>storage.json</code>）；如需固定到特定目录，可在配置中为该 MCP 进程额外设置环境变量 <code>BOND_OBS_DATA_DIR</code>。</p>
      {copyError&&<p className="error" role="alert">{copyError}</p>}
    </>:<p className="sub">正在读取 MCP 配置…</p>}
  </section>;
}

export default function SettingsPage({adapter,onDataChanged,externalRevision=0}){
  const [status,setStatus]=useState(null),[error,setError]=useState(''),[packages,setPackages]=useState(false),[localRevision,setLocalRevision]=useState(0),[notice,setNotice]=useState(''),[templates,setTemplates]=useState(false);
  const [storageInfo,setStorageInfo]=useState(null),[storageBusy,setStorageBusy]=useState(false),[storageError,setStorageError]=useState(''),[preflight,setPreflight]=useState(null);
  const revision=(Number(externalRevision)||0)+localRevision;
  const setRevision=value=>setLocalRevision(current=>(typeof value==='function'?value(current):value));
  const request=useRef(0);
  useEffect(()=>{
    const seq=++request.current;let live=true;
    adapter.getSettingsStatus()
      .then(value=>{if(live&&seq===request.current){setStatus(value);setError('')}})
      .catch(reason=>{if(live&&seq===request.current)setError(reason.message)});
    adapter.getStorageInfo?.()
      .then(info=>{if(live&&seq===request.current&&info)setStorageInfo(info)})
      .catch(reason=>{if(live&&seq===request.current)setStorageError(reason.message||'读取存储配置失败')});
    return ()=>{live=false};
  },[adapter,revision]);

  const desktopStorage=Boolean(adapter.hasDesktopStorage?.());
  const currentDataDir=storageInfo?.dataDir||status?.dataDir||'';
  const profileBytes=status?.profileBytes??storageInfo?.profileBytes??0;
  const showPrevious=Boolean(storageInfo?.previousDir&&storageInfo.previousDir!==currentDataDir);

  async function handlePickAndInspect(){
    setStorageBusy(true);setStorageError('');setPreflight(null);
    try{
      const picked=await adapter.pickStorageDirectory();
      if(!picked)return;
      const result=await adapter.inspectStorageTarget(picked);
      setPreflight(result);
    }catch(reason){
      setStorageError(reason.message||'检查目标目录失败');
    }finally{
      setStorageBusy(false);
    }
  }

  async function handleExecuteStorageChange(){
    if(!preflight)return;
    setStorageBusy(true);setStorageError('');
    try{
      await adapter.executeStorageChange(preflight.targetDir,preflight.mode);
    }catch(reason){
      setStorageError(reason.message||'更改存储目录失败，已恢复原服务');
      setStorageBusy(false);
    }
  }

  async function handleOpenDir(which){
    setStorageError('');
    try{
      await adapter.openStorageDir(which);
    }catch(reason){
      setStorageError(reason.message||'无法打开目录');
    }
  }

  async function handleClearBrowserCache(){
    setStorageBusy(true);setStorageError('');
    try{
      const res=await adapter.clearBrowserCache();
      const clearedMiB=((res?.cleared_bytes||0)/1024/1024).toFixed(2);
      setNotice(`已清理 DM 浏览器缓存 ${clearedMiB} MiB（凭证与数据库未受影响）`);
      setRevision(value=>value+1);
    }catch(reason){
      setStorageError(reason.message||'清理 DM 浏览器缓存失败');
    }finally{
      setStorageBusy(false);
    }
  }

  return <article><div className="page-head"><div><h1 className="serif">设置</h1><p>界面偏好、本地数据库状态、数据源连接与团队数据包。</p></div></div>
    {error&&<p className="error" role="alert">{error}</p>}
    {status?.balance_unit_warning&&<div className="status-banner warn" role="alert" data-balance-unit-warning><span>{status.balance_unit_warning}</span></div>}
    <div className="metric-grid">
      <section className="card"><h2>界面皮肤</h2><p className="sub">偏好在当前设备记住，图表与导出同步换色。</p><ThemeToggle/></section>
      <section className="card" aria-label="本地数据库"><h2>本地数据库</h2>{status?<>
        <p className="sub">存储目录：<span className="mono">{currentDataDir||status.dbPath}</span></p>
        <p>Schema <b>v{status.schemaVersion}</b> · 主库 {(status.fileBytes/1024/1024).toFixed(2)} MiB · DM 浏览器缓存 {(profileBytes/1024/1024).toFixed(2)} MiB</p>
        <p>公共日历截止 <b className="mono">{status.calendarEnd}</b> · 债券 <b className="num">{status.tableCounts.bonds.toLocaleString()}</b> 只</p>
        <div className="btn-row" style={{marginTop:10,flexWrap:'wrap'}}>
          {desktopStorage&&<button type="button" className="btn small" disabled={storageBusy} onClick={()=>handleOpenDir('current')}>打开目录</button>}
          {desktopStorage&&<button type="button" className="btn small primary" disabled={storageBusy||Boolean(storageInfo?.envLocked)} onClick={handlePickAndInspect}>{storageBusy?'处理中…':'更改存储目录 / 迁移'}</button>}
          <button type="button" className="btn small" disabled={storageBusy} onClick={handleClearBrowserCache}>清理 DM 浏览器缓存</button>
        </div>
        {storageInfo?.envLocked&&<p className="sub" style={{marginTop:8}}>当前由环境变量 <code>BOND_OBS_DATA_DIR</code> 锁定，请先移除环境变量再更改。</p>}
        {showPrevious&&<div className="status-banner" style={{marginTop:10}}>
          <span>已保留原目录备份：<code className="mono">{storageInfo.previousDir}</code></span>
          <button type="button" className="btn small" disabled={storageBusy} onClick={()=>handleOpenDir('previous')}>打开旧目录</button>
        </div>}
        {preflight&&<div className="status-banner warn" role="alert" data-storage-confirm style={{marginTop:10,flexDirection:'column',alignItems:'flex-start',gap:8}}>
          <div>
            <strong>{preflight.mode==='migrate'?'确认迁移存储目录？':'确认切换到已有数据库目录？'}</strong>
            <p className="sub" style={{margin:'4px 0 0'}}>
              {preflight.mode==='migrate'
                ? <>将把当前数据库（{(preflight.dbBytes/1024/1024).toFixed(2)} MiB）与 DM 加密凭据复制到 <code>{preflight.targetDir}</code>、校验 SHA-256 后自动重启；<b>原目录将完整保留作备份</b>。</>
                : <>目标目录 <code>{preflight.targetDir}</code> 已存在数据库，将直接切换并自动重启；<b>不会覆盖目标目录或原目录数据</b>。</>}
            </p>
          </div>
          <div className="btn-row">
            <button type="button" className="btn small primary" disabled={storageBusy} onClick={handleExecuteStorageChange}>{storageBusy?'正在迁移并重启…':'确认并自动重启'}</button>
            <button type="button" className="btn small" disabled={storageBusy} onClick={()=>setPreflight(null)}>取消</button>
          </div>
        </div>}
        {storageError&&<p className="error" role="alert" style={{marginTop:8}}>{storageError}</p>}
      </>:<p>正在读取状态…</p>}</section>
    </div>
    {notice&&<div className="status-banner" role="status"><span>{notice}</span><button type="button" className="btn small" onClick={()=>setNotice('')}>知道了</button></div>}
    <DmCard adapter={adapter} onNotice={setNotice}/>
    <WindCard adapter={adapter} onTemplateOpen={()=>setTemplates(true)} onDataChanged={onDataChanged}/>
    <WindTemplateDrawer open={templates} onClose={()=>setTemplates(false)} adapter={adapter}
      onCommitted={()=>{setRevision(value=>value+1);onDataChanged?.()}}/>
    <CurveSyncActions adapter={adapter} onSynced={()=>{setRevision(value=>value+1);onDataChanged?.()}}/>
    <McpCard status={status}/>
    <section className="card"><div className="card-head" style={{flexWrap:'wrap',gap:'8px'}}><div><h2>本地数据表概览</h2><p className="sub">共 {status?Object.keys(status.tableCounts).length:12} 张表 · 中文名方便核对，英文名为 SQLite 原始表名。</p></div><button type="button" className="btn" onClick={()=>setPackages(value=>!value)}>导入 / 导出数据</button></div>
      {status&&<div className="metric-grid">{Object.entries(status.tableCounts).map(([table,count])=>{
        const meta=TABLE_META[table];
        return <div className="metric" key={table} title={meta?.desc||table}>
          <div style={{display:'flex',justifyContent:'space-between',alignItems:'baseline',gap:'6px',flexWrap:'wrap'}}>
            <span style={{fontWeight:600,fontSize:'13px',color:'var(--text)'}}>{meta?.label||table}</span>
            {meta?.source&&<span className="pill plain" style={{fontSize:'11px',padding:'1px 6px'}}>{meta.source}</span>}
          </div>
          <code className="sub" style={{fontSize:'11px',display:'block',marginTop:'2px'}}>{table}</code>
          <strong className="num" style={{marginTop:'4px',display:'block'}}>{count.toLocaleString()}</strong>
        </div>;
      })}</div>}
    </section>
    <PackageTransferDrawer open={packages} onClose={()=>setPackages(false)} adapter={adapter} dataRevision={revision} onCommitted={()=>{setRevision(value=>value+1);onDataChanged?.()}}/>
  </article>;
}
