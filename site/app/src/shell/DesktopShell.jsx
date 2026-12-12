import React,{useEffect,useState} from 'react';
import DashboardContent from '../content/dashboard/DashboardContent.jsx';
import DatasetBrowserPage from '../pages/DatasetBrowserPage.jsx';
import SettingsPage from '../pages/SettingsPage.jsx';
import {localApiAdapter} from '../adapters/localApiAdapter.js';
import {ThemeToggle} from '../styles/ThemeProvider.jsx';

const NAV=[['dashboard','分析看板'],['import','数据导入'],['dataset','数据集浏览器'],['settings','设置']];
function ImportPlaceholder({onBrowse}){return <article><div className="page-head"><div><h1 className="serif">数据导入</h1><p>阶段一复用内置样本与本地数据包，不连接外部采集源。</p></div></div><section className="card empty-state"><h2>外部采集将在后续阶段开放</h2><p>当前可通过经过完整性预检的 .xlsx / .sqlite 数据包导入团队数据；不会显示虚假的任务进度或日志。</p><button className="btn primary" onClick={onBrowse}>打开数据集浏览器</button></section></article>}
export default function DesktopShell({adapter=localApiAdapter,extraNavSlot=null}){
  const [page,setPage]=useState('dashboard'),[status,setStatus]=useState(null);
  useEffect(()=>{let live=true,timer;async function status(){for(let attempt=0;attempt<40&&live;attempt++){try{const value=await adapter.getSettingsStatus();if(live)setStatus(value);return}catch{if(!live)return;await new Promise(resolve=>{timer=setTimeout(resolve,250)})}}}status();return()=>{live=false;clearTimeout(timer)}},[adapter,page]);
  return <div className="app-shell"><aside className="app-sidebar" aria-label="主导航"><div><div className="app-brand"><span className="brand-orb"/><span>Bond Observatory</span></div><nav className="app-nav">{NAV.map(([key,label])=><button type="button" data-nav-item={key} key={key} aria-current={page===key?'page':undefined} onClick={()=>setPage(key)}>{label}</button>)}{extraNavSlot}</nav></div><div className="sidebar-footer"><ThemeToggle/><div className="local-status"><span>本地库</span><span className="num">{status?`${status.tableCounts.bonds.toLocaleString()} 券`:'连接中'}</span></div></div></aside><main className="app-main">{page==='dashboard'&&<><div className="page-head"><div><h1 className="serif">分析看板</h1><p>本地 SQLite 按需分页 · 原生 SVG 投研分析</p></div></div><DashboardContent adapter={adapter}/></>}{page==='import'&&<ImportPlaceholder onBrowse={()=>setPage('dataset')}/>} {page==='dataset'&&<DatasetBrowserPage adapter={adapter}/>} {page==='settings'&&<SettingsPage adapter={adapter}/>}</main></div>;
}
