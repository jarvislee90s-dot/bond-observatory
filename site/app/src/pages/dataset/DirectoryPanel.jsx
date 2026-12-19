import React from 'react';
import Pager from '../../components/ui/Pager.jsx';
import {DIRECTORY_PAGE_SIZE} from '../../content/shared/workbook/workbookModel.js';

const MARKETS = ['IB', 'SH', 'SZ', 'BJ'];

/** Balance precision and Wind price coverage are independent facts, so they get
 *  independent labels and tones. "No approximate row" is not "exact". */
export function coverageBadges(item) {
  const coverage = item.coverage || {};
  const precision = coverage.balancePrecision || (coverage.hasApproxOutstanding ? 'approx' : 'none');
  const balance = precision === 'exact'
    ? {text: 'Wind 精确存量', tone: 'ok'}
    : precision === 'mixed'
      ? {text: `部分精确（精确 ${Number(coverage.balanceExactRows || 0).toLocaleString('zh-CN')} 日 · 近似 ${Number(coverage.balanceApproxRows || 0).toLocaleString('zh-CN')} 日）`, tone: 'warn'}
      : precision === 'approx'
        ? {text: 'DM 发行规模近似', tone: 'warn'}
        : {text: '暂无存量记录', tone: 'plain'};
  const state = coverage.windCoverage || (coverage.missingWindInterbankDays ? 'gaps' : 'not_collected');
  const wind = state === 'not_applicable'
    ? {text: '银行间量价不适用', tone: 'plain'}
    : state === 'not_collected'
      ? {text: '银行间量价尚未采集', tone: 'plain'}
      : state === 'gaps'
        ? {text: `缺银行间量价 ${Number(coverage.missingWindInterbankDays || 0).toLocaleString('zh-CN')} 日`, tone: 'warn'}
        : {text: '银行间量价完整', tone: 'ok'};
  return {balance, wind};
}

/** An absent aggregate row means "unknown", not a real zero trade day. */
export function tradeDaysLabel(item) {
  const days = item.liquidity?.tradeDays;
  return typeof days === 'number' && Number.isFinite(days) ? days.toLocaleString('zh-CN') : '—';
}

export default function DirectoryPanel({
  items, total, page, loading, search, market, coverage, sortBy = 'code', sortDir = 'asc',
  pendingCodes, appliedCodes, activeCode, selectionChanged, offPageCount, ready = true,
  onSearch, onMarket, onCoverage, onSort, onToggle, onTogglePage, onClearPage, onClearAll, onApply, onPage,
}) {
  const pending = new Set(pendingCodes);
  const applied = new Set(appliedCodes);
  const pageCodes = items.map(item => item.id);
  const checkedOnPage = pageCodes.filter(code => pending.has(code)).length;
  const allOnPage = pageCodes.length > 0 && checkedOnPage === pageCodes.length;
  const someOnPage = checkedOnPage > 0 && !allOnPage;
  const renderSortHeader = (column, label, className = '') => {
    const active = sortBy === column;
    const ariaSort = active ? (sortDir === 'asc' ? 'ascending' : 'descending') : 'none';
    const indicator = active ? (sortDir === 'asc' ? '↑' : '↓') : '⇅';
    return <th className={className || undefined} scope="col" aria-sort={ariaSort}>
      <button type="button" className="dir-sort-btn" data-sort-col={column} onClick={() => onSort?.(column)}>
        <span>{label}</span>
        <span className={`dir-sort-icon${active ? ' is-active' : ''}`} aria-hidden="true">{indicator}</span>
      </button>
    </th>;
  };
  return <section className="card" aria-label="债券目录">
    <div className="card-head">
      <div>
        <h2>债券目录</h2>
        <p className="sub">目录只用于定位债券；勾选后点「应用选择」才会打开下方工作簿。</p>
      </div>
      <span className="sub">共 <b className="num" data-directory-total>{total ?? '—'}</b> 只 · 每页 {DIRECTORY_PAGE_SIZE} 只</span>
    </div>
    <div className="toolbar dir-toolbar">
      <label>搜索<input aria-label="搜索本地债券" type="search" value={search} placeholder="代码 / 简称 / 发行人" onChange={event => onSearch(event.target.value)}/></label>
      <label>市场<select aria-label="市场筛选" value={market} onChange={event => onMarket(event.target.value)}><option value="">全部市场</option>{MARKETS.map(value => <option key={value}>{value}</option>)}</select></label>
      <label>数据口径<select aria-label="口径筛选" value={coverage} onChange={event => onCoverage(event.target.value)}><option value="">全部口径</option><option value="approx">DM 近似存量</option><option value="missing_wind">缺 Wind 银行间</option></select></label>
      {(loading || !ready) && <span className="sub" role="status">目录读取中…</span>}
    </div>
    <div className="selection-bar" data-selection-bar>
      <div className="btn-row">
        <button type="button" className="btn small" disabled={!items.length || !ready} onClick={() => onTogglePage(!allOnPage)}>{allOnPage ? '取消本页' : '全选本页'}</button>
        <button type="button" className="btn small" disabled={!checkedOnPage || !ready} onClick={onClearPage}>取消本页勾选</button>
        <button type="button" className="btn small" disabled={!pendingCodes.length} onClick={onClearAll}>清空全部勾选（{pendingCodes.length}）</button>
      </div>
      <div className="selection-summary">
        <span data-pending-count>已勾选 <b className="num">{pendingCodes.length}</b> 只</span>
        <span className={selectionChanged ? 'pill warn' : 'pill plain'} data-selection-state>{selectionChanged ? '选择已变更，尚未应用' : pendingCodes.length ? '已应用' : '尚未应用'}</span>
        {offPageCount > 0 && <span className="sub" data-offpage-count>其中 {offPageCount} 只不在当前页</span>}
      </div>
      <button type="button" className="btn primary" data-apply-selection onClick={onApply}>应用选择</button>
    </div>
    <div className="table-scroll" data-scroll-region="directory">
      <table data-bonds-table data-freeze="multi" style={{'--freeze-w-0':'42px','--freeze-l-0':'0px','--freeze-w-1':'150px','--freeze-l-1':'42px','--freeze-w-2':'190px','--freeze-l-2':'192px'}} aria-label="债券目录列表">
        <thead><tr>
          <th className="freeze-field freeze-col-0" scope="col">
            <input type="checkbox" aria-label="全选本页" checked={allOnPage} ref={node => { if (node) node.indeterminate = someOnPage; }} disabled={!items.length || !ready} onChange={event => onTogglePage(event.target.checked)}/>
          </th>
          {renderSortHeader('code', '代码', 'freeze-field freeze-col-1')}
          {renderSortHeader('name', '简称', 'freeze-field freeze-col-2')}
          {renderSortHeader('issuer', '发行人')}
          {renderSortHeader('market', '市场')}
          {renderSortHeader('days', '成交天数', 'num')}
          <th scope="col">历史存量口径</th>
          <th scope="col">银行间量价</th>
        </tr></thead>
        <tbody>{items.map(item => {
          const checked = pending.has(item.id);
          const isApplied = applied.has(item.id);
          return <tr key={item.id} data-row-id={item.id} className={checked ? 'is-selected' : undefined} aria-selected={checked}>
            <td className="freeze-field freeze-col-0"><input type="checkbox" aria-label={`选择 ${item.id}`} checked={checked} disabled={!ready} onChange={event => onToggle(item.id, event.target.checked)}/></td>
            <td className="freeze-field freeze-col-1"><button type="button" className="btn link mono" aria-pressed={checked} disabled={!ready} onClick={() => onToggle(item.id, !checked)}>{item.id}</button></td>
            <td className="freeze-field freeze-col-2"><span className="cell-strong">{item.name}</span>{isApplied && <span className="cell-sub" data-applied-badge>已应用{activeCode === item.id ? ' · 当前查看' : ''}</span>}</td>
            <td>{item.issuer}</td>
            <td>{item.market}</td>
            <td className="num" data-trade-days>{tradeDaysLabel(item)}</td>
            <td><span className={`pill ${coverageBadges(item).balance.tone}`} data-balance-precision={item.coverage?.balancePrecision || 'none'}>{coverageBadges(item).balance.text}</span></td>
            <td><span className={`pill ${coverageBadges(item).wind.tone}`} data-wind-coverage={item.coverage?.windCoverage || 'unknown'}>{coverageBadges(item).wind.text}</span></td>
          </tr>;
        })}</tbody>
      </table>
      {!items.length && !loading && <p className="table-note">{resultEmptyText(search, market, coverage)}</p>}
    </div>
    <Pager total={total || 0} page={page} pageSize={DIRECTORY_PAGE_SIZE} unit="只" onPage={onPage} disabled={loading || !ready} label="债券目录分页"/>
  </section>;
}

function resultEmptyText(search, market, coverage) {
  if (search || market || coverage) return '当前筛选没有匹配的债券。调整关键词或清空筛选后重试。';
  return '本地库还没有债券。请先通过「导入 / 导出数据包」导入团队数据包。';
}
