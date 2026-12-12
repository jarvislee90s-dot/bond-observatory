import React,{useEffect,useState} from 'react';
import {ThemeToggle} from '../styles/ThemeProvider.jsx';
import PackageTransferDrawer from '../components/PackageTransferDrawer.jsx';

export default function SettingsPage({adapter}){
  const [status,setStatus]=useState(null),[error,setError]=useState(''),[packages,setPackages]=useState(false),[revision,setRevision]=useState(0);
  useEffect(()=>{adapter.getSettingsStatus().then(setStatus).catch(reason=>setError(reason.message))},[adapter,revision]);
  return <article><div className="page-head"><div><h1 className="serif">设置</h1><p>界面偏好、本地数据库状态和团队数据包。</p></div></div>{error&&<p className="error" role="alert">{error}</p>}<div className="metric-grid"><section className="card"><h2>界面皮肤</h2><p className="sub">偏好在当前设备记住，图表与导出同步换色。</p><ThemeToggle/></section><section className="card"><h2>本地数据库</h2>{status?<><p className="mono">{status.dbPath}</p><p>Schema <b>v{status.schemaVersion}</b> · {(status.fileBytes/1024/1024).toFixed(2)} MiB</p><p>公共日历截止 <b className="mono">{status.calendarEnd}</b></p><p>债券 <b className="num">{status.tableCounts.bonds.toLocaleString()}</b> 只</p></>:<p>正在读取状态…</p>}</section></div><section className="card"><div className="card-head"><h2>12 表行数</h2><button className="btn" onClick={()=>setPackages(value=>!value)}>数据包导入 / 导出</button></div>{status&&<div className="metric-grid">{Object.entries(status.tableCounts).map(([table,count])=><div className="metric" key={table}><code>{table}</code><strong className="num">{count.toLocaleString()}</strong></div>)}</div>}</section><PackageTransferDrawer open={packages} onClose={()=>setPackages(false)} adapter={adapter} onCommitted={()=>setRevision(value=>value+1)}/></article>;
}
