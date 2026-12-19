import React from 'react';

/** Shared table shell: header and body live in one scroll region, the header sticks to
 *  its top, and every field named in `freezeFields` stays put during horizontal
 *  scrolling. Multiple frozen columns are supported because phase-2 preflight and task
 *  lists need the same capability (object + date + primary key). */
export default function DataTable({table, columns, items, freezeFields = [], renderCell, emptyText = '当前筛选无记录。', loading = false, ariaLabel}) {
  const frozen = new Set(Array.isArray(freezeFields) ? freezeFields : [freezeFields].filter(Boolean));
  const freezeIndexes = columns.reduce((acc, column, index) => (frozen.has(column.field) ? [...acc, index] : acc), []);
  const offsets = {};
  let running = 0;
  for (const index of freezeIndexes) {
    offsets[index] = running;
    running += columnWidth(columns[index]);
  }
  const style = freezeIndexes.length
    ? Object.fromEntries(freezeIndexes.flatMap(index => [
        [`--freeze-w-${index}`, `${columnWidth(columns[index])}px`],
        [`--freeze-l-${index}`, `${offsets[index]}px`],
      ]))
    : undefined;
  return <>
    <div className="table-scroll" data-scroll-region={table || 'table'}>
      <table data-raw-table={table} data-freeze={freezeIndexes.length ? 'multi' : undefined} style={style} aria-label={ariaLabel}>
        <thead><tr>{columns.map((column, index) => <th key={column.field} className={frozenIndexClass(index, freezeIndexes)} style={frozenStyle(index, freezeIndexes)} scope="col" title={column.field}>{column.label}</th>)}</tr></thead>
        <tbody>{items.map((row, rowIndex) => <tr key={row.key ?? rowIndex}>{columns.map((column, index) => {
          const cell = renderCell ? renderCell(row, column, rowIndex) : {text: row[column.field] ?? '—'};
          const className = [cell.className, frozenIndexClass(index, freezeIndexes)].filter(Boolean).join(' ');
          return <td key={column.field} className={className || undefined} style={frozenStyle(index, freezeIndexes)} title={cell.title}>{cell.node ?? cell.text}</td>;
        })}</tr>)}</tbody>
      </table>
      {!items.length && !loading && <p className="table-note" data-empty-table={table}>{emptyText}</p>}
    </div>
  </>;
}

const frozenIndexClass = (index, indexes) => (indexes.includes(index) ? `freeze-field freeze-col-${index}` : undefined);

function frozenStyle(index, indexes) {
  if (!indexes.includes(index)) return undefined;
  return {width: `var(--freeze-w-${index})`, minWidth: `var(--freeze-w-${index})`, maxWidth: `var(--freeze-w-${index})`, left: `var(--freeze-l-${index})`};
}

/** Dates are narrow; identity text (code/curve) is wider. */
function columnWidth(column) {
  if (column?.kind === 'date') return 104;
  if (column?.kind === 'number') return 96;
  return 132;
}
