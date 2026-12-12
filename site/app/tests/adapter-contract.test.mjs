import test from 'node:test';
import assert from 'node:assert/strict';
import {assertObservatoryAdapter} from '../src/adapters/observatoryAdapter.js';
import {createLocalApiAdapter,normalizeBackendConfig} from '../src/adapters/localApiAdapter.js';
import {cloudPlaceholderAdapter} from '../src/adapters/cloudPlaceholderAdapter.js';


test('both adapters expose the five asynchronous methods',()=>{
  const local=createLocalApiAdapter({baseUrl:'http://127.0.0.1:8765',token:'test',fetchImpl:async()=>({ok:true,json:async()=>({})})});
  for(const adapter of [local,cloudPlaceholderAdapter]) {
    assertObservatoryAdapter(adapter);
    for(const method of ['getMeta','queryBasket','listIssuers','getSelection','getTradesPage']) {
      const args=method==='queryBasket'||method==='getSelection'||method==='getTradesPage'?[{}]:method==='listIssuers'?['',30]:[];
      assert.ok(adapter[method](...args) instanceof Promise,method);
    }
  }
});

test('Tauri backend config accepts camelCase and legacy snake_case payloads',()=>{
  assert.deepEqual(normalizeBackendConfig({baseUrl:'http://127.0.0.1:1234/',token:'a'}),{baseUrl:'http://127.0.0.1:1234',token:'a'});
  assert.deepEqual(normalizeBackendConfig({base_url:'http://127.0.0.1:5678',token:'b'}),{baseUrl:'http://127.0.0.1:5678',token:'b'});
});

test('cloud placeholder returns complete empty read-only structures',async()=>{
  const selection=await cloudPlaceholderAdapter.getSelection({});
  for(const key of ['observations','quantities','curveNodes','calendar','closedCalendar','sourceRows'])assert.deepEqual(selection[key],Array.isArray(selection[key])?[]:selection[key]);
  assert.deepEqual(selection.coverageAlerts,{approxOutstanding:[],missingWindInterbank:[]});
  assert.deepEqual(await cloudPlaceholderAdapter.queryBasket({}),{total:0,page:1,page_size:50,items:[],facets:{markets:[],categories:[],bondTypes:[]}});
});

test('local trade pagination maps the public contract to snake case query parameters',async()=>{
  let requested='';
  const local=createLocalApiAdapter({baseUrl:'http://local.test',token:'secret',fetchImpl:async url=>{requested=url;return {ok:true,json:async()=>({items:[]})}}});
  await local.getTradesPage({bondCode:'148775.SZ',start:'2026-01-01',end:'2026-02-01',page:2,pageSize:100});
  assert.ok(requested.includes('bond_code=148775.SZ'));
  assert.ok(requested.includes('page=2'));
  assert.ok(requested.includes('page_size=100'));
});
