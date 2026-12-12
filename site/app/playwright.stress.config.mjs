import base from './playwright.config.mjs';
import {fileURLToPath} from 'node:url';

const repoRoot=fileURLToPath(new URL('../../',import.meta.url));
const webServer=base.webServer.map((server,index)=>index===0?{...server,env:{...server.env,BOND_OBS_E2E_STRESS_DB:process.env.BOND_OBS_E2E_STRESS_DB||`${repoRoot}.tmp/stress_50k.sqlite`}}:server);
export default {...base,testMatch:'phase1-stress.spec.mjs',testIgnore:undefined,webServer};
