import {fileURLToPath} from 'node:url';

const appRoot=fileURLToPath(new URL('.',import.meta.url));
const repoRoot=fileURLToPath(new URL('../../',import.meta.url));
const backendPort=process.env.BOND_OBS_E2E_PORT||'18938';
const webPort=process.env.BOND_OBS_E2E_WEB_PORT||'5173';
const backendUrl=`http://127.0.0.1:${backendPort}`,webUrl=`http://127.0.0.1:${webPort}`;
export default {
  testDir:fileURLToPath(new URL('../../tests/e2e',import.meta.url)),
  testIgnore:['phase2-round9-real.spec.mjs','phase1-stress.spec.mjs','phase1-screenshots.spec.mjs','phase1-ui-screenshots.spec.mjs'],
  timeout:60000,expect:{timeout:15000},fullyParallel:false,workers:1,reporter:'list',
  use:{baseURL:webUrl,viewport:{width:1440,height:1000},headless:true,screenshot:'only-on-failure',trace:'retain-on-failure'},
  webServer:[
    {command:`${repoRoot}.venv/bin/python ${repoRoot}tests/e2e/start_backend.py`,cwd:repoRoot,url:`${backendUrl}/api/health`,reuseExistingServer:false,timeout:30000,env:{BOND_OBS_DATA_DIR:`${repoRoot}.tmp/e2e-data`,BOND_OBS_PORT:backendPort,BOND_OBS_TOKEN:'phase1-e2e-token-0123456789abcdef',BOND_OBS_OFFLINE_SOURCE:'1'}},
    {command:`npm run dev -- --host 127.0.0.1 --port ${webPort} --strictPort`,cwd:appRoot,url:`${webUrl}/index.local.html`,reuseExistingServer:false,timeout:30000,env:{VITE_BOND_OBS_BASE_URL:backendUrl,VITE_BOND_OBS_TOKEN:'phase1-e2e-token-0123456789abcdef'}},
  ],
};
