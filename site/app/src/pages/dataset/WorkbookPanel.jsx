import React,{useEffect,useMemo,useRef,useState} from 'react';
import DataTable from '../../components/ui/DataTable.jsx';
import BondFieldView from './BondFieldView.jsx';
import Pager from '../../components/ui/Pager.jsx';
import {BOND_SHEETS, DETAIL_PAGE_SIZE, applicability, describeValue, headerText, isDateFiltered, resolveColumns} from '../../content/shared/workbook/workbookModel.js';

/** Bond tags are shown while they fit; past the cap the same list becomes a
 *  searchable switcher so long names and codes stay reachable. */
const TAG_LIMIT = 6;

function WorkbookSwitcher({members, activeCode, onSelect}) {
  const [query, setQuery] = useState('');
  if (!members.length) return null;
  const active = members.find(item => item.code === activeCode);
  if (members.length <= TAG_LIMIT) {
    return <div className="workbook-switch" role="group" aria-label="切换债券">
      {members.map(item => <button type="button" key={item.code} className="bond-tag" aria-pressed={item.code === activeCode} aria-label={`切换至 ${item.code}`} title={`${item.name} ${item.code}`} onClick={() => onSelect(item.code)}>
        <b>{item.name}</b><span className="mono">{item.code}</span>
      </button>)}
    </div>;
  }
  const needle = query.trim().toLowerCase();
  const matches = members.filter(item => !needle || `${item.name} ${item.code}`.toLowerCase().includes(needle));
  return <div className="workbook-switch workbook-switch-search">
    <label>切换债券<input aria-label="搜索已应用债券" type="search" value={query} placeholder="简称或代码" onChange={event => setQuery(event.target.value)}/></label>
    <span className="pill plain">当前 <b className="mono" data-active-code>{active?.code || activeCode}</b></span>
    <div className="bond-tag-list" role="group" aria-label="已应用债券">
      {matches.map(item => <button type="button" key={item.code} aria-pressed={item.code === activeCode} aria-label={`切换至 ${item.code}`} title={`${item.name} ${item.code}`} className="bond-tag" onClick={() => onSelect(item.code)}><b>{item.name}</b><span className="mono">{item.code}</span></button>)}
      {!matches.length && <span className="sub">没有匹配的已应用债券。</span>}
    </div>
  </div>;
}

function SheetTabs({value, onChange, market, panelId}) {
  // Real tabs: each button points at the shared table panel with aria-controls, and the
  // panel carries aria-labelledby back to the active tab. Roving focus keeps one tab stop.
  return <div className="tabs workbook-tabs" role="tablist" aria-label="工作簿工作表">
    {BOND_SHEETS.map(sheet => {
      const check = applicability(sheet.key, market, {marketKnown: Boolean(market)});
      const selected = value === sheet.key;
      return <button type="button" key={sheet.key} role="tab" id={`sheet-tab-${sheet.key}`} aria-selected={selected} aria-pressed={selected}
        aria-controls={panelId} tabIndex={selected ? 0 : -1}
        title={check.applicable ? sheet.table : check.reason}
        onKeyDown={event => {
          if (event.key !== 'ArrowRight' && event.key !== 'ArrowLeft') return;
          event.preventDefault();
          const index = BOND_SHEETS.findIndex(item => item.key === value);
          const step = event.key === 'ArrowRight' ? 1 : -1;
          const next = BOND_SHEETS[(index + step + BOND_SHEETS.length) % BOND_SHEETS.length];
          onChange(next.key);
          requestAnimationFrame(() => document.getElementById(`sheet-tab-${next.key}`)?.focus());
        }}
        onClick={() => onChange(sheet.key)}>
        {sheet.label}
        {!check.applicable && <span className="tab-note">不适用</span>}
      </button>;
    })}
  </div>;
}

function DateControls({draft, applied, bounds, disabled, error, onDraft, onApply, onReset}) {
  return <form className="workbook-dates" aria-label="明细日期过滤" onSubmit={event => { event.preventDefault(); onApply(); }}>
    <label>开始日期<input aria-label="明细开始日期" type="text" inputMode="numeric" size="10" maxLength="10" placeholder="YYYY-MM-DD" value={draft.start} onChange={event => onDraft('start', event.target.value)}/></label>
    <span className="muted">至</span>
    <label>结束日期<input aria-label="明细结束日期" type="text" inputMode="numeric" size="10" maxLength="10" placeholder="YYYY-MM-DD" value={draft.end} onChange={event => onDraft('end', event.target.value)}/></label>
    <button type="submit" className="btn primary" disabled={disabled}>应用日期</button>
    <button type="button" className="btn" disabled={disabled} onClick={onReset}>全区间</button>
    <span className="sub">已应用 <span className="mono" data-applied-range>{applied.start || '—'} 至 {applied.end || '—'}</span></span>
    {error && <small className="error" role="alert" data-date-error>{error}</small>}
  </form>;
}

export default function WorkbookPanel({
  adapter, members, activeCode, onSelect, range, bounds, revision = 0,
  onExportCsv, onSheetChange,
}) {
  const {draft, applied, error: rangeError} = range;
  const [sheet, setSheet] = useState('bonds');
  const [page, setPage] = useState(1);
  const [loaded, setLoaded] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [retryToken, setRetryToken] = useState(0);
  const [showRaw, setShowRaw] = useState(false);
  const [fullPrecision, setFullPrecision] = useState(false);
  // Real first/last date of the CURRENT table for this bond. "全区间" must not be clipped
  // by the published calendar or the DM valuation span: an imported trade/Wind history can
  // legitimately sit outside them.
  const [tableBounds, setTableBounds] = useState(null);
  const request = useRef(0);
  const boundsRequest = useRef(0);
  const panelId = 'workbook-sheet-panel';

  const active = members.find(item => item.code === activeCode) || members[0] || null;
  const code = active?.code || '';
  const market = active?.market || '';
  // A bond that appears because the applied list changed (B added, or the viewed bond was
  // removed) resets to 基本要素 in the SAME render; a later effect would first request the
  // new bond's old sheet/page. A bond that persists keeps its worksheet and page.
  const previousCode = useRef(code);
  const bondChanged = previousCode.current !== code;
  const sheet_ = bondChanged ? 'bonds' : sheet;
  const effectiveSheet = sheet_;
  const effectivePage = bondChanged ? 1 : page;
  // A bond whose market was never captured must not be treated as applicable: the
  // venue tables would silently query the wrong market.
  const check = applicability(effectiveSheet, market, {marketKnown: Boolean(market)});
  const dateFiltered = isDateFiltered(effectiveSheet);
  // The selectable envelope is the union of the published calendar and the current
  // table's own rows; clamping to the calendar alone would make imported rows unreachable.
  const effectiveBounds = useMemo(() => {
    if (!bounds.first) return bounds;
    const first = tableBounds?.first && tableBounds.first < bounds.first ? tableBounds.first : bounds.first;
    const last = tableBounds?.last && tableBounds.last > bounds.last ? tableBounds.last : bounds.last;
    return {first, last};
  }, [bounds, tableBounds]);

  // One query object drives both the request and the rendered result, so a page or
  // sheet switch never issues a request for the previous page (spec §2.2).
  const query = useMemo(() => ({
    code,
    sheet: effectiveSheet,
    page: effectivePage,
    start: dateFiltered ? applied.start : '',
    end: dateFiltered ? applied.end : '',
    revision,
  }), [code, effectiveSheet, effectivePage, dateFiltered, applied.start, applied.end, revision]);
  const loadKey = JSON.stringify(query);

  // Re-applying a list that still contains the viewed bond keeps its worksheet, page and
  // applied dates (the Excel comparison workflow). Only a *new* viewed bond opens
  // 基本要素, and that decision is made during the click, never in a later effect — an
  // effect would first fire a request for the old sheet/page of the new bond.

  // Switching bond or worksheet returns to page 1 atomically with the context change.
  function switchSheet(next) {
    if (next === effectiveSheet) return;
    setSheet(next);
    setPage(1);
    setLoaded(null);
    setError('');
    // An unapplied draft AND any in-flight bounds request belong to the sheet that was
    // open; both are dropped, and the page records which sheet is now current.
    onSheetChange?.(next);
    range.onDiscardDraft?.(next);
  }
  function switchBond(next) {
    if (next === code) return;
    previousCode.current = next;
    onSelect(next);
    setPage(1);
    setLoaded(null);
    setError('');
  }

  useEffect(() => {
    if (!bondChanged) return;
    previousCode.current = code;
    setSheet('bonds');
    setPage(1);
    setLoaded(null);
    setError('');
  }, [bondChanged, code]);

  // Ask the table itself for its real date envelope whenever the viewed table changes.
  useEffect(() => {
    if (!code || !dateFiltered) { setTableBounds(null); return undefined; }
    const seq = ++boundsRequest.current;
    let live = true;
    adapter.getTableBounds({table: sheet, bondCode: code})
      .then(value => { if (live && seq === boundsRequest.current) setTableBounds(value); })
      .catch(() => { if (live && seq === boundsRequest.current) setTableBounds(null); });
    return () => { live = false; };
  }, [adapter, code, sheet, dateFiltered, revision]);

  useEffect(() => {
    if (!query.code || !check.applicable) { setLoaded(null); setLoading(false); setError(''); return undefined; }
    const seq = ++request.current;
    let live = true;
    setLoading(true);
    setError('');
    adapter.getBondTable({bondCode: query.code, table: query.sheet, start: query.start, end: query.end, page: query.page, pageSize: DETAIL_PAGE_SIZE})
      .then(value => { if (live && seq === request.current) setLoaded({key: loadKey, value}); })
      .catch(reason => { if (live && seq === request.current) { setLoaded(null); setError(reason.message || '明细读取失败'); } })
      .finally(() => { if (live && seq === request.current) setLoading(false); });
    return () => { live = false; };
  }, [adapter, loadKey, retryToken, check.applicable, query]);

  if (!active) {
    return <section className="card workbook-empty" aria-label="单券工作簿">
      <div className="empty-state" data-workbook-empty>
        <h2>请勾选债券并点击「应用选择」</h2>
        <p>工作簿一次只显示一只债券。可先在目录勾选多只，应用后在这里切换，并逐张查看六类原始数据。</p>
      </div>
    </section>;
  }

  const detail = loaded?.key === loadKey ? loaded.value : null;
  const rows = (detail?.items || []).map((row, index) => ({...row, key: `${code}-${sheet}-${page}-${index}`}));
  // Curated columns first, then any real backend field the page was missing (e.g. bond_code
  // on a time series, source_json on benchmark curves) so 原始字段名 is genuinely complete.
  const columns = resolveColumns(effectiveSheet, detail?.items || []);
  const total = detail?.total || 0;
  // Freeze every identifying leading column a reviewer needs while scrolling sideways:
  // for time series that is 日期 (plus 成交日/时刻 order for 逐笔), never just the first cell.
  const freezeFields = effectiveSheet === 'dm_trades'
    ? ['trade_date', 'trade_time']
    : [columns.find(column => column.kind === 'date')?.field].filter(Boolean);
  const renderCell = (row, column) => {
    const cell = describeValue(row[column.field], column, {fullPrecision});
    if (column.kind === 'wind-status' && row[column.field] === 'NO_TRADE') return {node: <span className="pill">{cell.text}</span>, title: cell.title};
    if (column.kind === 'approx') return {node: <span className={`pill ${cell.tone}`}>{cell.text}</span>};
    return {
      text: cell.text,
      title: cell.title || (typeof row[column.field] === 'string' && row[column.field].length > 40 ? row[column.field] : undefined),
      className: column.kind === 'number' ? 'num' : column.kind === 'date' ? 'mono' : undefined,
    };
  };
  const dateLabel = dateFiltered ? `${applied.start || '—'} 至 ${applied.end || '—'}` : '不按日期过滤';

  return <section className="card" aria-label="单券工作簿" data-workbook>
    <div className="card-head workbook-head">
      <div className="workbook-title">
        <h2>单券工作簿 · <span className="mono" data-workbook-code>{code}</span></h2>
        <p className="sub" data-workbook-caption>{active.name} · {code} · {dateLabel}{!check.applicable ? ' · 市场不适用' : ''}</p>
      </div>
      <div className="btn-row">
        <label className="label-check"><input type="checkbox" checked={showRaw} onChange={event => setShowRaw(event.target.checked)}/>显示原始字段名</label>
        <label className="label-check"><input type="checkbox" checked={fullPrecision} onChange={event => setFullPrecision(event.target.checked)}/>完整精度</label>
        <button type="button" className="btn" disabled={!check.applicable} onClick={() => onExportCsv({bondCode: code, table: sheet, start: dateFiltered ? applied.start : '', end: dateFiltered ? applied.end : ''})}>导出本表 CSV</button>
      </div>
    </div>
    <div className="workbook-applied" data-applied-scope>
      <span className="sub">已应用 <b className="num" data-applied-count>{members.length}</b> 只</span>
      <span className="muted">当前查看</span>
      <WorkbookSwitcher members={members} activeCode={code} onSelect={switchBond}/>
    </div>
    <SheetTabs value={effectiveSheet} market={market} onChange={switchSheet} panelId={panelId}/>
    {dateFiltered ? <DateControls draft={draft} applied={applied} bounds={effectiveBounds} error={rangeError}
      disabled={loading || !check.applicable}
      onDraft={(field, value) => range.onDraft(field, value)}
      onApply={() => { const accepted = range.onApply(effectiveBounds); if (accepted) setPage(1); }}
      onReset={() => { setPage(1); range.onReset(effectiveSheet, code); }}/>
      : <p className="workbook-dates static-date sub" data-date-static>基本要素为单只债券的字段记录，不按日期过滤；日期工具保留给时序工作表。</p>}
    {!check.applicable && market && <div className="status-banner" role="status" data-market-inapplicable><strong>市场不适用</strong><span>{check.reason}</span></div>}
    {!check.applicable && !market && <div className="status-banner warn" role="status" data-market-unknown><strong>市场未知</strong><span>该券的市场信息尚未读取，无法判断此工作表是否适用。请回到目录重新勾选后再应用。</span></div>}
    {error && <div className="status-banner warn workbook-error" role="alert"><span><b className="mono">{code}</b> · <code>{sheet}</code>：{error}</span><button type="button" className="btn small" onClick={() => setRetryToken(value => value + 1)}>重试</button></div>}
    {check.applicable && <div role="tabpanel" id={panelId} aria-labelledby={`sheet-tab-${sheet}`}>
      {effectiveSheet === 'bonds'
        ? <BondFieldView item={detail?.items?.[0]} showRaw={showRaw} fullPrecision={fullPrecision}/>
        : <DataTable table={effectiveSheet} columns={columns.map(column => ({...column, label: headerText(column, showRaw)}))} items={rows}
            freezeFields={freezeFields} renderCell={renderCell} loading={loading}
            ariaLabel={`${active.name} ${BOND_SHEETS.find(item => item.key === sheet)?.label || sheet}`}
            emptyText={loading ? '加载中…' : '当前筛选无记录。'}/>}
    </div>}
    {!check.applicable && <div className="empty-state"><p>该工作表在当前市场不适用，字段口径保持不变，切换其他工作表可继续核对。</p></div>}
    {loading && <p className="loading" role="status" data-workbook-loading>正在读取 {active.name || code} 的{bondSheetLabel(effectiveSheet)}…</p>}
    <Pager total={total} page={effectivePage} pageSize={DETAIL_PAGE_SIZE} unit="行" onPage={setPage} disabled={loading || !check.applicable || !!error} label={`${bondSheetLabel(effectiveSheet)}分页`}/>
    {tableBounds?.first && <p className="sub" data-table-bounds>本表实际记录范围 <span className="mono">{tableBounds.first}</span> 至 <span className="mono">{tableBounds.last}</span></p>}
  </section>;
}

export function bondSheetLabel(key) {
  return BOND_SHEETS.find(item => item.key === key)?.label || '明细';
}
