import {assertObservatoryAdapter} from './observatoryAdapter.js';

const query=params=>{
  const search=new URLSearchParams();
  for(const [key,value] of Object.entries(params||{}))if(value!==undefined&&value!==null&&value!=='')search.set(key,String(value));
  const text=search.toString();return text?'?'+text:'';
};

async function tauriConfig(){
  const bridge=globalThis.__TAURI__?.core||globalThis.__TAURI_INTERNALS__;
  if(bridge?.invoke)return bridge.invoke('get_backend_config');
  const env=typeof import.meta.env==='object'?import.meta.env:{};
  return {baseUrl:env.VITE_BOND_OBS_BASE_URL||'',token:env.VITE_BOND_OBS_TOKEN||''};
}

export function normalizeBackendConfig(resolved){return {baseUrl:String(resolved.baseUrl||resolved.base_url||'').replace(/\/$/,''),token:resolved.token||''}}

export function createLocalApiAdapter(overrides={}){
  const fetcher=overrides.fetchImpl||globalThis.fetch?.bind(globalThis);
  if(!fetcher)throw new Error('fetch is unavailable');
  let configuration;
  const config=async()=>{
    if(!configuration)configuration=(async()=>{
      const resolved=overrides.baseUrl!==undefined?overrides:await tauriConfig();
      return normalizeBackendConfig(resolved);
    })();
    return configuration;
  };
  async function request(path,{method='GET',body,signal,headers={},blob=false}={}){
    const {baseUrl,token}=await config();
    const response=await fetcher(baseUrl+path,{method,signal,headers:{'X-Local-Token':token,...(body!==undefined&&!(body instanceof FormData)?{'Content-Type':'application/json'}:{}),...headers},body:body===undefined?undefined:body instanceof FormData?body:JSON.stringify(body)});
    if(!response.ok){let message=`HTTP ${response.status}`;try{message=(await response.json()).detail||message}catch{}throw new Error(message)}
    return blob?response.blob():response.status===204?null:response.json();
  }
  async function download(path,options){return {blob:await request(path,{...options,blob:true})};}
  return assertObservatoryAdapter({
    getMeta:()=>request('/api/observatory/meta'),
    queryBasket:params=>request('/api/observatory/basket/query',{method:'POST',body:params,signal:params?.signal}),
    listIssuers:(q='',limit=30)=>request('/api/observatory/issuers'+query({q,limit})),
    getSelection:params=>request('/api/observatory/selection',{method:'POST',body:{ids:params.ids||[],start:params.start,end:params.end,warmupDays:params.warmupDays||0,family:params.family||null,details:!!params.details},signal:params.signal}),
    getTradesPage:params=>request('/api/observatory/trades'+query({bond_code:params.bondCode,start:params.start,end:params.end,page:params.page||1,page_size:params.pageSize||100}),{signal:params.signal}),
    getSettingsStatus:()=>request('/api/settings/status'),
    listDatasetBonds:params=>request('/api/dataset/bonds'+query(params)),
    getBondTable:params=>request(`/api/dataset/bonds/${encodeURIComponent(params.bondCode)}/${encodeURIComponent(params.table)}`+query({start:params.start,end:params.end,page:params.page||1,page_size:params.pageSize||100})),
    getPublicTable:params=>request(`/api/dataset/public/${encodeURIComponent(params.table)}`+query({start:params.start,end:params.end,market:params.market,curve_id:params.curveId,page:params.page||1,page_size:params.pageSize||100})),
    deleteDataset:payload=>request('/api/dataset/delete',{method:'POST',body:payload}),
    exportDatasetCsv:params=>download(`/api/dataset/bonds/${encodeURIComponent(params.bondCode)}/export.csv`+query({table:params.table,start:params.start,end:params.end})),
    previewPackage:file=>{const body=new FormData();body.append('file',file);return request('/api/packages/preview',{method:'POST',body});},
    commitPackage:previewToken=>request('/api/packages/commit',{method:'POST',body:{preview_token:previewToken}}),
    exportPackage:payload=>download('/api/packages/export',{method:'POST',body:payload}),
    shutdown:()=>request('/api/shutdown',{method:'POST'}),
  });
}

export const localApiAdapter=createLocalApiAdapter();
export default localApiAdapter;
