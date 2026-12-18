"""Simulate Excel's formula and value readback at the script boundary."""


def script_snapshot(args, values):
    book, tag, _, _, specs = args[:5]
    formulas = dict(spec.split('::', 1) for spec in specs.splitlines())
    header, *rows = values.splitlines()
    result = [f'WORKBOOK::{book}::{tag}', header]
    for index, row in enumerate(rows, start=2):
        code, day, *data = row.split('\t')
        cells = []
        for col, value in zip('CDEF', data, strict=True):
            formula = formulas.get(f'{col}{index}')
            cells.append(f'{formula}::{value}' if formula else '::__BLANK__')
        result.append('\t'.join([code, day, *cells]))
    return '\n'.join(result)
