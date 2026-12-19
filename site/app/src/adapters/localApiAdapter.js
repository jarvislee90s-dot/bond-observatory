import {assertObservatoryAdapter} from './observatoryAdapter.js';

const query=params=>{
  const search=new URLSearchParams();
  for(const [key,value] of Object.entries(params||{}))if(value!==undefined&&value!==null&&value!=='')search.set(key,String(value));
  const text=search.toString();return text?'?'+text:'';
};

function tauriBridge(){
  return globalThis.__TAURI__?.core||globalThis.__TAURI_INTERNALS__||null;
}

async function tauriConfig(){
  const bridge=tauriBridge();
  if(bridge?.invoke)return bridge.invoke('get_backend_config');
  const env=typeof import.meta.env==='object'?import.meta.env:{};
  return {baseUrl:env.VITE_BOND_OBS_BASE_URL||'',token:env.VITE_BOND_OBS_TOKEN||''};
}

function invokeDesktop(command,args){
  const bridge=tauriBridge();
  if(!bridge?.invoke)throw new Error('仅桌面端支持本地存储目录管理');
  return bridge.invoke(command,args);
}

export function normalizeBackendConfig(resolved){return {baseUrl:String(resolved.baseUrl||resolved.base_url||'').replace(/\/$/,''),token:resolved.token||''}}

export function createLocalApiAdapter(overrides={}){
  const fetcher=overrides.fetchImpl||globalThis.fetch?.bind(globalThis);
  if(!fetcher)throw new Error('fetch is unavailable');
  let configuration;
  const config=async()=>{
    if(!configuration)configuration=(async()=>{
      const resolved=overrides.baseUrl!==undefined?overrides:await tauriConfig();
      const normalized=normalizeBackendConfig(resolved);
      globalThis.__BOND_OBS_BACKEND__=normalized;
      return normalized;
    })();
    return configuration;
  };
  async function request(path,{method='GET',body,signal,headers={},blob=false}={}){
    const {baseUrl,token}=await config();
    const response=await fetcher(baseUrl+path,{method,signal,headers:{'X-Local-Token':token,...(body!==undefined&&!(body instanceof FormData)?{'Content-Type':'application/json'}:{}),...headers},body:body===undefined?undefined:body instanceof FormData?body:JSON.stringify(body)});
    if(!response.ok){
      let message=`HTTP ${response.status}`,detail;
      try{const payload=await response.json();detail=payload?.detail??payload;message=typeof detail==='string'?detail:(detail?.message||message)}catch{}
      const error=new Error(message);
      // The UI must distinguish 409 (single active plan / state conflict) from transport
      // failures, and needs the structured detail (UNVERIFIED_NEW_BONDS, plan_id, reason).
      error.status=response.status;
      error.detail=detail;
      throw error;
    }
    return blob?response.blob():response.status===204?null:response.json();
  }
  async function download(path,options){return {blob:await request(path,{...options,blob:true})};}
  // Publish the resolved origin/token for diagnostics and E2E tooling. It contains only the
  // loopback origin and the per-launch local token, both of which the page already holds.
  config().then(value=>{globalThis.__BOND_OBS_BACKEND__=value}).catch(()=>{});
  return assertObservatoryAdapter({
    getMeta:()=>request('/api/observatory/meta'),
    queryBasket:params=>request('/api/observatory/basket/query',{method:'POST',body:params,signal:params?.signal}),
    listIssuers:(q='',limit=30)=>request('/api/observatory/issuers'+query({q,limit})),
    getSelection:params=>request('/api/observatory/selection',{method:'POST',body:{ids:params.ids||[],start:params.start,end:params.end,warmupDays:params.warmupDays||0,family:params.family||null,details:!!params.details},signal:params.signal}),
    getTradesPage:params=>request('/api/observatory/trades'+query({bond_code:params.bondCode,start:params.start,end:params.end,page:params.page||1,page_size:params.pageSize||100}),{signal:params.signal}),
    getSettingsStatus:()=>request('/api/settings/status'),
    listDatasetBonds:params=>request('/api/dataset/bonds'+query(params)),
    getExportScope:params=>request('/api/dataset/export-scope'+query(params)),
    // Phase 2: import planning and execution
    searchDmIssuers:(payload,options={})=>request('/api/import/search/issuers',{method:'POST',body:payload,signal:options.signal}),
    searchDmBonds:(payload,options={})=>request('/api/import/search/bonds',{method:'POST',body:payload,signal:options.signal}),
    pruneSelectionToken:payload=>request('/api/import/selection-token/prune',{method:'POST',body:payload}),
    enrichImportBonds:payload=>request('/api/import/enrich',{method:'POST',body:payload}),
    estimateImport:(payload,options={})=>request('/api/import/estimate',{method:'POST',body:payload,signal:options.signal}),
    createImportPlan:payload=>request('/api/import/plans',{method:'POST',body:payload}),
    getLatestImportResult:()=>request('/api/import/plans/latest-result'),
    getActiveImportPlan:()=>request('/api/import/plans/active'),
    getImportPlan:planId=>request(`/api/import/plans/${encodeURIComponent(planId)}`),
    startImportPlan:planId=>request(`/api/import/plans/${encodeURIComponent(planId)}/start`,{method:'POST'}),
    pauseImportPlan:planId=>request(`/api/import/plans/${encodeURIComponent(planId)}/pause`,{method:'POST'}),
    resumeImportPlan:planId=>request(`/api/import/plans/${encodeURIComponent(planId)}/resume`,{method:'POST'}),
    retryFailedImport:planId=>request(`/api/import/plans/${encodeURIComponent(planId)}/retry-failed`,{method:'POST'}),
    abandonImportPlan:planId=>request(`/api/import/plans/${encodeURIComponent(planId)}/abandon`,{method:'POST'}),
    executeImportPlan:planId=>request(`/api/import/plans/${encodeURIComponent(planId)}/execute`,{method:'POST',body:{}}),
    getDmStatus:()=>request('/api/settings/dm'),
    saveDmCredentials:payload=>request('/api/settings/dm/credentials',{method:'POST',body:payload}),
    clearDmCredentials:()=>request('/api/settings/dm/credentials',{method:'DELETE'}),
    testDmConnection:(options={})=>request('/api/settings/dm/test'+query({allow_visible:options.allowVisible?'true':''}),{method:'POST'}),
    startDmAuthBrowser:()=>request('/api/settings/dm/auth-browser',{method:'POST'}),
    getDmAuthBrowser:()=>request('/api/settings/dm/auth-browser'),
    completeDmAuthBrowser:()=>request('/api/settings/dm/auth-browser/complete',{method:'POST'}),
    cancelDmAuthBrowser:()=>request('/api/settings/dm/auth-browser',{method:'DELETE'}),
    getWindStatus:(options={})=>request('/api/settings/wind'+query({probe:options.probe?'true':''})),
    getProviderStatus:()=>request('/api/settings/providers'),
    downloadWindTemplate:format=>download('/api/import/wind-template/download'+query({format})),
    validateWindTemplate:file=>{const body=new FormData();body.append('file',file);return request('/api/import/wind-template/validate',{method:'POST',body});},
    commitWindTemplate:previewToken=>request('/api/import/wind-template/commit',{method:'POST',body:{preview_token:previewToken}}),
    cancelWindTemplatePreview:()=>request('/api/import/wind-template/preview',{method:'DELETE'}),
    syncCurves:payload=>request('/api/import/curves/sync',{method:'POST',body:payload||{}}),
    getTableBounds:params=>request('/api/dataset/table-bounds'+query({table:params.table,bond_code:params.bondCode})),
    getBondTable:params=>request(`/api/dataset/bonds/${encodeURIComponent(params.bondCode)}/${encodeURIComponent(params.table)}`+query({start:params.start,end:params.end,page:params.page||1,page_size:params.pageSize||100})),
    getPublicTable:params=>request(`/api/dataset/public/${encodeURIComponent(params.table)}`+query({start:params.start,end:params.end,market:params.market,curve_id:params.curveId,page:params.page||1,page_size:params.pageSize||100})),
    deleteDataset:payload=>request('/api/dataset/delete',{method:'POST',body:payload}),
    exportDatasetCsv:params=>download(`/api/dataset/bonds/${encodeURIComponent(params.bondCode)}/export.csv`+query({table:params.table,start:params.start,end:params.end})),
    previewPackage:file=>{const body=new FormData();body.append('file',file);return request('/api/packages/preview',{method:'POST',body});},
    commitPackage:previewToken=>request('/api/packages/commit',{method:'POST',body:{preview_token:previewToken}}),
    exportPackage:payload=>download('/api/packages/export',{method:'POST',body:payload}),
    hasDesktopStorage:()=>Boolean(tauriBridge()?.invoke),
    getStorageInfo:()=>tauriBridge()?.invoke?tauriBridge().invoke('get_storage_info'):Promise.resolve(null),
    pickStorageDirectory:()=>invokeDesktop('pick_storage_directory'),
    inspectStorageTarget:targetDir=>invokeDesktop('inspect_storage_target',{targetDir}),
    executeStorageChange:async(targetDir,expectedMode)=>{
      try{
        return await invokeDesktop('execute_storage_change',{targetDir,expectedMode});
      }catch(error){
        // On migration failure Rust restarts the sidecar on a new ephemeral port and token;
        // drop the cached endpoint so subsequent requests re-fetch get_backend_config.
        configuration=undefined;
        throw error;
      }
    },
    openStorageDir:which=>invokeDesktop('open_storage_dir',{which}),
    saveExportFile:async(defaultName,blob)=>{
      if(!tauriBridge()?.invoke)return {mode:'web',path:null,cancelled:false};
      const buffer=await blob.arrayBuffer();
      const saved=await invokeDesktop('save_export_file',{defaultName,data:Array.from(new Uint8Array(buffer))});
      return saved?{mode:'desktop',path:saved,cancelled:false}:{mode:'desktop',path:null,cancelled:true};
    },
    revealFileInFolder:path=>invokeDesktop('reveal_file_in_folder',{path}),
    clearBrowserCache:()=>request('/api/settings/storage/clear-browser-cache',{method:'POST'}),
    // Phase 4: saved workspace snapshots
    listWorkspaces:()=>request('/api/workspaces'),
    createWorkspace:payload=>request('/api/workspaces',{method:'POST',body:payload}),
    updateWorkspace:(id,payload)=>request(`/api/workspaces/${encodeURIComponent(id)}`,{method:'PUT',body:payload}),
    deleteWorkspace:id=>request(`/api/workspaces/${encodeURIComponent(id)}`,{method:'DELETE'}),
    importWorkspace:file=>{const body=new FormData();body.append('file',file);return request('/api/workspaces/import',{method:'POST',body});},
    shutdown:()=>request('/api/shutdown',{method:'POST'}),
  });
}

export const localApiAdapter=createLocalApiAdapter();
export default localApiAdapter;
