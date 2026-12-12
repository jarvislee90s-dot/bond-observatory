import {defineConfig} from 'vite';
import {fileURLToPath} from 'node:url';

const target=process.env.BUILD_TARGET==='cloud'?'cloud':'local';
const root=fileURLToPath(new URL('.',import.meta.url));
export default defineConfig({
  server:{port:5173,strictPort:false,proxy:{'/api':{target:'http://127.0.0.1:8765',changeOrigin:false}}},
  build:{outDir:`dist-${target}`,emptyOutDir:true,target:'es2022',rollupOptions:{input:fileURLToPath(new URL(`./index.${target}.html`,import.meta.url))}},
  define:{'__BOND_OBS_BUILD_TARGET__':JSON.stringify(target)},
  resolve:{dedupe:['react','react-dom']},
  root,
});
