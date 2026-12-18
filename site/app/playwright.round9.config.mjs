import {mkdirSync,mkdtempSync} from 'node:fs';
import {fileURLToPath} from 'node:url';

const appRoot=fileURLToPath(new URL('.',import.meta.url));
const repoRoot=fileURLToPath(new URL('../../',import.meta.url));
const backendPort=process.env.BOND_OBS_ROUND9_PORT||'18949';
const webPort=process.env.BOND_OBS_ROUND9_WEB_PORT||'5174';
mkdirSync(`${repoRoot}.tmp`,{recursive:true});
const dataDir=process.env.BOND_OBS_ROUND9_DATA_DIR||mkdtempSync(`${repoRoot}.tmp/round9-`);
process.env.BOND_OBS_ROUND9_DATA_DIR=dataDir;
const backendUrl=`http://127.0.0.1:${backendPort}`,webUrl=`http://127.0.0.1:${webPort}`;

export default {
  testDir:fileURLToPath(new URL('../../tests/e2e',import.meta.url)),
  testMatch:['phase2-round9.spec.mjs','phase2-round9-real.spec.mjs'],
  timeout:90000,expect:{timeout:15000},fullyParallel:false,workers:1,reporter:'list',
  use:{baseURL:webUrl,viewport:{width:1440,height:1000},headless:true,screenshot:'only-on-failure',trace:'retain-on-failure'},
  webServer:[
    {
      command:`${repoRoot}.venv/bin/python ${repoRoot}tests/e2e/start_round9_backend.py`,
      cwd:repoRoot,
      url:`${backendUrl}/api/health`,
      reuseExistingServer:false,
      timeout:30000,
      env:{
        BOND_OBS_DATA_DIR:dataDir,BOND_OBS_OFFLINE_SOURCE:'',
        BOND_OBS_PORT:backendPort,
        BOND_OBS_TOKEN:'round9-e2e-token-0123456789abcdef',
      },
    },
    {
      command:`npm run dev -- --host 127.0.0.1 --port ${webPort} --strictPort`,
      cwd:appRoot,
      url:`${webUrl}/index.local.html`,
      reuseExistingServer:false,
      timeout:30000,
      env:{
        VITE_BOND_OBS_BASE_URL:backendUrl,
        VITE_BOND_OBS_TOKEN:'round9-e2e-token-0123456789abcdef',
      },
    },
  ],
};
