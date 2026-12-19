import test from 'node:test';
import assert from 'node:assert/strict';
import React from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {createServer} from 'vite';
import {fileURLToPath} from 'node:url';
import {normalizeTheme,applyTheme} from '../src/styles/themeState.js';


test('theme default, persistence and invalid fallback',()=>{
  const values=new Map();
  const storage={getItem:key=>values.get(key)||null,setItem:(key,value)=>values.set(key,value)};
  const documentElement={dataset:{}};
  assert.equal(normalizeTheme(undefined),'claude-paper');
  assert.equal(applyTheme('codex-crisp',{documentElement,storage}),'codex-crisp');
  assert.equal(documentElement.dataset.theme,'codex-crisp');
  assert.equal(storage.getItem('bo_theme'),'codex-crisp');
  assert.equal(applyTheme('invalid',{documentElement,storage}),'claude-paper');
});

async function withServer(run) {
  const server=await createServer({root:fileURLToPath(new URL('..',import.meta.url)),logLevel:'silent',server:{middlewareMode:true},appType:'custom'});
  try{return await run(server)}finally{await server.close()}
}

test('desktop shell has exactly five navigation items and no extra slot by default',async()=>{
  await withServer(async server=>{
    const {default:DesktopShell}=await server.ssrLoadModule('/src/shell/DesktopShell.jsx');
    const adapter={getSettingsStatus:async()=>({tableCounts:{bonds:24}})};
    const html=renderToStaticMarkup(React.createElement(DesktopShell,{adapter}));
    const navItems=[...html.matchAll(/data-nav-item="([^"]+)"/g)].map(m=>m[1]);
    assert.deepEqual(navItems,['dashboard','workspaces','import','dataset','settings']);
    for(const label of ['分析看板','自选方案','数据导入','数据集浏览器','设置'])assert.ok(html.includes(label));
    assert.ok(!html.includes('data-extra-nav'));
    assert.ok(!html.includes('⌘K')&&!html.includes('Ctrl+K'));
    assert.ok(!/sim-bar|tier-legend|class="tier"/.test(html));
    const withSlot=renderToStaticMarkup(React.createElement(DesktopShell,{adapter,extraNavSlot:React.createElement('button',{'data-extra-nav':true},'Extra')}));
    assert.ok(withSlot.includes('data-extra-nav'));
  });
});

test('cloud shell has no sidebar and renders the dashboard directly',async()=>{
  await withServer(async server=>{
    const {default:CloudShell}=await server.ssrLoadModule('/src/shell/CloudShell.jsx');
    const {cloudPlaceholderAdapter}=await import('../src/adapters/cloudPlaceholderAdapter.js');
    const html=renderToStaticMarkup(React.createElement(CloudShell,{adapter:cloudPlaceholderAdapter}));
    assert.ok(!html.includes('<aside'));
    assert.ok(html.includes('data-cloud-shell'));
    assert.ok(html.includes('正在读取本地目录与样本元数据'));
  });
});
