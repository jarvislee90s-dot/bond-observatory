import React,{useEffect,useMemo,useRef,useState} from 'react';
import DataTable from '../../components/ui/DataTable.jsx';
import Pager from '../../components/ui/Pager.jsx';
import {DETAIL_PAGE_SIZE, PUBLIC_SHEETS, describeValue, headerText, isDateFiltered, resolveColumns, validateRangeDraft} from '../../content/shared/workbook/workbookModel.js';

const MARKET_OPTIONS = ['IB', 'SH', 'SZ', 'BJ'];

/** Per-table view state: page and facet belong to the table, so switching tables
 *  never reuses another table's filter or page. */
const blankState = (bounds = {}) => {
  const range = {start: bounds.first || '', end: bounds.last || ''};
  return {
    market_calendar: {page: 1, facet: '', draft: range, dates: range},
    curve_registry: {page: 1, facet: '', draft: range, dates: range},
    benchmark_curves: {page: 1, facet: '', draft: range, dates: range},
  };
};

function FilterFor({table, value, onChange}) {
  if (table === 'market_calendar') {
    return <label>市场<select aria-label="市场筛选" value={value} onChange={event => onChange(event.target.value)}><option value="">全部</option>{MARKET_OPTIONS.map(option => <option key={option}>{option}</option>)}</select></label>;
  }
  if (table === 'benchmark_curves') {
    return <label>曲线编号<input aria-label="曲线编号筛选" value={value} placeholder="curve_id" onChange={event => onChange(event.target.value.trim())}/></label>;
  }
  return null;
}

export default function PublicReferencePanel({adapter, bounds, revision = 0, onExportNotice}) {
  const [table, setTable] = useState('market_calendar');
  // Each table owns its own applied range and draft: switching tables must not carry a
  // half-typed range onto another table, and "全区间" is per-table.
  const [state, setState] = useState(() => blankState(bounds));
  const [loaded, setLoaded] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [retryToken, setRetryToken] = useState(0);
  const [showRaw, setShowRaw] = useState(false);
  const [fullPrecision, setFullPrecision] = useState(false);
  const request = useRef(0);
  const boundsRequest = useRef(0);
  const revisionRef = useRef(revision);
  revisionRef.current = revision;
  const [tableBounds, setTableBounds] = useState({});
  const view = state[table];
  const {draft, dates} = view;
  const dateFiltered = isDateFiltered(table);
  const updateView = patch => setState(previous => ({...previous, [table]: {...previous[table], ...patch}}));
  // setDraft must accept both a value and the updater form used by the inputs below.
  const setDraft = next => setState(previous => {
    const current = previous[table];
    const value = typeof next === 'function' ? next(current.draft) : next;
    return {...previous, [table]: {...current, draft: value}};
  });

  // A new data season may widen the published range; only a table whose window was never
  // touched follows it, so an explicitly chosen range is never silently replaced.
  useEffect(() => {
    if (!bounds.first) return;
    const next = {start: bounds.first, end: bounds.last};
    setState(previous => {
      let changed = false;
      const updated = {};
      for (const [key, value] of Object.entries(previous)) {
        const untouched = !value.dates.start && !value.dates.end;
        if (!untouched) { updated[key] = value; continue; }
        changed = true;
        updated[key] = {...value, draft: next, dates: next};
      }
      return changed ? updated : previous;
    });
  }, [bounds.first, bounds.last]);

  const query = useMemo(() => ({
    table,
    page: view.page,
    start: dateFiltered ? view.dates.start : '',
    end: dateFiltered ? view.dates.end : '',
    market: table === 'market_calendar' ? view.facet : undefined,
    curveId: table === 'benchmark_curves' ? view.facet : undefined,
    revision,
  }), [table, view.page, view.facet, dateFiltered, view.dates.start, view.dates.end, revision]);
  const loadKey = JSON.stringify(query);

  function setPage(page) { setState(previous => ({...previous, [table]: {...previous[table], page}})); }
  // Must spread the existing table entry: a bare {page, facet} object would drop the
  // table's draft/dates and crash the date inputs on the next render.
  function setFacet(facet) { setState(previous => ({...previous, [table]: {...previous[table], page: 1, facet}})); }
  function switchTable(next) {
    if (next === table) return;
    setTable(next);
    setLoaded(null);
    setError('');
  }

  // Ask each public table for its own real envelope (calendar/curve rows can lie
  // outside the calendar bounds); curve_registry is static and date-free.
  useEffect(() => {
    if (table === 'curve_registry') return undefined;
    const seq = ++boundsRequest.current;
    let live = true;
    adapter.getTableBounds({table}).then(value => {
      if (live && seq === boundsRequest.current) {
        setTableBounds(previous => ({...previous, [table]: value}));
      }
    }).catch(() => {});
    return () => { live = false; };
  }, [adapter, table, revision]);

  const effectiveBounds = useMemo(() => {
    if (!bounds.first) return bounds;
    const own = tableBounds[table];
    if (!own?.first || !own?.last) return bounds;
    return {first: own.first < bounds.first ? own.first : bounds.first,
            last: own.last > bounds.last ? own.last : bounds.last};
  }, [bounds, tableBounds, table]);

  useEffect(() => {
    const seq = ++request.current;
    let live = true;
    setLoading(true);
    setError('');
    adapter.getPublicTable({table: query.table, start: query.start, end: query.end, market: query.market, curveId: query.curveId, page: query.page, pageSize: DETAIL_PAGE_SIZE})
      .then(value => { if (live && seq === request.current) setLoaded({key: loadKey, value}); })
      .catch(reason => { if (live && seq === request.current) { setLoaded(null); setError(reason.message || '公共表读取失败'); } })
      .finally(() => { if (live && seq === request.current) setLoading(false); });
    return () => { live = false; };
  }, [adapter, loadKey, retryToken, query]);

  const detail = loaded?.key === loadKey ? loaded.value : null;
  const rows = (detail?.items || []).map((row, index) => ({...row, key: `${table}-${view.page}-${index}`}));
  const columns = resolveColumns(table, detail?.items || []);
  // Object and date must both stay visible for a time series; a static registry only has
  // its identity column.
  const freezeFields = table === 'market_calendar'
    ? ['market', 'trade_date']
    : table === 'benchmark_curves'
      ? ['curve_id', 'trade_date']
      : ['curve_id'];
  const renderCell = (row, column) => {
    const cell = describeValue(row[column.field], column, {fullPrecision});
    if (column.kind === 'boolean') return {node: <span className={`pill ${row[column.field] ? 'ok' : 'plain'}`}>{cell.text}</span>};
    return {
      text: cell.text,
      title: cell.title || (typeof row[column.field] === 'string' && row[column.field].length > 40 ? row[column.field] : undefined),
      className: column.kind === 'number' ? 'num' : column.kind === 'date' ? 'mono' : undefined,
    };
  };

  return <section className="card" aria-label="公共参考表" data-public-tables>
    <div className="card-head">
      <div><h2>公共参考表</h2><p className="sub">交易日历、曲线登记与基准曲线独立分页、只读，不要求选券。</p></div>
      <div className="btn-row">
        <label className="label-check"><input type="checkbox" checked={showRaw} onChange={event => setShowRaw(event.target.checked)}/>显示原始字段名</label>
        <label className="label-check"><input type="checkbox" checked={fullPrecision} onChange={event => setFullPrecision(event.target.checked)}/>完整精度</label>
      </div>
    </div>
    <div className="tabs workbook-tabs" role="tablist" aria-label="公共参考表">
      {PUBLIC_SHEETS.map(sheet => <button type="button" key={sheet.key} role="tab" id={`public-tab-${sheet.key}`} aria-selected={table === sheet.key}
        aria-controls="public-table-panel" aria-pressed={table === sheet.key} tabIndex={table === sheet.key ? 0 : -1} onClick={() => switchTable(sheet.key)}>{sheet.label}</button>)}
    </div>
    <div className="workbook-dates">
      {dateFiltered ? <>
        <label>开始日期<input aria-label="公共表开始日期" type="text" inputMode="numeric" size="10" maxLength="10" placeholder="YYYY-MM-DD" value={draft.start} onChange={event => setDraft(previous => ({...previous, start: event.target.value}))}/></label>
        <span className="muted">至</span>
        <label>结束日期<input aria-label="公共表结束日期" type="text" inputMode="numeric" size="10" maxLength="10" placeholder="YYYY-MM-DD" value={draft.end} onChange={event => setDraft(previous => ({...previous, end: event.target.value}))}/></label>
        <button type="button" className="btn primary" disabled={loading} onClick={() => {
          const result = validateRangeDraft(draft, effectiveBounds);
          if (!result.ok) { setError(result.error); return; }
          setError('');
          const next = {start: result.start, end: result.end};
          setState(previous => ({...previous, [table]: {...previous[table], page: 1, draft: next, dates: next}}));
        }}>应用日期</button>
        <button type="button" className="btn" disabled={loading} onClick={() => {
          const seq = ++boundsRequest.current;
          const contextTable = table;
          Promise.resolve(adapter.getTableBounds({table: contextTable})).then((own) => {
            if (seq !== boundsRequest.current || contextTable !== table) return;
            const next = own?.first && own?.last
              ? {start: own.first, end: own.last}
              : {start: effectiveBounds.first || '', end: effectiveBounds.last || ''};
            setError('');
            setState(previous => ({...previous, [contextTable]: {...previous[contextTable], page: 1, draft: next, dates: next}}));
          }).catch(() => {
            if (seq !== boundsRequest.current || contextTable !== table) return;
            setError('无法读取该表实际记录范围，已保留原日期区间。');
          });
        }}>全区间</button>
        <span className="sub">已应用 <span className="mono" data-public-applied-range>{dates.start || '—'} 至 {dates.end || '—'}</span></span>
      </> : <span className="sub" data-date-static>曲线登记为静态目录，不按日期过滤。</span>}
      <FilterFor table={table} value={view.facet} onChange={setFacet}/>
      <button type="button" className="btn" disabled={loading} onClick={() => onExportNotice?.('公共参考表支持直接查看；如需整表导出，请在数据包导出中勾选「包含 3 张公共表」。')}>导出说明</button>
    </div>
    {error && <div className="status-banner warn" role="alert"><span>{error}</span><button type="button" className="btn small" onClick={() => setRetryToken(value => value + 1)}>重试</button></div>}
    <div role="tabpanel" id="public-table-panel" aria-labelledby={`public-tab-${table}`}>
      <DataTable table={table} columns={columns.map(column => ({...column, label: headerText(column, showRaw)}))} items={rows} freezeFields={freezeFields} renderCell={renderCell}
        loading={loading} ariaLabel={PUBLIC_SHEETS.find(sheet => sheet.key === table)?.label}
        emptyText={loading ? '加载中…' : '当前筛选无记录。'}/>
    </div>
    {loading && <p className="loading" role="status">正在读取公共参考表…</p>}
    <Pager total={detail?.total || 0} page={view.page} pageSize={DETAIL_PAGE_SIZE} unit="行" onPage={setPage} disabled={loading || !!error} label="公共表分页"/>
  </section>;
}
