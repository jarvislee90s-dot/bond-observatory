import React,{useEffect,useMemo,useRef,useState} from 'react';
import PackageTransferDrawer from '../components/PackageTransferDrawer.jsx';
import DeleteConfirmModal from '../components/DeleteConfirmModal.jsx';

const BOND_TABS=[['dm_valuations','每日估值'],['dm_trades','逐笔成交'],['wind_interbank_daily','Wind 银行间日量价'],['dm_exchange_daily','DM 交易所日量价'],['historical_outstanding','历史存量'],['bonds','基本要素']];
const PUBLIC_TABS=[['market_calendar','交易日历'],['curve_registry','曲线登记'],['benchmark_curves','基准曲线']];
const MARKETS=['IB','SH','SZ','BJ'];
const PAGE_SIZE=50;
const DETAIL_PAGE_SIZE=100;

function display(value,row,column){
  if(value===null||value===undefined)return '—';
  if(column==='fetch_status'&&value==='NO_TRADE')return 'NO_TRADE（已查无成交）';
  if(typeof value==='number')return value.toLocaleString('zh-CN',{maximumFractionDigits:6});
  return String(value);
}

function RawTable({result,table}){
  if(!result)return <p className="loading">明细加载中…</p>;
  const columns=[...new Set(result.items.flatMap(Object.keys))];
  return <>
    <div className="table-scroll"><table data-raw-table={table}>
      <thead><tr>{columns.map(column=><th key={column}><code>{column}</code></th>)}</tr></thead>
      <tbody>{result.items.map((row,index)=><tr key={index}>{columns.map(column=><td className={typeof row[column]==='number'?'num':undefined} key={column}>{display(row[column],row,column)}</td>)}</tr>)}</tbody>
    </table></div>
    {!result.items.length&&<p>当前筛选无记录。</p>}
    <p className="sub">共 {result.total.toLocaleString()} 行 · 第 {result.page} 页</p>
  </>;
}

function BondDirectory({items,total,page,search,market,coverage,selectedCodes,onSearch,onMarket,onCoverage,onToggle,onOpen,onPage}){
  const pages=Math.max(1,Math.ceil((total||0)/PAGE_SIZE));
  return <section className="card">
    <div className="toolbar">
      <input aria-label="搜索本地债券" value={search} onChange={event=>onSearch(event.target.value)} placeholder="代码 / 简称 / 发行人"/>
      <select aria-label="市场筛选" value={market} onChange={event=>onMarket(event.target.value)}><option value="">全部市场</option>{MARKETS.map(value=><option key={value}>{value}</option>)}</select>
      <select aria-label="口径筛选" value={coverage} onChange={event=>onCoverage(event.target.value)}><option value="">全部口径</option><option value="approx">DM 近似存量</option><option value="missing_wind">缺 Wind 银行间</option></select>
      <span className="sub">共 {total??'—'} 只 · {PAGE_SIZE} 条/页</span>
    </div>
    <div className="table-scroll"><table>
      <thead><tr><th>选择</th><th>代码</th><th>简称</th><th>发行人</th><th>市场</th><th>成交天数</th><th>数据口径</th></tr></thead>
      <tbody>{items.map(item=><tr key={item.id}>
        <td><input aria-label={`选择 ${item.id}`} type="checkbox" checked={selectedCodes.includes(item.id)} onChange={event=>onToggle(item.id,event.target.checked)}/></td>
        <td><button className="btn mono" onClick={()=>onOpen(item.id)}>{item.id}</button></td>
        <td>{item.name}</td><td>{item.issuer}</td><td>{item.market}</td>
        <td className="num">{item.liquidity?.tradeDays??0}</td>
        <td><span className={item.coverage?.hasApproxOutstanding?'pill warn':'pill ok'}>{item.coverageLabel}</span></td>
      </tr>)}</tbody>
    </table></div>
    <div className="bo-controls">
      <button className="btn" disabled={page<=1} onClick={()=>onPage(page-1)}>上一页</button>
      <span>{page} / {pages}</span>
      <button className="btn" disabled={page>=pages} onClick={()=>onPage(page+1)}>下一页</button>
    </div>
  </section>;
}

function TableTabs({view,bondTab,publicTab,hasBond,onBondTab,onPublicTab}){
  if(view==='bonds'){
    return BOND_TABS.map(([key,label])=><button key={key} aria-pressed={bondTab===key} disabled={!hasBond} onClick={()=>onBondTab(key)}>{label}</button>);
  }
  return PUBLIC_TABS.map(([key,label])=><button key={key} aria-pressed={publicTab===key} onClick={()=>onPublicTab(key)}>{label}</button>);
}

function DetailControls({view,activeCode,table,draftDates,onDraft,onApplyDates,onExport}){
  return <>
    <div className="bo-controls">
      <label>开始<input aria-label="明细开始日期" type="date" value={draftDates.start} onChange={event=>onDraft('start',event.target.value)}/></label>
      <label>结束<input aria-label="明细结束日期" type="date" value={draftDates.end} onChange={event=>onDraft('end',event.target.value)}/></label>
      <button className="btn" onClick={onApplyDates}>按日期过滤</button>
      {view==='bonds'&&activeCode&&<button className="btn" onClick={onExport}>导出当前表 CSV</button>}
      <span className="sub">当前明细表：<code>{table}</code></span>
    </div>
  </>;
}

function DetailPager({detail,detailPage,onPage}){
  return <div className="bo-controls">
    <button className="btn" disabled={detailPage<=1} onClick={()=>onPage(detailPage-1)}>上一页明细</button>
    <button className="btn" disabled={!detail||detailPage*DETAIL_PAGE_SIZE>=detail.total} onClick={()=>onPage(detailPage+1)}>下一页明细</button>
  </div>;
}

export default function DatasetBrowserPage({adapter}){
  const [view,setView]=useState('bonds');
  const [result,setResult]=useState(null);
  const [error,setError]=useState('');
  const [search,setSearch]=useState('');
  const [debouncedSearch,setDebouncedSearch]=useState('');
  const [market,setMarket]=useState('');
  const [coverage,setCoverage]=useState('');
  const [page,setPage]=useState(1);
  const [refresh,setRefresh]=useState(0);
  const [selectedCodes,setSelectedCodes]=useState([]);
  const [activeCode,setActiveCode]=useState('');
  const [bondTab,setBondTab]=useState('dm_valuations');
  const [publicTab,setPublicTab]=useState('market_calendar');
  const [detail,setDetail]=useState(null);
  const [detailPage,setDetailPage]=useState(1);
  const [draftDates,setDraftDates]=useState({start:'',end:''});
  const [dates,setDates]=useState({start:'',end:''});
  const [deleteMode,setDeleteMode]=useState('bond');
  const [confirm,setConfirm]=useState(false);
  const [busy,setBusy]=useState(false);
  const [packageOpen,setPackageOpen]=useState(false);
  const [listLoading,setListLoading]=useState(false);
  const [detailLoading,setDetailLoading]=useState(false);
  // Monotonic request serials: a delayed response for a previous search/bond/date must not
  // repaint the table after the user has moved on.
  const bondRequest=useRef(0);
  const detailRequest=useRef(0);

  useEffect(()=>{
    const timer=setTimeout(()=>{setDebouncedSearch(search.trim());setPage(1)},250);
    return()=>clearTimeout(timer);
  },[search]);

  useEffect(()=>{
    const seq=++bondRequest.current;
    let live=true;
    setListLoading(true);
    adapter.listDatasetBonds({q:debouncedSearch,market,coverage,page,page_size:PAGE_SIZE})
      .then(value=>{if(live&&seq===bondRequest.current)setResult(value)})
      .catch(reason=>{if(live&&seq===bondRequest.current)setError(reason.message||'债券目录读取失败')})
      .finally(()=>{if(live&&seq===bondRequest.current)setListLoading(false)});
    return()=>{live=false};
  },[adapter,debouncedSearch,market,coverage,page,refresh]);

  const table=view==='bonds'?bondTab:publicTab;

  useEffect(()=>{
    if(view==='bonds'&&!activeCode){
      detailRequest.current+=1;
      setDetail(null);
      setDetailLoading(false);
      return undefined;
    }
    const seq=++detailRequest.current;
    let live=true;
    setDetail(null);
    setDetailLoading(true);
    const call=view==='bonds'
      ? adapter.getBondTable({bondCode:activeCode,table,start:dates.start,end:dates.end,page:detailPage,pageSize:DETAIL_PAGE_SIZE})
      : adapter.getPublicTable({table,start:dates.start,end:dates.end,page:detailPage,pageSize:DETAIL_PAGE_SIZE});
    call.then(value=>{if(live&&seq===detailRequest.current)setDetail(value)})
      .catch(reason=>{if(live&&seq===detailRequest.current)setError(reason.message||'明细读取失败')})
      .finally(()=>{if(live&&seq===detailRequest.current)setDetailLoading(false)});
    return()=>{live=false};
  },[adapter,view,activeCode,bondTab,publicTab,dates.start,dates.end,detailPage,refresh]);

  const items=result?.items||[];
  const currentPageCodes=useMemo(()=>items.map(item=>item.id).filter(Boolean),[items]);

  function openDetail(code){
    detailRequest.current+=1;
    setActiveCode(code);
    setView('bonds');
    setDetail(null);
    setDetailPage(1);
  }
  function selectView(next){
    detailRequest.current+=1;
    setView(next);
    setDetail(null);
    setDetailPage(1);
  }
  function toggleCode(id,checked){
    setSelectedCodes(previous=>checked?[...new Set([...previous,id])]:previous.filter(value=>value!==id));
  }
  function selectBondTab(key){
    if(bondTab===key)return;
    setBondTab(key);setDetail(null);setDetailPage(1);
  }
  function selectPublicTab(key){
    if(publicTab===key)return;
    setPublicTab(key);setDetail(null);setDetailPage(1);
  }
  function applyDates(){
    setDates({...draftDates});
    setDetailPage(1);
  }
  async function remove(){
    setBusy(true);setError('');
    try{
      await adapter.deleteDataset({bond_codes:selectedCodes,mode:deleteMode,start:dates.start||undefined,end:dates.end||undefined});
      setConfirm(false);
      setSelectedCodes([]);
      if(deleteMode==='bond'&&selectedCodes.includes(activeCode)){
        detailRequest.current+=1;
        setActiveCode('');setDetail(null);
      }
      setRefresh(value=>value+1);
    }catch(reason){setError(reason.message||'删除失败')}
    finally{setBusy(false)}
  }
  async function exportCsv(){
    try{
      const response=await adapter.exportDatasetCsv({bondCode:activeCode,table:bondTab,start:dates.start,end:dates.end});
      const url=URL.createObjectURL(response.blob),link=document.createElement('a');
      link.href=url;link.download=`${activeCode}-${bondTab}.csv`;link.click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
    }catch(reason){setError(reason.message||'CSV 导出失败')}
  }
  const dateField=(field,value)=>setDraftDates(previous=>({...previous,[field]:value}));
  const canDelete=Boolean(selectedCodes.length)&&(deleteMode!=='date_range'||(dates.start&&dates.end));

  return <article>
    <div className="page-head"><div><h1 className="serif">数据集浏览器</h1><p>分离检视 9 张规范化业务表，精准清理和流转本地数据。</p></div><button className="btn" onClick={()=>setPackageOpen(value=>!value)}>导入 / 导出数据包</button></div>
    <PackageTransferDrawer open={packageOpen} onClose={()=>setPackageOpen(false)} adapter={adapter} selectedCodes={selectedCodes} currentPageCodes={currentPageCodes} onCommitted={()=>setRefresh(value=>value+1)}/>
    <div className="tabs" aria-label="数据表视图">
      <button aria-pressed={view==='bonds'} onClick={()=>selectView('bonds')}>债券表（6 张单券子表）</button>
      <button aria-pressed={view==='public'} onClick={()=>selectView('public')}>公共参考表（3 张公共基础设施表）</button>
    </div>
    {error&&<p className="error" role="alert">{error}</p>}
    {listLoading&&<p className="loading">正在读取债券目录…</p>}
    {view==='bonds'&&<BondDirectory
      items={items} total={result?.total} page={page}
      search={search} market={market} coverage={coverage}
      selectedCodes={selectedCodes}
      onSearch={value=>{setSearch(value);setPage(1)}}
      onMarket={value=>{setMarket(value);setPage(1)}}
      onCoverage={value=>{setCoverage(value);setPage(1)}}
      onToggle={toggleCode} onOpen={openDetail} onPage={setPage}
    />}
    <section className="card">
      <div className="tabs"><TableTabs view={view} bondTab={bondTab} publicTab={publicTab} hasBond={Boolean(activeCode)} onBondTab={selectBondTab} onPublicTab={selectPublicTab}/></div>
      <DetailControls
        view={view} activeCode={activeCode} table={table}
        draftDates={draftDates}
        onDraft={dateField} onApplyDates={applyDates} onExport={exportCsv}
      />
      {view==='bonds'&&!activeCode?<p>点击上方债券代码打开 6 表分离明细。</p>:<RawTable result={detail} table={table}/>}
      {detailLoading&&<p className="loading">明细加载中…</p>}
      <DetailPager detail={detail} detailPage={detailPage} onPage={setDetailPage}/>
    </section>
    {view==='bonds'&&<section className="card">
      <div className="toolbar">
        <select aria-label="删除模式" value={deleteMode} onChange={event=>setDeleteMode(event.target.value)}><option value="bond">删除整只券</option><option value="date_range">仅清理指定日期段</option></select>
        <button className="btn danger" disabled={!canDelete} onClick={()=>setConfirm(true)}>删除所选</button>
        <span className="sub">日期段删除使用上方已应用的明细日期；两种模式均需二次确认。</span>
      </div>
    </section>}
    <DeleteConfirmModal open={confirm} codes={selectedCodes} mode={deleteMode} start={dates.start} end={dates.end} busy={busy} onCancel={()=>setConfirm(false)} onConfirm={remove}/>
  </article>;
}
