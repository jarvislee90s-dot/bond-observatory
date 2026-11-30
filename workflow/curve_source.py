"""Auditable, offline curve workbook interchange; no provider codes are inferred."""
from datetime import date, datetime
from math import isfinite
from pathlib import Path
from openpyxl import load_workbook
from .export_published_tables import headers

REGISTRY = [('family','曲线家族'), ('source','数据源'), ('provider_code','供应商曲线代码'), ('enabled','全量更新'), ('evidence','核验证据')]
NODES = [('family','曲线家族'), ('date','日期'), ('tenor','节点期限（年）'), ('value','节点收益率（%）'), ('source','来源'), ('provider_code','供应商曲线代码'), ('evidence','核验证据')]


def upgrade_curve_workbook(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if source == destination or destination.exists():
        raise ValueError('升级工作簿必须写入不存在的新路径')
    book = load_workbook(source)
    try:
        if '曲线登记' not in book:
            headers(book.create_sheet('曲线登记'), REGISTRY)
        if '基准曲线' not in book:
            headers(book.create_sheet('基准曲线'), NODES)
        else:
            sheet = book['基准曲线']
            for index, (key, label) in enumerate(NODES, 1):
                if index <= 5 and (sheet.cell(1,index).value, sheet.cell(2,index).value) != (label,key):
                    raise ValueError('基准曲线表头不兼容')
                if index > 5:
                    if sheet.cell(1,index).value not in (None,label) or sheet.cell(2,index).value not in (None,key):
                        raise ValueError('基准曲线扩展表头冲突')
                    sheet.cell(1,index,label); sheet.cell(2,index,key)
        book.save(destination)
    finally:
        book.close()


def _rows(book, name, schema):
    if name not in book:
        return []
    sheet = book[name]
    rows = sheet.iter_rows(values_only=True)
    first, second = next(rows, ()), next(rows, ())
    if tuple(first[:len(schema)]) != tuple(x[1] for x in schema) or tuple(second[:len(schema)]) != tuple(x[0] for x in schema):
        raise ValueError(f'{name}表头不兼容')
    return [dict(zip((x[0] for x in schema), row)) for row in rows if any(v is not None for v in row)]


def _day(value):
    if isinstance(value, (datetime, date)):
        return value.date().isoformat() if isinstance(value, datetime) else value.isoformat()
    return date.fromisoformat(str(value)).isoformat()


def read_curve_workbook(path, target_date):
    target_date = _day(target_date)
    book = load_workbook(path, read_only=True, data_only=False)
    try:
        if '曲线登记' not in book:
            return [], [], []
        registry = _rows(book, '曲线登记', REGISTRY)
        raw_nodes = _rows(book, '基准曲线', NODES)
    finally:
        book.close()
    lookup = {}
    families = set()
    for row in registry:
        if any(isinstance(v, str) and v.startswith('=') for v in row.values()):
            raise ValueError('登记不得使用公式')
        key = (row['source'], row['provider_code'])
        if not all((row['family'], *key, row['evidence'])):
            raise ValueError('曲线登记缺少代码或核验证据')
        if key in lookup:
            raise ValueError('曲线登记重复')
        if row['family'] in families:
            raise ValueError('同一曲线家族只能登记一个数据源与代码')
        families.add(row['family'])
        if row['enabled'] not in (True, False, 0, 1):
            raise ValueError('全量更新须为布尔值')
        lookup[key] = row
    nodes, seen = [], set()
    for row in raw_nodes:
        if any(isinstance(v, str) and v.startswith('=') for v in row.values()):
            raise ValueError('节点不得使用公式')
        if not row['provider_code'] and not row['evidence']:
            continue  # Legacy rows remain in the workbook; identity is unverified.
        key = (row['source'], row['provider_code'])
        if key not in lookup or row['family'] != lookup[key]['family'] or not row['evidence']:
            raise ValueError('节点缺少对应登记或核验证据')
        row['date'] = _day(row['date'])
        if not all(isinstance(row[k], (int,float)) and not isinstance(row[k], bool) and isfinite(row[k]) for k in ('tenor','value')) or row['tenor'] < 0:
            raise ValueError('节点期限或收益率无效')
        unique = (*key, row['date'], row['tenor'])
        if unique in seen:
            raise ValueError('曲线节点重复')
        seen.add(unique); nodes.append(row)
    receipt = []
    for row in registry:
        selected = [n for n in nodes if (n['source'],n['provider_code']) == (row['source'],row['provider_code']) and n['date'] <= target_date]
        dates = [n['date'] for n in selected]
        observed = {n['tenor'] for n in selected}
        missing = sorted(observed - {n['tenor'] for n in selected if n['date'] == target_date})
        receipt.append(dict(family=row['family'], source=row['source'], provider_code=row['provider_code'], target_date=target_date, actual_end=max(dates, default=None), status='已提供节点' if dates else '缺少已核节点', missing_tenors=missing, missing_tenor_count=len(missing) if observed else None, expected_tenors_basis='工作簿已提供的历史节点' if observed else '未知'))
    return registry, nodes, receipt
