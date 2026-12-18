import {defineConfig} from 'vite';
import {fileURLToPath} from 'node:url';

// `npm run build:local|build:cloud` passes --mode (desktop|cloud) so the same
// script works in cmd.exe, PowerShell, POSIX shells and CI without inline
// environment prefixes. The default and dev modes stay on the local shell.
const buildTarget=(mode)=>mode==='cloud'?'cloud':'local';

export default defineConfig(({mode})=>{
  const target=buildTarget(mode);
  const root=fileURLToPath(new URL('.',import.meta.url));
  // The local build also ships the standalone control reference page; the cloud
  // bundle stays limited to its own entry so no local-only artifact leaks there.
  const input=target==='cloud'
    ?{main:fileURLToPath(new URL('./index.cloud.html',import.meta.url))}
    :{main:fileURLToPath(new URL('./index.local.html',import.meta.url)),controls:fileURLToPath(new URL('./controls-reference.html',import.meta.url))};
  return {
    server:{port:5173,strictPort:false,proxy:{'/api':{target:'http://127.0.0.1:8765',changeOrigin:false}}},
    build:{outDir:`dist-${target}`,emptyOutDir:true,target:'es2022',rollupOptions:{input}},
    define:{'__BOND_OBS_BUILD_TARGET__':JSON.stringify(target)},
    resolve:{dedupe:['react','react-dom']},
    root,
  };
});
