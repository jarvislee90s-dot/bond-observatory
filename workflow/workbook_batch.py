"""Collect a bilingual request workbook into auditable, reusable source batches."""

import argparse
from datetime import date, datetime
import json
from pathlib import Path
import tempfile
import time

from openpyxl import Workbook, load_workbook

from .dm_source import CODE, normalize_name
from .export_published_tables import SCHEMAS, append, headers
from .import_bond import dates, write
from .issue_method import collect_issue_methods
from .store import ROOT, _validate_bundle
from .wind_source import STATIC_CONTROLS, STATIC_EXPECTED, STATIC_FIELDS, WindSession, wind_term

TEMPLATE = ROOT / '清单/代码更新与全套数据模板.xlsx'
DEFAULT_START = '2019-06-01'
DEFAULT_END = '2026-11-11'
IDENTITY_FIELDS = ('s_info_windcode', 'b_info_name', 'b_info_issuer')


def request_rows(path):
    book = load_workbook(path, read_only=True)
    try:
        sheet = book['请求清单']
        rows = sheet.values
        chinese, english = (tuple(v for v in next(rows, ()) if v is not None) for _ in range(2))
        if (chinese, english) != tuple(tuple(pair[i] for pair in SCHEMAS['请求清单']) for i in (1, 0)):
            raise ValueError('请求清单的中英文表头与模板不符')
        result = []
        seen = set()
        for line, row in enumerate(rows, 3):
            if not any(value is not None and str(value).strip() for value in row):
                continue
            if any(isinstance(value, str) and value.startswith('=') for value in row):
                raise ValueError(f'请求清单第 {line} 行请填写原值')
            code, start, end = (tuple(row) + (None, None, None))[:3]
            code = normalize_name(code)
            if not CODE.fullmatch(code) or code in seen:
                raise ValueError(f'请求清单第 {line} 行代码无效或重复：{code}')
            start = parse_day(start, DEFAULT_START)
            end = parse_day(end, DEFAULT_END)
            dates(start, end)
            result.append((code, start, end))
            seen.add(code)
        return result
    finally:
        book.close()


def parse_day(value, default):
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if value is None or not str(value).strip():
        return default
    return str(value).strip().replace('.', '-').replace('/', '-')


def wind_catalog(session, codes):
    backend = session.backend
    sheet = backend.wb.Worksheets(1)
    sheet.UsedRange.Clear()
    codes = [*STATIC_CONTROLS, *codes]
    fields = [*IDENTITY_FIELDS, *STATIC_FIELDS]
    last = len(codes) + 1
    sheet.Range(f'A2:A{last}').NumberFormat = '@'
    sheet.Range(f'A2:A{last}').Value2 = tuple((code,) for code in codes)
    area = sheet.Range(f'B2:I{last}')
    area.Formula = tuple(tuple(f'={field}(A{i})' for field in fields) for i in range(2, last + 1))
    area.Calculate()
    deadline = time.monotonic() + 120
    previous = stable = None
    while time.monotonic() < deadline:
        backend.pythoncom.PumpWaitingMessages()
        try:
            values = area.Value2
            state = backend.app.CalculationState
        except Exception as exc:
            if getattr(exc, 'hresult', None) != -2147418111:
                raise
            time.sleep(.2)
            continue
        snapshot = repr(values)
        waiting = any(token in snapshot.lower() for token in ('fetching', '加载', '计算中'))
        if snapshot == previous and state == 0 and not waiting:
            stable = stable or time.monotonic()
            if time.monotonic() - stable >= 3:
                break
        else:
            stable = None
        previous = snapshot
        time.sleep(.2)
    else:
        raise RuntimeError('Wind 债券目录取数超时')
    if [list(row[3:]) for row in values[:2]] != STATIC_EXPECTED or any(
        normalize_name(row[0]) != code for code, row in zip(STATIC_CONTROLS, values)
    ):
        raise RuntimeError('Wind 债券目录正控失败')
    result = {}
    for code, row in zip(codes[2:], values[2:]):
        identity, name, issuer, *raw = row
        if normalize_name(identity) != code or not all(
            isinstance(v, str) and v.strip() and not v.startswith('#') for v in (name, issuer)
        ):
            continue
        terms = wind_term(raw, name)
        result[code] = {
            'code': code, 'name': name.strip(), 'issuer': issuer.strip(),
            **terms, 'windRaw': {'issueYears': raw[0] if isinstance(raw[0], (int, float)) and 0 < raw[0] <= 100 else None,
                                'structure': raw[1] if isinstance(raw[1], str) else None},
            'fields': dict(zip(fields, row)),
        }
    return result


def load_bundle(stage, code, start, end):
    folder = stage / code / f'{start}--{end}'
    if not (folder / 'receipt.json').is_file():
        return None, {}
    files = {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob('*') if p.is_file()}
    return _validate_bundle(files, code, folder.name), files


def collect_wind(requests, batch):
    from .wind_quantities_only import collect_one
    existing = batch / 'wind-catalog.json'
    catalog = json.loads(existing.read_bytes()) if existing.is_file() else {}
    errors = {}
    with WindSession() as session:
        missing = [code for code, _, _ in requests if code not in catalog]
        if missing:
            catalog.update(wind_catalog(session, missing))
            write(existing, catalog)
        try:
            previous = {code: row.get('issueMethod') for code, row in catalog.items()}
            receipt = collect_issue_methods(session, [code for code, _, _ in requests], previous)
            write(batch/'issue-method.json', receipt)
            for row in receipt['records']:
                if row['code'] in catalog and row['standard']:
                    catalog[row['code']]['issueMethod'] = row['standard']
            write(existing, catalog)
        except Exception as exc:
            write(batch/'issue-method-error.json', {'error': f'{type(exc).__name__}: {exc}',
                'needs_review': [code for code, _, _ in requests]})
        for code, start, end in requests:
            if code not in catalog:
                errors[code] = 'Wind 未返回可核对的代码、简称和发行人'
            else:
                try:
                    collect_one(session, code, start, end, stage=batch/'wind', catalog_item={
                        'id': code, 'market': code.rsplit('.', 1)[-1], **catalog[code],
                    })
                except Exception as exc:
                    errors[code] = f'{type(exc).__name__}: {exc}'
            write(batch/'wind-errors.json', errors)
            print(f'{code} Wind: {errors.get(code, "OK")}', flush=True)
    return errors


def collect_dm(requests, batch):
    from .dm_only import collect_one
    errors = {}
    existing = batch / 'wind-catalog.json'
    catalog = json.loads(existing.read_bytes()) if existing.is_file() else {}
    for code, start, end in requests:
        try:
            collect_one(code, start, end, stage=batch/'dm',
                        interest_start=catalog.get(code, {}).get('interestStart'))
        except Exception as exc:
            errors[code] = f'{type(exc).__name__}: {exc}'
        write(batch/'dm-errors.json', errors)
        print(f'{code} DM: {errors.get(code, "OK")}', flush=True)
    return errors


def write_workbook(path, rows):
    for name, values in rows.items():
        count = len(values)
        if count > 1048574:
            raise ValueError(f'{name} 超过 Excel 单表行数上限')
        if count >= 940000:
            print(f'Excel 容量提醒：{name} 数据 {count} 行，剩余 {1048574-count} 行', flush=True)
    book = Workbook(write_only=True)
    for name, columns in SCHEMAS.items():
        sheet = book.create_sheet(name)
        headers(sheet, columns)
        for row in rows.get(name, ()):
            append(sheet, columns, row)
    with tempfile.TemporaryDirectory(prefix='.workbook-', dir=path.parent) as temporary:
        candidate = Path(temporary) / path.name
        book.save(candidate)
        candidate.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=('dm', 'wind'))
    parser.add_argument('--workbook', type=Path, default=TEMPLATE)
    parser.add_argument('--batch', type=Path, required=True)
    args = parser.parse_args()
    requests = request_rows(args.workbook)
    if not requests:
        parser.error('请求清单没有债券代码')
    args.batch.mkdir(parents=True, exist_ok=True)
    collector = collect_dm if args.stage == 'dm' else collect_wind
    return int(bool(collector(requests, args.batch)))


if __name__ == '__main__':
    raise SystemExit(main())
