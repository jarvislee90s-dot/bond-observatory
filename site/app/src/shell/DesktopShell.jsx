import React,{useCallback,useEffect,useRef,useState} from 'react';
import DashboardContent from '../content/dashboard/DashboardContent.jsx';
import DatasetBrowserPage from '../pages/DatasetBrowserPage.jsx';
import SettingsPage from '../pages/SettingsPage.jsx';
import ImportPage from '../pages/ImportPage.jsx';
import WorkspacesPage from '../pages/WorkspacesPage.jsx';
import {localApiAdapter} from '../adapters/localApiAdapter.js';
import {ThemeToggle} from '../styles/ThemeProvider.jsx';
import {isTerminal,useActivePlan,useImportPlan} from './useImportPlan.js';
import brandIcon from '../assets/bond-observatory-icon.svg';

const NAV=[['dashboard','分析看板'],['workspaces','自选方案'],['import','数据导入'],['dataset','数据集浏览器'],['settings','设置']];
const OPEN_STATUSES=['PAUSED_USER','PAUSED_CAPTCHA','COMPLETED','ABANDONED'];

export default function DesktopShell({adapter=localApiAdapter,extraNavSlot=null,dataEpoch=0}){
  const [page,setPage]=useState('dashboard'),[status,setStatus]=useState(null),[statusRevision,setStatusRevision]=useState(0);
  const [planId,setPlanId]=useState('');
  const [dataRevision,setDataRevision]=useState(0);
  const [pendingWorkspace,setPendingWorkspace]=useState(null);
  const [workspaceSyncEvent,setWorkspaceSyncEvent]=useState(null);
  const workspaceSyncSeq=useRef(0);
  const onWorkspaceConsumed=useCallback(()=>setPendingWorkspace(null),[]);
  const onWorkspaceUpdated=useCallback(ws=>{
    if(!ws?.id)return;
    workspaceSyncSeq.current+=1;
    setWorkspaceSyncEvent({seq:workspaceSyncSeq.current,type:'updated',id:ws.id,workspace:ws});
  },[]);
  const onWorkspaceDeleted=useCallback(id=>{
    if(!id)return;
    workspaceSyncSeq.current+=1;
    setWorkspaceSyncEvent({seq:workspaceSyncSeq.current,type:'deleted',id});
  },[]);
  const statusRequest=useRef(0);
  const notified=useRef(new Map());
  const lastStatus=useRef('');
  const revision=(Number(dataEpoch)||0)+dataRevision;
  useEffect(()=>{let live=true,timer;const seq=++statusRequest.current;async function status(){for(let attempt=0;attempt<40&&live;attempt++){try{const value=await adapter.getSettingsStatus();if(live&&seq===statusRequest.current)setStatus(value);return}catch{if(!live)return;await new Promise(resolve=>{timer=setTimeout(resolve,250)})}}}status();return()=>{live=false;clearTimeout(timer)}},[adapter,page,statusRevision,revision]);
  const refreshStatus=useCallback(()=>setStatusRevision(value=>value+1),[]);
  const {active,error:activeError,refresh:refreshActive,setActive,checked:activeChecked}=useActivePlan({adapter});
  // If the backend reports an open plan and the shell has no observer yet, observe it by ID.
  useEffect(()=>{
    if(active?.plan_id&&!planId&&!isTerminal(active.status))setPlanId(active.plan_id);
  },[active,planId]);
  // Stable terminal callback: never recreated by render so the observer does not restart.
  const onPlanTerminal=useCallback(value=>{
    setActive(null);refreshActive();refreshStatus();
    const key=value.plan_id+':'+value.items.map(item=>item.bond_code+':'+item.status).join(',');
    if(lastStatus.current!==key){lastStatus.current=key;setDataRevision(current=>current+1)}
  },[refreshActive,refreshStatus,setActive]);
  const {plan,error:planError,refresh:refreshPlan}=useImportPlan({adapter,planId,onTerminal:onPlanTerminal});
  // Keep the banner's live status synchronized with the polled snapshot while running/paused.
  useEffect(()=>{
    if(!plan)return;
    if(!isTerminal(plan.status))setActive(plan);
  },[plan,setActive]);
  // Per-bond success notifications: only a newly DONE item (or a real state change) bumps the
  // shared data revision, so unchanged/duplicate snapshots cause zero extra queries.
  useEffect(()=>{
    if(!plan)return;
    let changed=false;
    for(const item of plan.items||[]){
      if(item.status!=='DONE')continue;
      const key=`${plan.plan_id}:${item.bond_code}`;
      if(notified.current.get(key)===item.checkpoint_json)continue;
      notified.current.set(key,item.checkpoint_json);
      // Only a commit with actual changed business tables triggers invalidation; an empty
      // or duplicate snapshot must cause zero extra queries.
      try{
        const checkpoint=JSON.parse(item.checkpoint_json||'{}');
        const tables=Array.isArray(checkpoint.changed_tables)?checkpoint.changed_tables:[];
        if(tables.length)changed=true;
      }catch{changed=true}
    }
    const statusKey=`${plan.plan_id}:${plan.status}:${plan.completed_bonds}:${plan.failed_bonds}`;
    if(lastStatus.current!==statusKey){
      lastStatus.current=statusKey;
      if(changed||OPEN_STATUSES.includes(plan.status)){
        setDataRevision(value=>value+1);refreshStatus();
      }
    } else if(changed){setDataRevision(value=>value+1);refreshStatus()}
  },[plan,refreshStatus]);
  // The banner is visible on any page so a run can be returned to; sidebar import gets a dot.
  const openPlan=active&&!isTerminal(active.status)?active:null;
  const activeRunning=openPlan&&openPlan.status==='RUNNING';
  return <div className="app-shell"><aside className="app-sidebar" aria-label="主导航"><div><div className="app-brand"><img className="brand-orb" src={brandIcon} alt="" /><span>Bond Observatory</span></div><nav className="app-nav">{NAV.map(([key,label])=><button type="button" data-nav-item={key} key={key} aria-current={page===key?'page':undefined} onClick={()=>setPage(key)}>{label}{key==='import'&&openPlan&&<span className="nav-status-dot" data-import-running={activeRunning?'true':'paused'} aria-label={activeRunning?'采集执行中':'待处理采集任务'}>●</span>}</button>)}{extraNavSlot}</nav></div><div className="sidebar-footer"><ThemeToggle/><div className="local-status"><span>本地库</span><span className="num">{status?`${status.tableCounts.bonds.toLocaleString()} 券`:'连接中'}</span></div></div></aside><main className="app-main">{page!=='import'&&openPlan&&<div className="status-banner warn shell-plan-banner" role="status" data-shell-plan-banner><span>{openPlan.status==='DRAFT'?'存在尚未执行的导入方案':openPlan.status==='PAUSED_CAPTCHA'?'导入方案等待人工验证':'导入方案正在执行或已暂停'} · {openPlan.summary?`写入 ${openPlan.summary.written_bonds??0} · 跳过 ${openPlan.summary.skipped_bonds??0}${openPlan.summary.failed_bonds?` · 失败 ${openPlan.summary.failed_bonds}`:''}`:`已推进 ${openPlan.completed_bonds}/${openPlan.total_bonds}`}</span><button type="button" className="btn small" onClick={()=>setPage('import')}>返回在途方案</button></div>}<div hidden={page!=='dashboard'}><div className="page-head"><div><h1 className="serif">分析看板</h1><p>本地 SQLite 按需分页 · 原生 SVG 投研分析</p></div></div><DashboardContent adapter={adapter} dataRevision={revision} pendingWorkspace={pendingWorkspace} onWorkspaceConsumed={onWorkspaceConsumed} workspaceSyncEvent={workspaceSyncEvent}/></div>{page==='workspaces'&&<WorkspacesPage adapter={adapter} onLoadWorkspace={(ws)=>{setPendingWorkspace(ws);setPage('dashboard');}} onWorkspaceUpdated={onWorkspaceUpdated} onWorkspaceDeleted={onWorkspaceDeleted}/>}{page==='import'&&<ImportPage adapter={adapter} onDataChanged={refreshStatus} dataRevision={revision} shellPlanId={planId} setShellPlanId={setPlanId} shellPlan={plan} shellPlanError={planError} refreshShellPlan={refreshPlan} shellActive={active} shellActiveError={activeError} shellActiveChecked={activeChecked} shellRefreshActive={refreshActive} shellSetActive={setActive}/>} {page==='dataset'&&<DatasetBrowserPage adapter={adapter} onDataChanged={refreshStatus} externalRevision={revision}/>} {page==='settings'&&<SettingsPage adapter={adapter} onDataChanged={refreshStatus} externalRevision={revision}/>}</main></div>;
}
