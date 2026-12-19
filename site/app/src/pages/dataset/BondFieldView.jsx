import React from 'react';
import {columnsFor, describeValue, headerText} from '../../content/shared/workbook/workbookModel.js';

/** 基本要素 is a single long record, not a time series: it is read top-to-bottom as
 *  字段名称 / 原始字段 / 值 / 单位 so twenty-plus fields do not need horizontal dragging
 *  (spec §1). */
export default function BondFieldView({item, showRaw = false, fullPrecision = false}) {
  if (!item) return null;
  const columns = columnsFor('bonds');
  return <div className="field-view-scroll" data-field-view>
    <table className="field-view" aria-label="基本要素字段">
      <thead><tr><th scope="col">字段名称</th>{showRaw && <th scope="col">原始字段</th>}<th scope="col">值</th><th scope="col">单位</th></tr></thead>
      <tbody>{columns.map(column => {
        const cell = describeValue(item[column.field], column, {fullPrecision});
        return <tr key={column.field} data-field={column.field}>
          <th scope="row">{column.label}</th>
          {showRaw && <td><code>{column.field}</code></td>}
          <td className={column.kind === 'number' ? 'num' : undefined} title={cell.title}>{cell.node ?? cell.text}</td>
          <td className="sub">{column.unit || '—'}</td>
        </tr>;
      })}</tbody>
    </table>
    <p className="sub">共 {columns.length} 个字段 · 纵向阅读，无需横向拖动；空值显示 —，真实零值显示 0。</p>
  </div>;
}

export {headerText};
