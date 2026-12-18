import React from 'react';

/** Pager for server-paginated tables: total, page position and disabled
 *  boundary states. It sits outside the scrolling region by design. */
export default function Pager({total = 0, page = 1, pageSize = 100, unit = '行', onPage, disabled = false, label}) {
  const pages = Math.max(1, Math.ceil((total || 0) / pageSize));
  const first = total ? (page - 1) * pageSize + 1 : 0;
  const last = Math.min(total, page * pageSize);
  return <nav className="pager" data-pager aria-label={label || '分页'}>
    <span className="pager-info">
      共 <b className="num" data-pager-total>{total.toLocaleString('zh-CN')}</b> {unit}
      {total > 0 && <span className="muted"> · 第 {first.toLocaleString('zh-CN')}–{last.toLocaleString('zh-CN')} {unit}</span>}
    </span>
    <span className="pager-controls">
      <button type="button" className="btn small" disabled={disabled || page <= 1} onClick={() => onPage(page - 1)}>上一页</button>
      <span className="pager-page" data-pager-page>{page} / {pages}</span>
      <button type="button" className="btn small" disabled={disabled || page >= pages} onClick={() => onPage(page + 1)}>下一页</button>
    </span>
  </nav>;
}
