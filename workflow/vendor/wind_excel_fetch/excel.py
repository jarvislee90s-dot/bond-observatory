"""Excel COM session. Only owned workbooks are closed."""
from datetime import date, datetime
import math
import time
from pathlib import Path
from .core import METRICS, formulas

def excel_date_serial(value):
    return (value - date(1899, 12, 30)).days

def verify_disk_cache(path, expected):
    from openpyxl import load_workbook
    book = load_workbook(path, data_only=True, read_only=True)
    try:
        if set(book.sheetnames) != set(expected): raise RuntimeError('磁盘缓存工作表集合不一致')
        for code, rows in expected.items():
            sheet = book[code]
            if sheet['A1'].value != code: raise RuntimeError(f'磁盘缓存代码不一致: {code}')
            for row, (day, values) in enumerate(rows, 2):
                saved_day = sheet.cell(row,1).value
                if isinstance(saved_day, datetime): saved_day = saved_day.date()
                if saved_day != day: raise RuntimeError(f'磁盘缓存日期不一致: {code} A{row}')
                for col, value in enumerate(values, 2):
                    actual = sheet.cell(row,col).value
                    if actual != value: raise RuntimeError(f'磁盘公式缓存变化: {code} {sheet.cell(row,col).coordinate}: {actual!r} != {value!r}')
    finally: book.close()

class ExcelBackend:
    def __init__(self, output, codes, batch_size=60000, timeout=30, retries=1, stable_seconds=3, zero_is_missing=False, stem='Wind债券'):
        import pythoncom
        import win32com.client
        self.pythoncom = pythoncom
        self.app = win32com.client.Dispatch('Excel.Application')
        self.output = Path(output).resolve(); self.codes = codes; self.stem = stem
        if not 7 <= batch_size <= 60000: raise ValueError('批次公式数必须在 7 到 60000 之间')
        self.batch_size = batch_size; self.timeout = timeout; self.retries = retries
        self.stable_seconds = stable_seconds; self.zero_is_missing = zero_is_missing
        self.diagnostics = []; self.expected = {}; self.wb = None; self.values = None
        try:
            self.wb = self.app.Workbooks.Add()
            self.values = self.app.Workbooks.Add()
            self._prepare(self.wb); self._prepare(self.values)
        except BaseException:
            self.close()
            raise
    def verify_control(self, code, day):
        try:
            if not self.app.COMAddIns.Item('WDF.Addin').Connect:
                raise RuntimeError('WDF.Addin 未连接')
        except RuntimeError: raise
        except Exception as exc: raise RuntimeError('无法检查 WDF.Addin 连接') from exc
        original = self.wb
        control = self.app.Workbooks.Add()
        try:
            self.wb = control
            sheet = control.Worksheets(1); sheet.Name = code
            sheet.Range('A1').NumberFormat = '@'; sheet.Range('A1').Value2 = code
            status, value = self._query(code, [day], False)[day]
            if status != 'valid': raise RuntimeError(f'Wind 正值对照失败: {code} {day}, {status}, {value}')
        finally:
            self.wb = original
            control.Close(SaveChanges=False)

    def _prepare(self, wb):
        while wb.Worksheets.Count < len(self.codes): wb.Worksheets.Add(After=wb.Worksheets(wb.Worksheets.Count))
        while wb.Worksheets.Count > len(self.codes):
            alerts = self.app.DisplayAlerts
            try:
                self.app.DisplayAlerts = False
                wb.Worksheets(wb.Worksheets.Count).Delete()
            finally: self.app.DisplayAlerts = alerts
        # Temporary unique names avoid collisions with Excel defaults.
        for i in range(1, wb.Worksheets.Count + 1): wb.Worksheets(i).Name = f'_temp_{i}_'
        for i, code in enumerate(self.codes, 1):
            sheet = wb.Worksheets(i); sheet.Name = code
            sheet.Range('A1').NumberFormat = '@'; sheet.Range('A1').Value2 = code
            for col, (title, _, _) in enumerate(METRICS, 2): sheet.Cells(1,col).Value2 = title
            sheet.Range('A1:H1').Font.Bold = True
            sheet.Columns('A:H').AutoFit()
            for col in range(1, 9):
                sheet.Columns(col).ColumnWidth = max(sheet.Columns(col).ColumnWidth, 14 if col in (7, 8) else 12)
    def _clear(self, sheet):
        last = max(2, sheet.UsedRange.Row + sheet.UsedRange.Rows.Count - 1)
        sheet.Range(f'A2:H{last}').Clear()

    def _query(self, code, dates, formal):
        sheet = self.wb.Worksheets(code)
        if sheet.Range('A1').Value2 != code: raise ValueError('Sheet name and A1 differ')
        self._clear(sheet)
        if not dates: return {}
        date_range = sheet.Range(sheet.Cells(2, 1), sheet.Cells(len(dates)+1, 1))
        date_range.Value2 = tuple((excel_date_serial(d),) for d in dates)
        date_range.NumberFormat = 'yyyy-mm-dd'
        count = 7 if formal else 1
        result = {}
        for offset in range(0, len(dates), max(1, self.batch_size // count)):
            batch = dates[offset:offset + max(1, self.batch_size // count)]
            first = offset + 2
            for attempt in range(self.retries + 1):
                rng = sheet.Range(sheet.Cells(first,2),sheet.Cells(first+len(batch)-1,count+1))
                rng.Formula = tuple(tuple(formulas(first+i)[:count]) for i in range(len(batch)))
                rng.Calculate()
                started = time.monotonic()
                last = [[None]*count for _ in batch]
                stable_since = [[None]*count for _ in batch]
                settled = [[False]*count for _ in batch]
                vals = [[None]*count for _ in batch]; texts = [['']*count for _ in batch]
                while time.monotonic()-started < self.timeout:
                    self.pythoncom.PumpWaitingMessages()
                    raw_values = rng.Value2
                    vals = [[raw_values]] if len(batch) == 1 and count == 1 else [list(row) for row in raw_values]
                    # Excel's range Text is not a matrix. Per-cell text is still
                    # required to detect displayed errors and Wind loading states.
                    texts = [[str(sheet.Cells(first+i,j+2).Text) for j in range(count)] for i in range(len(batch))]
                    now = time.monotonic()
                    calculation_done = self.app.CalculationState == 0
                    for i, row in enumerate(vals):
                        for j, value in enumerate(row):
                            text = texts[i][j].lower()
                            ready = (calculation_done and not isinstance(value, bool)
                                     and isinstance(value, (int, float)) and math.isfinite(value)
                                     and not any(x in text for x in ('fetching','加载','计算中','#'))
                                     and not (j == 0 and (value < 0 or (value == 0 and not self.zero_is_missing))))
                            snapshot = (value, text)
                            if ready and snapshot == last[i][j]:
                                if stable_since[i][j] is None: stable_since[i][j] = now
                                settled[i][j] = now - stable_since[i][j] >= self.stable_seconds
                            else:
                                stable_since[i][j] = None; settled[i][j] = False
                            last[i][j] = snapshot
                    if all(all(row) for row in settled): break
                    time.sleep(0.1)
                for i, day in enumerate(batch):
                    for j, raw in enumerate(vals[i]):
                        self.diagnostics.append({'code': code, 'date': day.isoformat(), 'cell': sheet.Cells(first+i,j+2).Address, 'attempt': attempt+1, 'raw': raw, 'text': texts[i][j], 'reason': 'stable' if settled[i][j] else 'timeout_or_unresolved'})
                if all(all(row) for row in settled): break
            for i, d in enumerate(batch):
                cells = []
                for j, v in enumerate(vals[i]):
                    if not settled[i][j]: status = 'pending'
                    elif j == 0 and v == 0: status = 'missing' if self.zero_is_missing else 'pending'
                    else: status = 'valid'
                    cells.append((status,v))
                result[d] = cells if formal else cells[0]
            # Do not leave old Wind formulas active when the next batch or
            # another bond is queried; results have already been captured.
            rng.Clear()
        return result
    def probe(self, code, dates): return self._query(code, dates, False)
    def fetch(self, code, dates): return self._query(code, dates, True)
    def export(self, code, rows):
        # The runner has already validated these values. Query sheets may have
        # been cleared by later batches, so never use them as an export cache.
        self.export_changes = {}
        final = [(day, list(values)) for day, values in rows]
        sheet = self.values.Worksheets(code); self._clear(sheet)
        for row, (d, values) in enumerate(final,2):
            cell = sheet.Cells(row,1); cell.Value2 = excel_date_serial(d); cell.NumberFormat = 'yyyy-mm-dd'
            for col, value in enumerate(values,2):
                if value is not None: sheet.Cells(row,col).Value2 = value
        for wb in (self.wb, self.values):
            wb.Worksheets(code).Activate(); self.app.ActiveWindow.SplitRow = 1; self.app.ActiveWindow.SplitColumn = 1; self.app.ActiveWindow.FreezePanes = True
        self.expected[code] = final
        return final
    def finish(self):
        from .workbook_output import write_formula_workbook
        values_path = self.output / (self.stem + '_数值.xlsx')
        formula_path = self.output / (self.stem + '.xlsx')
        alerts = self.app.DisplayAlerts
        try:
            self.app.DisplayAlerts = False
            self.values.SaveAs(str(values_path), FileFormat=51)
        finally:
            self.app.DisplayAlerts = alerts
        verify_disk_cache(values_path, self.expected)
        write_formula_workbook(values_path, formula_path, self.expected)
        verify_disk_cache(formula_path, self.expected)
    def close(self):
        for wb in (self.wb,self.values):
            if wb is None: continue
            try: wb.Close(SaveChanges=False)
            except Exception: pass
