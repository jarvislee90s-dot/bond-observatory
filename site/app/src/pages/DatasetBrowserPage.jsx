import React,{useCallback,useEffect,useMemo,useRef,useState} from 'react';
import PackageTransferDrawer from '../components/PackageTransferDrawer.jsx';
import DeleteConfirmModal from '../components/DeleteConfirmModal.jsx';
import DirectoryPanel from './dataset/DirectoryPanel.jsx';
import WorkbookPanel from './dataset/WorkbookPanel.jsx';
import PublicReferencePanel from './dataset/PublicReferencePanel.jsx';
import {DIRECTORY_PAGE_SIZE, validateRangeDraft} from '../content/shared/workbook/workbookModel.js';
import './dataset/dataset.css';

const VIEWS = [['bonds', '债券数据'], ['public', '公共参考表']];
const EMPTY_RANGE = {start: '', end: ''};

/** Identity of a directory query, so a response can only be used by the exact
 *  filter+page that asked for it. */
function directoryKey({q, market, coverage, sortBy, sortDir, page}) {
  return JSON.stringify([q, market, coverage, sortBy, sortDir, page]);
}

export default function DatasetBrowserPage({adapter, onDataChanged, externalRevision = 0}) {
  const notifyDataChanged = () => onDataChanged?.();
  const [view, setView] = useState('bonds');
  const [directory, setDirectory] = useState({key: '', value: null});
  const [error, setError] = useState('');
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [market, setMarket] = useState('');
  const [coverage, setCoverage] = useState('');
  const [sortBy, setSortBy] = useState('code');
  const [sortDir, setSortDir] = useState('asc');
  const [page, setPage] = useState(1);
  const [refresh, setRefresh] = useState(0);
  // Two independent lists: pending = draft selection, applied = workbook scope.
  const [pendingCodes, setPendingCodes] = useState([]);
  const [appliedCodes, setAppliedCodes] = useState([]);
  const [activeCode, setActiveCode] = useState('');
  // draft = unapplied date edits, applied = the window the workbook actually loads.
  const [dateDraft, setDateDraft] = useState(EMPTY_RANGE);
  const [appliedRange, setAppliedRange] = useState(EMPTY_RANGE);
  const [dateError, setDateError] = useState('');
  const [bounds, setBounds] = useState(EMPTY_RANGE);
  const [localRevision, setLocalRevision] = useState(0);
  const revision = (Number(externalRevision) || 0) + localRevision;
  const setRevision = value => setLocalRevision(current => (typeof value === 'function' ? value(current) : value));
  // "全区间" resolves the CURRENT table's real bounds asynchronously. That response may only
  // land if the user is still looking at the same bond, sheet and data revision — otherwise
  // bond A's date span would be applied to bond B (a real cross-bond contamination bug).
  const boundsRequest = useRef(0);
  const [deleteMode, setDeleteMode] = useState('bond');
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [packageOpen, setPackageOpen] = useState(false);
  const [exportPreset, setExportPreset] = useState(null);
  const [packageCommitting, setPackageCommitting] = useState(false);
  const [listLoading, setListLoading] = useState(false);
  const [notice, setNotice] = useState('');
  // Member metadata is captured the moment a bond is checked, so a bond selected on
  // page 1 keeps its short name and market even when the workbook views it from page 3.
  const metaRef = useRef(new Map());
  const bondRequest = useRef(0);
  const draftResetRef = useRef('');
  // Live values for the async bounds guard: a late table-bounds response must compare
  // against what the user is looking at NOW, not against a stale closure.
  const activeCodeRef = useRef('');
  const revisionRef = useRef(0);
  // The sheet the workbook is currently showing. A "全区间" response resolved for the old
  // sheet must not be applied after the user switched tables (same bond, same revision).
  const activeSheetRef = useRef('');
  const requestKey = directoryKey({q: debouncedSearch, market, coverage, sortBy, sortDir, page});
  const filterQuery = useMemo(() => ({q: debouncedSearch, market, coverage}), [debouncedSearch, market, coverage]);
  const directoryValue = directory.key === requestKey ? directory.value : null;
  const directoryReady = directory.key === requestKey;

  const rememberMeta = useCallback(items => {
    for (const item of items || []) {
      if (item?.id) metaRef.current.set(item.id, {code: item.id, name: item.name || item.id, issuer: item.issuer || '', market: item.market || ''});
    }
  }, []);

  // Debounce only the search term. Resetting the page here would race a user who clicks
  // 下一页 inside the debounce window: the late timer would silently pull them back to page 1.
  const searchRef = useRef(search.trim());
  useEffect(() => {
    const next = search.trim();
    const timer = setTimeout(() => {
      if (searchRef.current === next) return;
      searchRef.current = next;
      setDebouncedSearch(next);
      setPage(1);
    }, 250);
    return () => clearTimeout(timer);
  }, [search]);

  // The published calendar widens the selectable date envelope. It is re-read after every
  // write, because an imported package can extend the available range.
  useEffect(() => {
    let live = true;
    adapter.getMeta().then(meta => {
      if (!live) return;
      const next = meta?.calendarBounds?.first ? meta.calendarBounds : meta?.observationBounds;
      if (!next?.first) return;
      setBounds(current => (current.first === next.first && current.last === next.last ? current : {first: next.first, last: next.last}));
    }).catch(() => {});
    return () => { live = false; };
  }, [adapter, revision]);

  useEffect(() => {
    const seq = ++bondRequest.current;
    let live = true;
    setListLoading(true);
    adapter.listDatasetBonds({q: debouncedSearch, market, coverage, page, page_size: DIRECTORY_PAGE_SIZE, sort_by: sortBy, sort_dir: sortDir})
      .then(value => {
        if (!live || seq !== bondRequest.current) return;
        setDirectory({key: requestKey, value});
        setError('');
        rememberMeta(value.items);
        // A deletion can empty the last page: fall back to the last real page rather than
        // showing an out-of-range page with an empty table.
        const pages = Math.max(1, Math.ceil((value.total || 0) / DIRECTORY_PAGE_SIZE));
        if (page > pages) setPage(pages);
      })
      .catch(reason => {
        if (!live || seq !== bondRequest.current) return;
        setDirectory({key: requestKey, value: null});
        setError(reason.message || '债券目录读取失败');
      })
      .finally(() => { if (live && seq === bondRequest.current) setListLoading(false); });
    return () => { live = false; };
  }, [adapter, requestKey, refresh, page, rememberMeta, revision]);

  // The applied date window follows the published calendar bounds once, so the workbook
  // opens on the full published range instead of an empty filter.
  useEffect(() => {
    if (!bounds.first || appliedRange.start) return;
    const next = {start: bounds.first, end: bounds.last};
    setAppliedRange(next);
    setDateDraft(next);
  }, [bounds.first, bounds.last, appliedRange.start]);

  // Any applied-context change (new range, new applied set, new viewed bond) clears the
  // unapplied date draft and its error, per spec §2.2.
  const contextKey = `${appliedRange.start}|${appliedRange.end}|${appliedCodes.join(',')}|${activeCode}`;
  useEffect(() => {
    if (draftResetRef.current === contextKey) return;
    draftResetRef.current = contextKey;
    setDateDraft(appliedRange);
    setDateError('');
  }, [contextKey, appliedRange]);

  activeCodeRef.current = activeCode;
  revisionRef.current = revision;

  const items = directoryValue?.items || [];
  const currentPageCodes = useMemo(() => items.map(item => item.id).filter(Boolean), [items]);
  const appliedSet = useMemo(() => new Set(appliedCodes), [appliedCodes]);
  const offPageCount = useMemo(() => pendingCodes.filter(code => !currentPageCodes.includes(code)).length, [pendingCodes, currentPageCodes]);
  const selectionChanged = useMemo(() => pendingCodes.length !== appliedCodes.length || pendingCodes.some(code => !appliedSet.has(code)), [pendingCodes, appliedCodes, appliedSet]);
  const appliedMembers = useMemo(() => appliedCodes.map(code => {
    rememberMeta(items);
    return metaRef.current.get(code) || {code, name: code, issuer: '', market: ''};
  }), [appliedCodes, items, rememberMeta]);

  function togglePending(id, checked) {
    rememberMeta(items);
    setPendingCodes(previous => checked ? (previous.includes(id) ? previous : [...previous, id]) : previous.filter(value => value !== id));
  }
  function togglePage(checked) {
    rememberMeta(items);
    setPendingCodes(previous => checked ? [...previous, ...currentPageCodes.filter(code => !previous.includes(code))] : previous.filter(code => !currentPageCodes.includes(code)));
  }
  function clearPageChecked() {
    // "取消本页勾选" is the page-scoped counterpart of "全选本页"; the cross-page list keeps
    // the bonds checked on other pages.
    setPendingCodes(previous => previous.filter(code => !currentPageCodes.includes(code)));
  }
  function clearAllChecked() {
    // "清空全部勾选" empties the whole pending list (every page) but never the applied
    // workbook: the applied scope only changes on the next 应用选择.
    setPendingCodes([]);
  }
  function applySelection() {
    const next = [...pendingCodes];
    setAppliedCodes(next);
    if (!next.length) {
      setActiveCode('');
      setNotice('已应用空名单，工作簿已关闭。空集合不会查询全库。');
      return;
    }
    // Re-applying keeps the current bond while it is still in the list; otherwise open the first.
    setActiveCode(previous => next.includes(previous) ? previous : next[0]);
    setNotice(`已应用 ${next.length} 只债券，工作簿只显示当前一只。`);
  }
  /** Returns true only when the draft was accepted, so the caller can keep the current
   *  page and results on an invalid submission. */
  function applyDates(selectable) {
    const result = validateRangeDraft(dateDraft, selectable || bounds);
    if (!result.ok) { setDateError(result.error); return false; }
    // A manual date application supersedes any earlier in-flight "全区间" response; both
    // its success and its error must be ignored when it lands later.
    boundsRequest.current += 1;
    setDateError('');
    setAppliedRange({start: result.start, end: result.end});
    setDateDraft({start: result.start, end: result.end});
    return true;
  }
  // "全区间" is resolved against the CURRENT business table, not the published calendar:
  // a table can legitimately hold rows outside it (e.g. Wind rows in January while the
  // DM valuation span starts in October). The workbook reports its sheet; the page asks
  // the table for its true first/last date and applies those.
  async function resetDates(table, bondCode) {
    const seq = ++boundsRequest.current;
    const context = {code: bondCode, table, revision};
    let next = {start: bounds.first || '', end: bounds.last || ''};
    if (table && table !== 'bonds' && table !== 'curve_registry') {
      try {
        const value = await adapter.getTableBounds({table, bondCode});
        if (value?.first && value?.last) next = {start: value.first, end: value.last};
      } catch {
        // Keep the previous effective range on failure instead of silently widening it.
        if (seq === boundsRequest.current) {
          setDateError('无法读取该表实际记录范围，已保留原日期区间。');
        }
        return;
      }
    }
    if (seq !== boundsRequest.current) return;               // a newer range action won
    if (context.code !== activeCodeRef.current || context.revision !== revisionRef.current) return;
    if (activeSheetRef.current && context.table !== activeSheetRef.current) return;
    setDateDraft(next);
    setDateError('');
    setAppliedRange({...next});
  }
  function discardDateDraft(sheet) {
    // Called on a sheet switch: the pending draft AND any in-flight bounds request belong to
    // the sheet that was open, so both are dropped together.
    boundsRequest.current += 1;
    if (sheet) activeSheetRef.current = sheet;
    setDateDraft(appliedRange);
    setDateError('');
  }
  function noteActiveSheet(sheet) { activeSheetRef.current = sheet; }

  function openUnifiedExport({bondCode, table, isPublic = false}) {
    if (!isPublic && bondCode && !pendingCodes.includes(bondCode)) {
      setPendingCodes(prev => prev.includes(bondCode) ? prev : [...prev, bondCode]);
    }
    setExportPreset({
      key: Date.now(),
      format: 'xlsx',
      scope: isPublic ? undefined : 'selected',
      tables: table ? [table] : undefined,
      activeSheet: table || '',
    });
    setPackageOpen(true);
    window.scrollTo({top: 0, behavior: 'smooth'});
  }

  async function remove() {
    setBusy(true); setError('');
    try {
      await adapter.deleteDataset({bond_codes: pendingCodes, mode: deleteMode, start: appliedRange.start || undefined, end: appliedRange.end || undefined});
      const deleted = new Set(pendingCodes);
      setConfirm(false);
      setPendingCodes([]);
      if (deleteMode === 'bond') {
        // Deleting the current bond moves to the next still-applied bond, never a stale code.
        const survivors = appliedCodes.filter(code => !deleted.has(code));
        if (deleted.has(activeCode)) setActiveCode(survivors[0] || '');
        setAppliedCodes(survivors);
      }
      setRefresh(value => value + 1);
      // A range delete changes the CURRENT table's rows; a bond delete changes the
      // directory. Both reload in place, so the workbook shows post-write truth.
      setRevision(value => value + 1);
      notifyDataChanged();
      setNotice(`已删除 ${deleted.size} 只债券${deleteMode === 'date_range' ? ' 的指定日期段' : ''}。`);
    } catch (reason) { setError(reason.message || '删除失败'); }
    finally { setBusy(false); }
  }

  const datesDirty = dateDraft.start !== appliedRange.start || dateDraft.end !== appliedRange.end;
  const rangeMismatch = deleteMode === 'date_range' && (selectionChanged || datesDirty);
  const canDelete = pendingCodes.length > 0
    && (deleteMode === 'bond' || Boolean(appliedRange.start && appliedRange.end))
    && !rangeMismatch;

  return <article className="dataset-page">
    <div className="page-head">
      <div><h1 className="serif">数据集浏览器</h1><p>目录定位债券，应用后逐只查阅六张原始工作表；公共参考表独立进入。</p></div>
      <button type="button" className="btn" aria-expanded={packageOpen} aria-controls="package-drawer" disabled={packageCommitting}
        title={packageCommitting ? '正在写入数据包，请等待完成' : undefined}
        onClick={() => { if (packageCommitting) return; setPackageOpen(value => !value); }}>导入 / 导出数据</button>
    </div>
    <PackageTransferDrawer open={packageOpen} onClose={() => setPackageOpen(false)} onBusyChange={setPackageCommitting}
      adapter={adapter} selectedCodes={pendingCodes} currentPageCodes={currentPageCodes} filterQuery={filterQuery}
      directoryReady={directoryReady} dataRevision={revision} exportPreset={exportPreset} onCommitted={() => { setRefresh(value => value + 1); setRevision(value => value + 1); notifyDataChanged(); }}/>
    <div className="seg" role="group" aria-label="数据表视图">
      {VIEWS.map(([key, label]) => <button type="button" key={key} aria-pressed={view === key} onClick={() => setView(key)}>{label}</button>)}
    </div>
    {error && <div className="status-banner warn" role="alert"><span>{error}</span><button type="button" className="btn small" onClick={() => { setError(''); setRefresh(value => value + 1); }}>重试</button></div>}
    {notice && <div className="status-banner" role="status" data-notice><span>{notice}</span><button type="button" className="btn small" onClick={() => setNotice('')}>知道了</button></div>}
    {view === 'bonds' ? <>
      <DirectoryPanel
        items={items} total={directoryValue?.total} page={page} loading={listLoading} ready={directoryReady}
        search={search} market={market} coverage={coverage} sortBy={sortBy} sortDir={sortDir}
        pendingCodes={pendingCodes} appliedCodes={appliedCodes} activeCode={activeCode}
        selectionChanged={selectionChanged} offPageCount={offPageCount}
        onSearch={value => setSearch(value)} onMarket={value => { setMarket(value); setPage(1); }} onCoverage={value => { setCoverage(value); setPage(1); }}
        onSort={column => {
          if (sortBy === column) {
            setSortDir(current => (current === 'asc' ? 'desc' : 'asc'));
          } else {
            setSortBy(column);
            setSortDir(column === 'days' ? 'desc' : 'asc');
          }
          setPage(1);
        }}
        onToggle={togglePending} onTogglePage={togglePage} onClearPage={clearPageChecked} onClearAll={clearAllChecked}
        onApply={applySelection} onPage={setPage}/>
      <WorkbookPanel
        adapter={adapter} members={appliedMembers} activeCode={activeCode} revision={revision}
        onSelect={code => { boundsRequest.current += 1; setActiveCode(code); }}
        range={{draft: dateDraft, applied: appliedRange, error: dateError, onDraft: (field, value) => { setDateDraft(previous => ({...previous, [field]: value})); setDateError(''); }, onApply: applyDates, onReset: resetDates, onDiscardDraft: discardDateDraft}}
        onSheetChange={noteActiveSheet}
        bounds={bounds} onOpenExport={({bondCode, table}) => openUnifiedExport({bondCode, table})}/>
      <section className="card delete-panel" aria-label="批量删除">
        <div className="card-head">
          <div><h2>删除本地数据</h2><p className="sub">删除只作用于目录中已勾选的待选名单，与当前查看的单券无关。两种模式都需要二次确认。</p></div>
        </div>
        <div className="btn-row">
          <label>删除模式<select aria-label="删除模式" value={deleteMode} onChange={event => setDeleteMode(event.target.value)}><option value="bond">删除整只券</option><option value="date_range">仅清理指定日期段</option></select></label>
          <button type="button" className="btn danger" disabled={!canDelete} onClick={() => setConfirm(true)}>删除所勾选的 {pendingCodes.length} 只</button>
          {deleteMode === 'date_range' && <span className="sub">区间删除使用工作簿已应用日期 <span className="mono">{appliedRange.start || '—'} 至 {appliedRange.end || '—'}</span>。</span>}
          {rangeMismatch && <span className="pill warn" data-range-blocked>{datesDirty ? '日期草稿与已应用日期不一致' : '选择已变更'}，请先应用后再做区间删除</span>}
        </div>
      </section>
    </> : <PublicReferencePanel adapter={adapter} bounds={bounds} revision={revision} onOpenExport={({table}) => openUnifiedExport({table, isPublic: true})}/>}
    <DeleteConfirmModal open={confirm} codes={pendingCodes} mode={deleteMode} start={appliedRange.start} end={appliedRange.end} busy={busy}
      error={confirm ? error : ''} onCancel={() => { setConfirm(false); setError(''); }} onConfirm={remove}/>
  </article>;
}
