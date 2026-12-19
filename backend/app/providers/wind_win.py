"""Windows Wind driver: an isolated Excel instance through COM (``DispatchEx``).

Hard requirements carried over from the repository's mature kernel
(``workflow/vendor/wind_excel_fetch/excel.py`` and ``workflow/wind_source.py``):
  * ``pythoncom.CoInitialize()`` on the worker thread and ``CoUninitialize()`` in ``finally``;
  * ``DispatchEx("Excel.Application")`` — never ``GetActiveObject``/``Dispatch``, so the
    user's own Excel session is neither hijacked nor closed;
  * ``WDF.Addin`` connectivity is verified before any business query;
  * a positive control (``verify_control``) and the 3-second stable-value wait are preserved;
  * the workbook is closed and Excel quit in ``finally``, and only the instance this module
    created is terminated.

``win32com``/``pythoncom`` are imported lazily so the module can be imported (and its pure
functions tested) on any platform.
"""
from __future__ import annotations

import math
import os
import sys
import time

from backend.app.providers.base import ProviderHealth
from backend.app.providers.wind_base import (
    BaseWindDriver, WindDriverUnavailableError, cell_state, normalize_ib_day,
    normalize_outstanding, parse_wind_cell_value,
)

#: Positive control from the probe report: 232680045.IB on 2026-10-30 must yield these.
CONTROL_CODE = "232680045.IB"
CONTROL_DATE = "2026-10-30"
CONTROL_EXPECTED = {"b_dq_volume": 332000.0, "b_dq_amount": 3324050400.0, "b_dq_avgprice": 100.122}


def _excel_serial(day: str) -> int:
    from datetime import date
    return (date.fromisoformat(day) - date(1899, 12, 30)).days


class WindowsComWindDriver(BaseWindDriver):
    name = "win_com"
    batch_size = 20
    stable_seconds = 3.0

    def __init__(self) -> None:
        self._app = None
        self._book = None
        self._pythoncom = None

    # ------------------------------------------------------------------ probe
    def probe(self) -> ProviderHealth:
        if os.name != "nt":
            return ProviderHealth(available=False, driver="none", detail="非 Windows")
        try:
            import pythoncom  # noqa: F401
            import win32com.client  # noqa: F401
        except Exception:
            return ProviderHealth(available=False, driver="none", detail="未安装 pywin32")
        from backend.app.providers.wind_provider import _excel_installation
        installed, location, _ = _excel_installation()
        if not installed:
            return ProviderHealth(available=False, driver="none", detail="未找到 Microsoft Excel")
        return ProviderHealth(available=True, driver=self.name,
                              detail=f"Excel COM 可用 @ {location}；正控与 Add-in 校验在取数时执行")

    # ------------------------------------------------------------------ session
    def _open(self) -> None:
        """Own an isolated Excel instance for the lifetime of one fetch batch."""
        if self._app is not None:
            return
        import pythoncom
        import win32com.client

        self._pythoncom = pythoncom
        pythoncom.CoInitialize()
        try:
            app = win32com.client.DispatchEx("Excel.Application")
        except Exception as exc:
            pythoncom.CoUninitialize()
            self._pythoncom = None
            raise WindDriverUnavailableError(f"无法启动独立 Excel 实例：{type(exc).__name__}") from exc
        try:
            app.Visible = False
            app.DisplayAlerts = False
            try:
                connected = bool(app.COMAddIns.Item("WDF.Addin").Connect)
            except Exception as exc:
                raise WindDriverUnavailableError("无法检查 WDF.Addin 连接（Wind 加载项未注册）") from exc
            if not connected:
                raise WindDriverUnavailableError("WDF.Addin 未连接：请先打开一次 Excel 并登录 Wind")
            self._book = app.Workbooks.Add()
            self._app = app
        except Exception:
            try:
                app.Quit()
            except Exception:
                pass
            pythoncom.CoUninitialize()
            self._pythoncom = None
            raise

    def close(self) -> None:
        if self._book is not None:
            try:
                self._book.Close(SaveChanges=False)
            except Exception:
                pass
            self._book = None
        if self._app is not None:
            try:
                self._app.Quit()
            except Exception:
                pass
            self._app = None
        if self._pythoncom is not None:
            try:
                self._pythoncom.CoUninitialize()
            except Exception:
                pass
            self._pythoncom = None

    def __enter__(self):
        self._open()
        return self

    def __exit__(self, *exc_info):
        self.close()

    # ------------------------------------------------------------------ fetch
    def _sheet(self):
        return self._book.Worksheets(1)

    def _write_dates(self, sheet, dates: list[str]) -> None:
        """Write dates starting at A2; A1 is owned by the bond code (never overwrite it)."""
        for index, day in enumerate(dates, 2):
            sheet.Cells(index, 1).Value2 = _excel_serial(day)
            sheet.Cells(index, 1).NumberFormat = "yyyy-mm-dd"

    def _stable_read(self, sheet, column: int, rows: int) -> tuple[list, bool]:
        """Read a column until values are numeric/blank and unchanged for ``stable_seconds``.

        Returns ``(values, settled)``.  A timeout returns the last snapshot with
        ``settled=False`` so callers cannot mistake unconfirmed values for a finished query.
        """
        started = time.monotonic()
        previous = None
        stable_since = None
        last = [None] * rows
        while time.monotonic() - started < 180:
            self._pythoncom.PumpWaitingMessages()
            last = [sheet.Cells(index, column).Value2 for index in range(2, rows + 2)]
            snapshot = tuple(last)
            # A blank before Excel finishes calculating is not a confirmed empty cell.
            calculating = int(getattr(self._app, "CalculationState", 0) or 0) != 0
            ready = (not calculating
                     and all(cell_state(value) in ("number", "blank") for value in last))
            if ready and snapshot == previous:
                stable_since = stable_since or time.monotonic()
                if time.monotonic() - stable_since >= self.stable_seconds:
                    return last, True
            else:
                previous = snapshot
                stable_since = None
            time.sleep(0.1)
        return last, False


    def verify_control(self) -> None:
        """Positive control on a known bond/date; a mismatch aborts the whole fetch."""
        self._open()
        if self._app is None:
            raise WindDriverUnavailableError("Excel 实例未启动")
        sheet = self._book.Worksheets.Add()
        try:
            sheet.Range("A1").Value2 = CONTROL_CODE
            sheet.Cells(2, 1).Value2 = _excel_serial(CONTROL_DATE)
            sheet.Cells(2, 1).NumberFormat = "yyyy-mm-dd"
            control_specs = (
                ("b_dq_volume", "10000", 3),
                ("b_dq_amount", "1", 4),
                ("b_dq_avgprice", "1", 5),
            )
            for metric, tail, col in control_specs:
                sheet.Cells(1, col).Value2 = metric
                sheet.Cells(2, col).Formula = f"={metric}($A$1,A2,{tail})"
            self._app.Calculate()
            for metric, _, col in control_specs:
                values, settled = self._stable_read(sheet, col, 1)
                value = values[0] if values else None
                expected = CONTROL_EXPECTED[metric]
                if not settled:
                    raise WindDriverUnavailableError(f"Wind 正控失败：{metric} 未稳定（{value!r}）")
                if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
                    raise WindDriverUnavailableError(f"Wind 正控失败：{metric} 无有效数值（{value!r}）")
                if abs(value - expected) > max(0.01, abs(expected) * 1e-8):
                    raise WindDriverUnavailableError(
                        f"Wind 正控失败：{metric} 期望 {expected}，实际 {value}"
                    )
        finally:
            try:
                sheet.Delete()
            except Exception:
                pass

    def _query(self, code: str, dates: list[str], formulas: dict[str, str]) -> dict[str, tuple[list, bool]]:
        if not dates:
            return {metric: ([], True) for metric in formulas}
        self._open()
        if self._app is None:
            raise WindDriverUnavailableError("Excel 实例未启动")
        sheet = self._sheet()
        sheet.Cells.Clear()
        sheet.Range("A1").Value2 = code
        self._write_dates(sheet, dates)
        results: dict[str, tuple[list, bool]] = {}
        for metric, template in formulas.items():
            column = 2 + list(formulas).index(metric)
            for index, day in enumerate(dates, 2):
                sheet.Cells(index, column).Formula = "=" + template.format(row=index)
            self._app.Calculate()
            results[metric] = self._stable_read(sheet, column, len(dates))
        return results

    def fetch_interbank_daily(self, bond_code: str, dates: list[str]) -> list[dict]:
        if not dates:
            return []
        self.verify_control()
        rows: list[dict] = []
        for offset in range(0, len(dates), self.batch_size):
            batch = dates[offset:offset + self.batch_size]
            values = self._query(bond_code, batch, {
                "b_dq_avgprice": "b_dq_avgprice($A$1,A{row},1)",
                "b_dq_volume": "b_dq_volume($A$1,A{row},10000)",
                "b_dq_amount": "b_dq_amount($A$1,A{row},1)",
            })
            for index, day in enumerate(batch):
                row: dict = {"trade_date": day, "confirmed": True, "status": "ok"}
                for metric, (series, settled) in values.items():
                    value = series[index] if index < len(series) else None
                    state = cell_state(value)
                    if not settled or state not in ("number", "blank"):
                        row["confirmed"], row["status"] = False, "pending"
                    row[metric] = value
                if row["confirmed"]:
                    vals = [parse_wind_cell_value(row.get(k)) for k in ("b_dq_avgprice", "b_dq_volume", "b_dq_amount")]
                    if all(v is not None and v == 0.0 for v in vals):
                        row["status"] = "no_trade"
                        row["no_trade_basis"] = "wind_explicit_zero"
                    elif all(v is None for v in vals) and all(
                        cell_state(row.get(k)) == "blank" for k in ("b_dq_avgprice", "b_dq_volume", "b_dq_amount")
                    ):
                        row["status"] = "no_trade"
                        row["no_trade_basis"] = "wind_stable_blank"
                rows.append(row)
        return rows

    def fetch_historical_outstanding(self, bond_code: str, dates: list[str]) -> list[dict]:
        if not dates:
            return []
        self.verify_control()
        rows: list[dict] = []
        for offset in range(0, len(dates), self.batch_size):
            batch = dates[offset:offset + self.batch_size]
            (series, settled), = self._query(bond_code, batch,
                                             {"b_info_outstandingbalance": "b_info_outstandingbalance($A$1,A{row})"}).values()
            for index, day in enumerate(batch):
                value = series[index] if index < len(series) else None
                state = cell_state(value)
                rows.append({"trade_date": day, "b_info_outstandingbalance": value,
                             "confirmed": bool(settled and state in ("number", "blank")),
                             "status": "ok" if settled and state in ("number", "blank") else "pending"})
        return rows


def _normalize_range_matrix(raw, row_count: int, col_count: int = 4) -> list[list]:
    """Normalize Excel COM Range.Value2 into a ``row_count x col_count`` matrix."""
    if row_count <= 0:
        return []
    if not isinstance(raw, (list, tuple)):
        return [[raw] + [None] * (col_count - 1)] + [[None] * col_count for _ in range(row_count - 1)]
    if raw and not isinstance(raw[0], (list, tuple)):
        rows = [list(raw[:col_count]) + [None] * max(0, col_count - len(raw))]
        rows.extend([[None] * col_count for _ in range(row_count - 1)])
        return rows[:row_count]
    matrix: list[list] = []
    for idx in range(row_count):
        src = list(raw[idx]) if idx < len(raw) and isinstance(raw[idx], (list, tuple)) else []
        padded = src[:col_count] + [None] * max(0, col_count - len(src))
        matrix.append(padded)
    return matrix


class WindowsComWindBatchSession:
    """Single-workbook, multi-metric Windows COM execution session (R08 parity)."""

    _METRIC_COLS: tuple[tuple[str, str, int], ...] = (
        ("avg_price", "b_dq_avgprice", 0),
        ("face_volume", "b_dq_volume", 1),
        ("amount", "b_dq_amount", 2),
        ("balance", "b_info_outstandingbalance", 3),
    )

    def __init__(self, driver: WindowsComWindDriver, session_tag: str) -> None:
        self.driver = driver
        self.session_tag = session_tag
        self.workbook_name: str | None = None
        self.control_verified = False

    def open_workbook(self) -> str:
        if self.workbook_name is not None:
            return self.workbook_name
        self.driver._open()
        self.workbook_name = f"wincom-{self.session_tag}"
        return self.workbook_name

    def run_control(self) -> None:
        """Verify Wind add-in readiness once per session using CONTROL_CODE / CONTROL_DATE."""
        from backend.app.providers.wind_batches import WindBatch, WindBatchRow

        if self.workbook_name is None:
            self.open_workbook()
        ctrl = WindBatch(
            batch_index=0,
            batch_id=f"{self.session_tag}-ctrl",
            rows=(WindBatchRow(CONTROL_CODE, "IB", CONTROL_DATE, ("avg_price", "face_volume", "amount")),),
            formula_count=3,
            bond_codes=(CONTROL_CODE,),
        )
        rows = self.run_batch(ctrl)
        if not rows or not rows[0].get("confirmed"):
            raise WindDriverUnavailableError("WIND_CONTROL_CHECK_FAILED: 正控未确认")
        row = rows[0]
        for metric, expected in CONTROL_EXPECTED.items():
            value = row.get(metric)
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(float(value)):
                raise WindDriverUnavailableError(f"WIND_CONTROL_CHECK_FAILED: {metric} 无有效数值（{value!r}）")
            if abs(float(value) - expected) > max(0.01, abs(expected) * 1e-8):
                raise WindDriverUnavailableError(
                    f"WIND_CONTROL_CHECK_FAILED: {metric} 期望 {expected}，实际 {value}"
                )
        self.control_verified = True

    def _poll_batch_matrix(self, sheet, batch) -> tuple[list[list], bool]:
        row_count = len(batch.rows)
        started = time.monotonic()
        previous = None
        stable_since = None
        last = [[None] * 4 for _ in range(row_count)]
        value_range = sheet.Range(sheet.Cells(2, 3), sheet.Cells(row_count + 1, 6))
        while time.monotonic() - started < 180:
            if self.driver._pythoncom is not None:
                self.driver._pythoncom.PumpWaitingMessages()
            last = _normalize_range_matrix(value_range.Value2, row_count, 4)
            snapshot = tuple(tuple(r) for r in last)
            calculating = int(getattr(self.driver._app, "CalculationState", 0) or 0) != 0
            ready = not calculating and all(
                cell_state(last[r_idx][col_offset]) in ("number", "blank")
                for r_idx, row_spec in enumerate(batch.rows)
                for metric, _, col_offset in self._METRIC_COLS
                if metric in row_spec.metrics
            )
            if ready and snapshot == previous:
                stable_since = stable_since or time.monotonic()
                if time.monotonic() - stable_since >= self.driver.stable_seconds:
                    return last, True
            else:
                previous = snapshot
                stable_since = None
            time.sleep(0.1)
        return last, False

    def run_batch(self, batch) -> list[dict]:
        if self.workbook_name is None:
            self.open_workbook()
        if not batch.rows:
            return []
        sheet = self.driver._sheet()
        sheet.Cells.Clear()
        row_count = len(batch.rows)
        headers = ("bond_code", "trade_date", "b_dq_avgprice", "b_dq_volume", "b_dq_amount", "b_info_outstandingbalance")
        sheet.Range(sheet.Cells(1, 1), sheet.Cells(1, 6)).Value2 = [headers]

        id_rows: list[tuple[str, int]] = []
        formula_rows: list[tuple[str, str, str, str]] = []
        for row_idx, row_spec in enumerate(batch.rows, 2):
            id_rows.append((row_spec.bond_code, _excel_serial(row_spec.trade_date)))
            formula_rows.append((
                f"=b_dq_avgprice(A{row_idx},B{row_idx},1)" if "avg_price" in row_spec.metrics else "",
                f"=b_dq_volume(A{row_idx},B{row_idx},10000)" if "face_volume" in row_spec.metrics else "",
                f"=b_dq_amount(A{row_idx},B{row_idx},1)" if "amount" in row_spec.metrics else "",
                f"=b_info_outstandingbalance(A{row_idx},B{row_idx})" if "balance" in row_spec.metrics else "",
            ))
        sheet.Range(sheet.Cells(2, 1), sheet.Cells(row_count + 1, 2)).Value2 = id_rows
        sheet.Range(sheet.Cells(2, 2), sheet.Cells(row_count + 1, 2)).NumberFormat = "yyyy-mm-dd"
        sheet.Range(sheet.Cells(2, 3), sheet.Cells(row_count + 1, 6)).Formula = formula_rows

        self.driver._app.Calculate()
        matrix, settled = self._poll_batch_matrix(sheet, batch)

        results: list[dict] = []
        for r_idx, row_spec in enumerate(batch.rows):
            vals = matrix[r_idx]
            row_out: dict = {
                "bond_code": row_spec.bond_code,
                "trade_date": row_spec.trade_date,
                "b_dq_avgprice": parse_wind_cell_value(vals[0]) if "avg_price" in row_spec.metrics else None,
                "b_dq_volume": parse_wind_cell_value(vals[1]) if "face_volume" in row_spec.metrics else None,
                "b_dq_amount": parse_wind_cell_value(vals[2]) if "amount" in row_spec.metrics else None,
                "b_info_outstandingbalance": parse_wind_cell_value(vals[3]) if "balance" in row_spec.metrics else None,
                "confirmed": True,
                "status": "ok",
                "session_tag": self.session_tag,
                "workbook_name": self.workbook_name,
            }
            for metric, _, col_offset in self._METRIC_COLS:
                if metric in row_spec.metrics and (not settled or cell_state(vals[col_offset]) not in ("number", "blank")):
                    row_out["confirmed"] = False
                    row_out["status"] = "pending"
                    break
            results.append(row_out)
        return results

    def close_workbook(self) -> None:
        try:
            self.driver.close()
        finally:
            self.workbook_name = None
            self.control_verified = False
