"""macOS Wind driver: Excel for Mac driven by AppleScript with the b_* formulas.

Verified against this machine's probe report (2026-12-06):
  * the add-in is a native dylib under
    ``~/Library/Group Containers/UBF8T346G9.Office/User Content.localized/Add-ins/WindAddin``;
  * ``b_anal_net_cnbd`` / ``b_dq_volume`` / ``b_dq_amount`` / ``b_dq_avgprice`` /
    ``b_info_outstandingbalance`` all evaluate directly (no WSD/WSS rewrite);
  * 60 formulas settle in ~13s, so batches are 20 rows and results are returned only after
    the read values have stayed identical for 3 continuous seconds;
  * Excel may live on a non-default volume, so the application is addressed by bundle id
    rather than a fixed path.

Safety: the bond code and dates travel as ``osascript`` *arguments*; the only text baked into
the script is the formula template and concrete row numbers. The script closes only the
workbook it created.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import time

from backend.app.providers.base import ProviderHealth
from backend.app.providers.wind_base import (
    BaseWindDriver, WindDriverUnavailableError, cell_state, is_pending, parse_wind_cell_value,
)
from backend.app.providers.wind_provider import _excel_installation, _wind_addin_present

#: One column per metric. ``b_dq_volume`` is called with the 10000 tail so its value is
#: already face volume in 万元; ``b_dq_amount`` stays in yuan and is divided in Python.
# The bond code lives in cell A1 and is referenced (``$A$1``), never interpolated as an
# unquoted literal: ``b_dq_volume(232480007.IB,...)`` is an Excel parse error (the code must
# be a quoted string), and the cell reference also removes any injection surface.
COLUMNS = {"price": ("B", "b_dq_avgprice($A$1,A{row},1)"),
           "volume": ("C", "b_dq_volume($A$1,A{row},10000)"),
           "amount": ("D", "b_dq_amount($A$1,A{row},1)"),
           "balance": ("E", "b_info_outstandingbalance($A$1,A{row})")}
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
BOND_CODE = re.compile(r"^[A-Za-z0-9]+\.(IB|SH|SZ|BJ)$")

_SCRIPT = r'''
on run argv
  set theCode to item 1 of argv
  set theDates to item 2 of argv
  set theFormulas to item 3 of argv
  set stableSeconds to (item 4 of argv) as integer
  set dateList to paragraphs of theDates
  set formulaList to paragraphs of theFormulas
  set outValues to {}
  set isFinished to false
  tell application id "com.microsoft.Excel"
    set wb to make new workbook
    try
      set ws to worksheet 1 of wb
      set value of range "A1" of ws to theCode
      set rowIndex to 2
      repeat with d in dateList
        set value of range ("A" & rowIndex) of ws to (d as text)
        set rowIndex to rowIndex + 1
      end repeat
      set rowIndex to 2
      repeat with f in formulaList
        set cellSpec to f as text
        set AppleScript's text item delimiters to "::"
        set specParts to text items of cellSpec
        set AppleScript's text item delimiters to ""
        set cellAddress to item 1 of specParts
        set cellFormula to item 2 of specParts
        set formula of range cellAddress of ws to cellFormula
        set rowIndex to rowIndex + 1
      end repeat
      -- Poll until every cell holds a finished number and the whole set has been
      -- unchanged for stableSeconds. A cell in a loading state ("Fetch...", missing
      -- value, an error string) resets the clock: comparing snapshots alone would accept
      -- the literal text "Fetch..." as a stable answer once it lingered for 3 seconds.
      set prevSnapshot to ""
      set stableSince to -1
      set elapsed to 0
      set rowValues to {}
      set stableValues to {}
      repeat while elapsed < 180
        set snapshot to ""
        set allReady to true
        set rowValues to {}
        set rowIndex to 2
        repeat with f in formulaList
          set cellSpec to f as text
          set colLetter to text 1 of cellSpec
          set v to value of range (colLetter & rowIndex) of ws
          -- AppleScript's ``is number`` is always false; the class list is the real test.
          -- A stable empty result is a confirmed blank; a loading string is not.
          if v is missing value then
            set snapshot to snapshot & "__BLANK__" & "|"
            set end of rowValues to "__BLANK__"
          else if (class of v) is in {integer, real} then
            set snapshot to snapshot & (v as text) & "|"
            set end of rowValues to v
          else
            set allReady to false
            set snapshot to snapshot & "--pending--" & "|"
            set end of rowValues to v
          end if
          set rowIndex to rowIndex + 1
        end repeat
        if allReady then
          if snapshot is prevSnapshot then
            if stableSince < 0 then set stableSince to elapsed
            if (elapsed - stableSince) ≥ stableSeconds then
              -- Return the very values whose snapshot passed the stability window;
              -- never re-read cells after the check (a late recalculation could
              -- otherwise differ from what was confirmed stable).
              set stableValues to rowValues
              set isFinished to true
              exit repeat
            end if
          else
            set prevSnapshot to snapshot
            set stableSince to -1
          end if
        else
          set prevSnapshot to ""
          set stableSince to -1
        end if
        delay 0.5
        set elapsed to elapsed + 0.5
      end repeat
      if not isFinished then error "WIND_STABLE_TIMEOUT" number 1
      set outValues to stableValues
    on error errMsg number errNum
      close wb saving no
      error errMsg number errNum
    end try
    close wb saving no
  end tell
  set AppleScript's text item delimiters to linefeed
  set outText to outValues as text
  set AppleScript's text item delimiters to ""
  return outText
end run
'''


def build_arguments(code: str, dates: list[str], metric: str) -> tuple[str, str, str, str]:
    """Validate inputs and produce the four argv items for the script."""
    if not BOND_CODE.fullmatch(code or ""):
        raise ValueError(f"invalid Wind bond code: {code!r}")
    for day in dates:
        if not ISO_DATE.fullmatch(day or ""):
            raise ValueError(f"invalid Wind date: {day!r}")
    column, template = COLUMNS[metric]
    formulas = [f"{column}{index + 2}::={template.format(code=code, row=index + 2)}"
                for index in range(len(dates))]
    return code, "\n".join(dates), "\n".join(formulas), "3"


class MacOsAppleScriptWindDriver(BaseWindDriver):
    name = "mac_applescript"
    batch_size = 20
    stable_seconds = 3.0
    # Reliable non-anomalous control: 232480007.2016-10-30 returns clean positive
    # price/face/amount (do not rely on 232680045.IB/2026-10-30 whose volume is anomalous 0).
    CONTROL_CODE = "232480007.IB"
    CONTROL_DATE = "2026-10-30"
    CONTROL_EXPECTED = {"b_dq_avgprice": 106.9026, "b_dq_volume": 46000.0,
                        "b_dq_amount": 491751960.0}
    _verified = False

    def __init__(self, runner=None) -> None:
        self._run = runner or self._osascript
        # Injected runners are the test/dry-run seam; the real driver always performs a
        # positive control before collection.
        self._auto_control = runner is None

    def verify_control(self) -> None:
        """Run a real positive control before collection on macOS.

        The control is a known-clean date, never the anomalous sample.  A drifting,
        pending or missing control raises a typed driver error so the runner records a
        real failure instead of silently degrading.
        """
        if self._verified:
            return
        metrics = {}
        for metric in ("price", "volume", "amount"):
            row = self._fetch(self.CONTROL_CODE, [self.CONTROL_DATE], metric)[0]
            if not row or not row.get("confirmed"):
                raise WindDriverUnavailableError(f"Wind 正控失败：{metric} 未确认")
            key = {"price": "b_dq_avgprice", "volume": "b_dq_volume", "amount": "b_dq_amount"}[metric]
            value = parse_wind_cell_value(row.get(key))
            if value is None:
                raise WindDriverUnavailableError(f"Wind 正控失败：{metric} 无有效数值")
            expected = self.CONTROL_EXPECTED[key]
            # Allow tiny provider-side float jitter while still catching drift.
            if abs(value - expected) > max(0.001, abs(expected) * 1e-6):
                raise WindDriverUnavailableError(f"Wind 正控失败：{metric} 期望 {expected}，实际 {value}")
            metrics[key] = value
        self._verified = True

    # ------------------------------------------------------------------ probe
    def probe(self) -> ProviderHealth:
        if sys.platform != "darwin":
            return ProviderHealth(available=False, driver="none", detail="非 macOS")
        if not shutil.which("osascript"):
            return ProviderHealth(available=False, driver="none", detail="缺少 osascript")
        installed, location, versions = _excel_installation()
        if not installed:
            return ProviderHealth(available=False, driver="none", detail="未找到 Microsoft Excel")
        if not _wind_addin_present():
            return ProviderHealth(
                available=False, driver="none",
                detail="Excel 已安装但未找到 Wind 加载项；打开一次 Excel 让加载项注册后重试",
            )
        detail = f"Excel {'/'.join(versions) or '已安装'} @ {location}；Wind 加载项已安装"
        return ProviderHealth(available=True, driver=self.name, detail=detail)

    # ------------------------------------------------------------------ fetch
    #: Excel answers trivial AppleEvents but a modal dialog (an open-file/permission prompt,
    #: a Wind login sheet, a recovery dialog) makes every command that touches a workbook
    #: hang. The AppleEvent timeout is the signal for that state, so it is reported as an
    #: actionable condition instead of a generic failure.
    MODAL_HINT = (
        "Excel 无响应：可能有模态对话框（打开文件/权限/Wind 登录/恢复）等待处理。"
        "请切换到 Excel 处理该对话框后重试。"
    )

    def _osascript(self, *args: str) -> str:
        try:
            result = subprocess.run(
                ["osascript", "-e", _SCRIPT, "--", *args],
                capture_output=True, text=True, timeout=240,
            )
        except subprocess.TimeoutExpired as exc:
            raise WindDriverUnavailableError(
                "osascript 执行超过 240 秒未返回（可能为工作簿操作、Wind 登录或公式刷新阻塞，请检查 Excel 状态）"
            ) from exc
        except subprocess.SubprocessError as exc:
            raise WindDriverUnavailableError(f"osascript failed: {type(exc).__name__}") from exc
        if result.returncode != 0:
            message = (result.stderr or "").strip()
            # -1712: AppleEvent timed out, i.e. Excel is blocked by a modal dialog.
            if "-1712" in message:
                raise WindDriverUnavailableError(self.MODAL_HINT)
            # -1743 is the TCC "not authorised to control Excel" error.
            if "-1743" in message or "not authorized" in message.lower():
                raise WindDriverUnavailableError(
                    "macOS 未授权控制 Excel：系统设置 → 隐私与安全性 → 自动化 → 允许本应用控制 Microsoft Excel"
                )
            if "WIND_STABLE_TIMEOUT" in message:
                raise WindDriverUnavailableError("Wind 公式在 180 秒内未稳定为数值，未写入结果")
            raise WindDriverUnavailableError(message[:300] or "osascript failed")
        return result.stdout

    def _fetch(self, code: str, dates: list[str], metric: str) -> list[dict]:
        if not dates:
            return []
        values: list[str | None] = []
        complete: list[bool] = []
        for offset in range(0, len(dates), self.batch_size):
            batch = dates[offset:offset + self.batch_size]
            raw = self._run(*build_arguments(code, batch, metric))
            chunk = raw.splitlines() if raw.strip() else []
            if len(chunk) != len(batch):
                # A short/empty response cannot be mapped by position; leave the whole
                # batch explicitly unconfirmed instead of shifting later values or
                # interpreting missing lines as confirmed blanks.
                chunk = [None] * len(batch)
                complete.extend([False] * len(batch))
            else:
                complete.extend([True] * len(batch))
            values.extend(chunk)
        key = {"price": "b_dq_avgprice", "volume": "b_dq_volume",
               "amount": "b_dq_amount", "balance": "b_info_outstandingbalance"}[metric]
        out: list[dict] = []
        for index, day in enumerate(dates):
            value = values[index] if index < len(values) else None
            if value == "__BLANK__":
                value = None
            state = cell_state(value)
            is_complete = complete[index] if index < len(complete) else False
            # Only a finished, complete-row read may be confirmed: a short response, a
            # loading token, an Excel error or a formula's own text means "ask again".
            confirmed = is_complete and state in ("number", "blank")
            out.append({
                "trade_date": day,
                key: value,
                "confirmed": confirmed,
                "status": "ok" if confirmed else "pending",
            })
        return out

    def fetch_interbank_daily(self, bond_code: str, dates: list[str]) -> list[dict]:
        if self._auto_control:
            self.verify_control()
        by_day: dict[str, dict] = {day: {"trade_date": day, "confirmed": True, "status": "ok"}
                                   for day in dates}
        for metric in ("price", "volume", "amount"):
            rows = {row["trade_date"]: row for row in self._fetch(bond_code, dates, metric)}
            for day in dates:
                row = rows.get(day)
                target = by_day[day]
                if row is None:
                    target["confirmed"], target["status"] = False, "pending"
                    continue
                for key, value in row.items():
                    if key not in ("trade_date", "confirmed", "status"):
                        target[key] = value
                if not row["confirmed"]:
                    target["confirmed"] = False
                    target["status"] = "pending"
        # Only an explicit source zero (all three metric cells stable numeric zero) marks a
        # date as NO_TRADE; the normalized empty row must not infer no-trade on its own.
        for day in dates:
            target = by_day[day]
            raw = [parse_wind_cell_value(target.get(key)) for key in ("b_dq_avgprice", "b_dq_volume", "b_dq_amount")]
            if target.get("confirmed") and all(value is not None and value == 0 for value in raw):
                target["no_trade_basis"] = "wind_explicit_zero"
            elif target.get("confirmed") and all(value is None and target.get(key) is None for key, value in zip(("b_dq_avgprice", "b_dq_volume", "b_dq_amount"), raw)):
                # Confirmed stable blank cells: a source-side empty result; mark explicitly.
                target["no_trade_basis"] = "wind_stable_blank"
        return list(by_day.values())

    def fetch_historical_outstanding(self, bond_code: str, dates: list[str]) -> list[dict]:
        if self._auto_control:
            self.verify_control()
        return self._fetch(bond_code, dates, "balance")


_BATCH_METRIC_COLS = {
    "avg_price": ("C", "b_dq_avgprice(A{row},B{row},1)", "b_dq_avgprice"),
    "face_volume": ("D", "b_dq_volume(A{row},B{row},10000)", "b_dq_volume"),
    "amount": ("E", "b_dq_amount(A{row},B{row},1)", "b_dq_amount"),
    "balance": ("F", "b_info_outstandingbalance(A{row},B{row})", "b_info_outstandingbalance"),
}


def build_batch_matrix(batch) -> dict:
    """Validate a WindBatch and build the row-keyed matrix + formula specs."""
    rows_payload: list[str] = []
    formula_specs: list[str] = []
    active_cols: list[str] = []
    for idx, row in enumerate(batch.rows):
        if not BOND_CODE.fullmatch(row.bond_code or ""):
            raise ValueError(f"invalid Wind bond code: {row.bond_code!r}")
        if not ISO_DATE.fullmatch(row.trade_date or ""):
            raise ValueError(f"invalid Wind date: {row.trade_date!r}")
        excel_row = idx + 2
        rows_payload.append(f"{row.bond_code}\t{row.trade_date}")
        for metric in row.metrics:
            col, template, _ = _BATCH_METRIC_COLS[metric]
            formula_specs.append(f"{col}{excel_row}::={template.format(row=excel_row)}")
            active_cols.append(f"{col}{excel_row}")
    return {
        "batch_id": batch.batch_id,
        "rows_tsv": "\n".join(rows_payload),
        "formulas": "\n".join(formula_specs),
        "active_cells": "\n".join(active_cols),
        "row_count": len(batch.rows),
    }


def parse_batch_snapshot(raw: str, batch, *, session_tag: str | None = None, workbook_name: str | None = None) -> list[dict]:
    """Validate and parse a multi-metric batch snapshot returned by Excel/Wind."""
    lines = [line for line in (raw or "").splitlines() if line.strip() != ""]
    idx = 0
    if session_tag is not None and (not lines or not lines[0].startswith("WORKBOOK::")):
        raise WindDriverUnavailableError("WIND_WORKBOOK_TAG_MISMATCH")
    if lines and lines[0].startswith("WORKBOOK::"):
        wb_parts = lines[0].split("::")
        if session_tag is not None and (len(wb_parts) != 3 or wb_parts[2].strip() != session_tag
                                        or (workbook_name is not None and wb_parts[1] != workbook_name)):
            raise WindDriverUnavailableError("WIND_WORKBOOK_TAG_MISMATCH")
        idx = 1
    if idx >= len(lines) or lines[idx].strip() != f"BATCH::{batch.batch_id}":
        raise WindDriverUnavailableError("WIND_BATCH_ID_MISMATCH")
    data_lines = lines[idx + 1:]
    if len(data_lines) != len(batch.rows):
        raise WindDriverUnavailableError(f"WIND_BATCH_ROW_COUNT_MISMATCH:{len(data_lines)}!={len(batch.rows)}")
    parsed_rows: list[dict] = []
    metric_order = ("avg_price", "face_volume", "amount", "balance")
    for row_idx, (expected_row, line) in enumerate(zip(batch.rows, data_lines, strict=True)):
        parts = line.split("\t")
        if len(parts) != 6:
            raise WindDriverUnavailableError("WIND_BATCH_MALFORMED_ROW")
        echo_code, echo_date = parts[0].strip(), parts[1].strip()
        if echo_code != expected_row.bond_code or echo_date != expected_row.trade_date:
            raise WindDriverUnavailableError(
                f"WIND_BATCH_KEY_MISMATCH:{echo_code}/{echo_date}!={expected_row.bond_code}/{expected_row.trade_date}"
            )
        col_cells = dict(zip(metric_order, parts[2:6], strict=True))
        entry: dict = {
            "bond_code": expected_row.bond_code,
            "trade_date": expected_row.trade_date,
            "confirmed": True,
            "status": "ok",
        }
        excel_row = row_idx + 2
        for metric in metric_order:
            cell_raw = col_cells[metric].strip()
            if "::" in cell_raw:
                formula_echo, val_echo = cell_raw.split("::", 1)
                formula_echo = formula_echo.strip()
                val_echo = val_echo.strip()
                if metric in expected_row.metrics:
                    expected = "=" + _BATCH_METRIC_COLS[metric][1].format(row=excel_row)
                    if formula_echo.casefold() != expected.casefold():
                        raise WindDriverUnavailableError(f"WIND_FORMULA_MISMATCH:{metric}")
                else:
                    if formula_echo or val_echo != "__BLANK__":
                        raise WindDriverUnavailableError(f"WIND_UNREQUESTED_CELL_NOT_EMPTY:{metric}")
                    continue
            else:
                raise WindDriverUnavailableError(f"WIND_FORMULA_MISSING:{metric}")
            val = None if val_echo == "__BLANK__" else val_echo
            state = cell_state(val)
            if state not in ("number", "blank"):
                raise WindDriverUnavailableError(f"WIND_CELL_UNCONFIRMED:{metric}:{state}")
            _, _, field_name = _BATCH_METRIC_COLS[metric]
            entry[field_name] = parse_wind_cell_value(val)
        parsed_rows.append(entry)
    return parsed_rows


_WORKBOOK_OPEN_SCRIPT = r'''
on run argv
  set sessionTag to item 1 of argv
  tell application id "com.microsoft.Excel"
    set wb to make new workbook
    set ws to worksheet 1 of wb
    set value of range "G1" of ws to sessionTag
    return name of wb
  end tell
end run
'''

_WORKBOOK_CLOSE_SCRIPT = r'''
on run argv
  set wbName to item 1 of argv
  set sessionTag to item 2 of argv
  tell application id "com.microsoft.Excel"
    try
      set w to workbook wbName
      set ws to worksheet 1 of w
      if (value of range "G1" of ws as text) is sessionTag then
        close w saving no
        return "CLOSED"
      end if
    end try
  end tell
  return "NOT_OWNED"
end run
'''

_WORKBOOK_BATCH_SCRIPT = r'''
on run argv
  set wbName to item 1 of argv
  set sessionTag to item 2 of argv
  set batchId to item 3 of argv
  set rowsTsv to item 4 of argv
  set formulasText to item 5 of argv
  set stableSeconds to (item 6 of argv) as integer
  set rowCount to (item 7 of argv) as integer
  set rowLines to paragraphs of rowsTsv
  set formulaLines to paragraphs of formulasText
  tell application id "com.microsoft.Excel"
    set targetWb to missing value
    try
      set w to workbook wbName
      set wsCheck to worksheet 1 of w
      if (value of range "G1" of wsCheck as text) is sessionTag then
        set targetWb to w
      end if
    end try
    if targetWb is missing value then error "WIND_WORKBOOK_LOST" number 1
    set ws to worksheet 1 of targetWb
    set value of range "A1:F80" of ws to ""
    set value of range "H1" of ws to batchId
    set rIdx to 2
    repeat with lineText in rowLines
      set t to lineText as text
      if t is not "" then
        set AppleScript's text item delimiters to (ASCII character 9)
        set pair to text items of t
        set AppleScript's text item delimiters to ""
        set value of range ("A" & rIdx) of ws to (item 1 of pair)
        set value of range ("B" & rIdx) of ws to (item 2 of pair)
        set rIdx to rIdx + 1
      end if
    end repeat
    repeat with fLine in formulaLines
      set cellSpec to fLine as text
      if cellSpec is not "" then
        set AppleScript's text item delimiters to "::"
        set specParts to text items of cellSpec
        set AppleScript's text item delimiters to ""
        set formula of range (item 1 of specParts) of ws to (item 2 of specParts)
      end if
    end repeat
    set prevSnap to ""
    set stableSince to -1
    set elapsed to 0
    set outLines to {"BATCH::" & batchId}
    set finished to false
    repeat while elapsed < 180
      set snap to ""
      set allReady to true
      set actualTag to (value of range "G1" of ws as text)
      set actualBatch to (value of range "H1" of ws as text)
      set candidateLines to {"WORKBOOK::" & (name of targetWb) & "::" & actualTag, "BATCH::" & actualBatch}
      repeat with i from 2 to (rowCount + 1)
        set cVal to (value of range ("A" & i) of ws) as text
        set dVal to (value of range ("B" & i) of ws) as text
        set rowParts to {cVal, dVal}
        repeat with colLetter in {"C", "D", "E", "F"}
          set addr to (colLetter as text) & i
          set fText to (formula of range addr of ws) as text
          if fText is "" then
            set end of rowParts to "::__BLANK__"
            set snap to snap & "_|"
          else
            set v to value of range addr of ws
            if v is missing value then
              set end of rowParts to (fText & "::__BLANK__")
              set snap to snap & "__BLANK__|"
            else if (class of v) is in {integer, real} then
              set end of rowParts to (fText & "::" & (v as text))
              set snap to snap & (v as text) & "|"
            else
              set allReady to false
              set end of rowParts to (fText & "::--pending--")
              set snap to snap & "--pending--|"
            end if
          end if
        end repeat
        set AppleScript's text item delimiters to (ASCII character 9)
        set end of candidateLines to (rowParts as text)
        set AppleScript's text item delimiters to ""
      end repeat
      if allReady then
        if snap is prevSnap then
          if stableSince < 0 then set stableSince to elapsed
          if (elapsed - stableSince) ≥ stableSeconds then
            set outLines to candidateLines
            set finished to true
            exit repeat
          end if
        else
          set prevSnap to snap
          set stableSince to -1
        end if
      else
        set prevSnap to ""
        set stableSince to -1
      end if
      delay 0.5
      set elapsed to elapsed + 0.5
    end repeat
    if not finished then error "WIND_STABLE_TIMEOUT" number 1
    set AppleScript's text item delimiters to linefeed
    set outText to outLines as text
    set AppleScript's text item delimiters to ""
    return outText
  end tell
end run
'''


class WindBatchSession:
    """Single-workbook, multi-metric Wind execution session (B08)."""

    def __init__(self, driver: MacOsAppleScriptWindDriver, session_tag: str) -> None:
        self.driver = driver
        self.session_tag = session_tag
        self.workbook_name: str | None = None
        self.control_verified = False

    def _run_script(self, script: str, *args: str, timeout: int = 240) -> str:
        try:
            res = subprocess.run(
                ["osascript", "-e", script, "--", *args],
                capture_output=True, text=True, timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise WindDriverUnavailableError(
                "osascript 执行超过 240 秒未返回（脚本超时，已隔离当前批次）"
            ) from exc
        except subprocess.SubprocessError as exc:
            raise WindDriverUnavailableError(f"osascript failed: {type(exc).__name__}") from exc
        if res.returncode != 0:
            msg = (res.stderr or "").strip()
            if "-1712" in msg:
                raise WindDriverUnavailableError(self.driver.MODAL_HINT)
            if "-1743" in msg or "not authorized" in msg.lower():
                raise WindDriverUnavailableError(
                    "macOS 未授权控制 Excel：系统设置 → 隐私与安全性 → 自动化 → 允许本应用控制 Microsoft Excel"
                )
            if "WIND_STABLE_TIMEOUT" in msg:
                raise WindDriverUnavailableError("Wind 公式在 180 秒内未稳定为数值，未写入结果")
            raise WindDriverUnavailableError(msg[:300] or "osascript failed")
        return res.stdout

    def open_workbook(self) -> str:
        if self.workbook_name is not None:
            return self.workbook_name
        name = self._run_script(_WORKBOOK_OPEN_SCRIPT, self.session_tag, timeout=30).strip()
        if not name:
            raise WindDriverUnavailableError("WIND_WORKBOOK_OPEN_FAILED")
        self.workbook_name = name
        return name

    def run_control(self) -> None:
        """Verify Wind add-in readiness with known historical ground truth (232480007.IB / 2026-10-30)."""
        from backend.app.providers.wind_batches import WindBatch, WindBatchRow
        if self.workbook_name is None:
            self.open_workbook()
        ctrl = WindBatch(
            batch_index=0,
            batch_id=f"{self.session_tag}-ctrl",
            rows=(WindBatchRow("232480007.IB", "IB", "2026-10-30", ("avg_price", "face_volume", "amount")),),
            formula_count=3,
            bond_codes=("232480007.IB",),
        )
        rows = self.run_batch(ctrl)
        if not rows or not rows[0].get("confirmed"):
            raise WindDriverUnavailableError("WIND_CONTROL_CHECK_FAILED: 正控未确认")
        r = rows[0]
        avg_p = r.get("b_dq_avgprice")
        vol_w = r.get("b_dq_volume")
        amt_y = r.get("b_dq_amount")
        if avg_p is None or vol_w is None or amt_y is None:
            raise WindDriverUnavailableError("WIND_CONTROL_CHECK_FAILED: 正控返回空白")
        if avg_p == 0 and vol_w == 0 and amt_y == 0:
            raise WindDriverUnavailableError("WIND_CONTROL_CHECK_FAILED: 正控全零")
        if abs(float(avg_p) - 106.9026) > 0.01 or abs(float(vol_w) - 46000.0) > 0.5 or abs(float(amt_y) - 491751960.0) > 10.0:
            raise WindDriverUnavailableError(
                f"WIND_CONTROL_CHECK_FAILED: 正控数值不符({avg_p}, {vol_w}, {amt_y})"
            )
        self.control_verified = True

    def run_batch(self, batch) -> list[dict]:
        if self.workbook_name is None:
            self.open_workbook()
        matrix = build_batch_matrix(batch)
        raw = self._run_script(
            _WORKBOOK_BATCH_SCRIPT,
            self.workbook_name,
            self.session_tag,
            matrix["batch_id"],
            matrix["rows_tsv"],
            matrix["formulas"],
            "3",
            str(matrix["row_count"]),
        )
        return parse_batch_snapshot(raw, batch, session_tag=self.session_tag, workbook_name=self.workbook_name)

    def close_workbook(self) -> None:
        if self.workbook_name is None:
            return
        try:
            self._run_script(_WORKBOOK_CLOSE_SCRIPT, self.workbook_name, self.session_tag, timeout=20)
        except Exception:
            pass
        finally:
            self.workbook_name = None
            self.control_verified = False
