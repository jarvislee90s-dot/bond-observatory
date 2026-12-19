from __future__ import annotations

import builtins
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI is only available on Windows")
def test_dpapi_and_aes_gcm_roundtrip_on_windows(monkeypatch, tmp_path):
    from backend.app.providers import dm_credentials

    monkeypatch.setattr(dm_credentials, "get_data_dir", lambda: tmp_path)

    payload = b"secret-bond-payload-" * 8
    protected = dm_credentials._dpapi(payload, True)
    assert protected != payload
    assert dm_credentials._dpapi(protected, False) == payload

    dm_credentials.save_dm_credentials("alice@example.com", "p@ssw0rd!")
    assert dm_credentials.load_dm_credentials() == ("alice@example.com", "p@ssw0rd!")


def test_cell_state_treats_excel_com_error_integers_as_pending():
    from backend.app.providers.wind_base import cell_state

    # Signed 32-bit COM error codes (e.g. -2146826246 == 0x800A07FA == #N/A / #BUSY!).
    for code in (-2146826246, 0x800A07FA, -2146826281, -2146826288, 0x800A07DF, 2146826246):
        assert cell_state(code) == "pending"

    assert cell_state(True) == "invalid"
    assert cell_state(False) == "invalid"
    assert cell_state(0) == "number"
    assert cell_state(100.122) == "number"


def test_launch_chrome_hides_window_only_when_headless_on_windows(monkeypatch, tmp_path):
    from backend.app.providers import dm_cdp

    monkeypatch.setattr(dm_cdp, "detect_chromium_executable", lambda: Path("C:/Chrome/chrome.exe"))
    monkeypatch.setattr(dm_cdp, "get_dm_profile_dir", lambda: tmp_path)
    monkeypatch.setattr(dm_cdp.os, "name", "nt")
    if not hasattr(dm_cdp.subprocess, "STARTUPINFO"):
        monkeypatch.setattr(
            dm_cdp.subprocess,
            "STARTUPINFO",
            lambda: SimpleNamespace(dwFlags=0, wShowWindow=1),
            raising=False,
        )
    if not hasattr(dm_cdp.subprocess, "STARTF_USESHOWWINDOW"):
        monkeypatch.setattr(dm_cdp.subprocess, "STARTF_USESHOWWINDOW", 1, raising=False)

    calls: list[tuple[list[str], dict]] = []

    def fake_popen(args, **kwargs):
        calls.append((args, kwargs))
        return SimpleNamespace(pid=1234)

    monkeypatch.setattr(dm_cdp.subprocess, "Popen", fake_popen)

    dm_cdp.launch_chrome(9222, headless=True)
    dm_cdp.launch_chrome(9223, headless=False)

    headless_args, headless_kwargs = calls[0]
    visible_args, visible_kwargs = calls[1]

    assert "--headless=new" in headless_args
    assert "startupinfo" in headless_kwargs
    assert headless_kwargs["startupinfo"].wShowWindow == 0
    assert "creationflags" in headless_kwargs

    assert "--headless=new" not in visible_args
    assert "startupinfo" not in visible_kwargs
    assert "creationflags" not in visible_kwargs
    assert "start_new_session" not in visible_kwargs


def test_sidecar_spec_contains_windows_wind_hiddenimports():
    spec_path = Path(__file__).resolve().parents[2] / "backend" / "bond_observatory_sidecar.spec"
    text = spec_path.read_text(encoding="utf-8")
    assert '"backend.app.providers.wind_win"' in text
    assert '"backend.app.providers.wind_batches"' in text


def test_supports_batch_session_does_not_import_wind_mac_on_non_mac(monkeypatch):
    from backend.app.providers.wind_provider import WindProvider

    real_import = builtins.__import__

    def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "backend.app.providers.wind_mac":
            raise AssertionError("wind_mac should not be imported when driver != mac_applescript")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", guarded_import)
    provider = WindProvider(driver="win_com", wind_driver=SimpleNamespace())
    assert provider.supports_batch_session() is False


def test_windows_excel_installation_falls_back_to_msi_registry_and_which(monkeypatch, tmp_path):
    from backend.app.providers import wind_provider

    host_path_cls = type(tmp_path)
    monkeypatch.setattr(wind_provider, "Path", host_path_cls)
    monkeypatch.setattr(wind_provider.os, "name", "nt")
    pf = tmp_path / "Program Files"
    pf86 = tmp_path / "Program Files (x86)"
    monkeypatch.setenv("PROGRAMFILES", str(pf))
    monkeypatch.setenv("PROGRAMFILES(X86)", str(pf86))

    msi_excel = pf / "Microsoft Office" / "Office15" / "EXCEL.EXE"
    msi_excel.parent.mkdir(parents=True)
    msi_excel.write_bytes(b"exe")

    installed, location, _ = wind_provider._excel_installation()
    assert installed is True
    assert host_path_cls(location) == msi_excel

    # Remove MSI file and verify shutil.which fallback works when registry doesn't match.
    msi_excel.unlink()
    which_excel = tmp_path / "CustomOffice" / "EXCEL.EXE"
    which_excel.parent.mkdir(parents=True)
    which_excel.write_bytes(b"exe")

    monkeypatch.setitem(
        sys.modules,
        "winreg",
        SimpleNamespace(
            HKEY_LOCAL_MACHINE=1,
            HKEY_CURRENT_USER=2,
            HKEY_CLASSES_ROOT=3,
            OpenKey=lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("not found")),
        ),
    )
    monkeypatch.setattr(wind_provider.shutil, "which", lambda name: str(which_excel) if name == "EXCEL.EXE" else None)

    installed, location, _ = wind_provider._excel_installation()
    assert installed is True
    assert host_path_cls(location) == which_excel


def test_windows_wind_addin_present_checks_registry(monkeypatch):
    from backend.app.providers import wind_provider

    monkeypatch.setattr(wind_provider.os, "name", "nt")

    class _KeyCtx:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_open_key(hive, subkey):
        if subkey.endswith("WDF.Addin"):
            return _KeyCtx()
        raise OSError("missing")

    monkeypatch.setitem(
        sys.modules,
        "winreg",
        SimpleNamespace(
            HKEY_LOCAL_MACHINE=1,
            HKEY_CURRENT_USER=2,
            HKEY_CLASSES_ROOT=3,
            OpenKey=fake_open_key,
        ),
    )
    assert wind_provider._wind_addin_present() is True


def test_wind_win_verify_control_uses_int_columns_and_fetch_sets_no_trade_basis(monkeypatch):
    from backend.app.providers.wind_base import CONTROL_EXPECTED
    from backend.app.providers.wind_win import WindowsComWindDriver

    driver = WindowsComWindDriver()

    class _Cell:
        def __init__(self):
            self.Value2 = None
            self.Formula = None
            self.NumberFormat = None

    class _Sheet:
        def __init__(self):
            self.cells = {}
            self.deleted = False

        def Range(self, _ref):
            return self.cells.setdefault((1, 1), _Cell())

        def Cells(self, row=None, col=None):
            if row is None and col is None:
                return SimpleNamespace(Clear=lambda: self.cells.clear())
            return self.cells.setdefault((row, col), _Cell())

        def Delete(self):
            self.deleted = True

    sheet = _Sheet()
    driver._app = SimpleNamespace(Calculate=lambda: None)
    driver._book = SimpleNamespace(Worksheets=SimpleNamespace(Add=lambda: sheet))
    driver._open = lambda: None

    seen_cols: list[int] = []
    expected_by_col = {
        3: CONTROL_EXPECTED["b_dq_volume"],
        4: CONTROL_EXPECTED["b_dq_amount"],
        5: CONTROL_EXPECTED["b_dq_avgprice"],
    }

    def fake_stable_read(_sheet, column, _rows):
        assert isinstance(column, int)
        seen_cols.append(column)
        return [expected_by_col[column]], True

    monkeypatch.setattr(driver, "_stable_read", fake_stable_read)
    driver.verify_control()
    assert seen_cols == [3, 4, 5]
    assert sheet.deleted is True

    # Now verify fetch_interbank_daily no_trade_basis alignment.
    monkeypatch.setattr(driver, "verify_control", lambda: None)
    monkeypatch.setattr(
        driver,
        "_query",
        lambda _code, batch, _formulas: {
            "b_dq_avgprice": ([0.0, None, 100.5], True),
            "b_dq_volume": ([0.0, None, 100.0], True),
            "b_dq_amount": ([0.0, None, 1005000.0], True),
        },
    )
    rows = driver.fetch_interbank_daily("232680045.IB", ["2026-10-28", "2026-10-29", "2026-10-30"])
    assert rows[0]["no_trade_basis"] == "wind_explicit_zero"
    assert rows[0]["status"] == "no_trade"
    assert rows[1]["no_trade_basis"] == "wind_stable_blank"
    assert rows[1]["status"] == "no_trade"
    assert "no_trade_basis" not in rows[2]
    assert rows[2]["status"] == "ok"


def test_windows_com_batch_session_runs_single_workbook_and_never_imports_wind_mac(monkeypatch):
    from backend.app.providers.wind_base import CONTROL_CODE, CONTROL_DATE, CONTROL_EXPECTED
    from backend.app.providers.wind_batches import WindBatch, WindBatchRow
    from backend.app.providers.wind_provider import WindProvider
    from backend.app.providers.wind_win import WindowsComWindDriver

    real_import = builtins.__import__

    def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "backend.app.providers.wind_mac":
            raise AssertionError("wind_mac should not be imported when driver == win_com")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", guarded_import)

    class _Cell:
        def __init__(self):
            self.Value2 = None
            self.Formula = None
            self.NumberFormat = None

    class _Range:
        def __init__(self, sheet, r1, c1, r2, c2):
            self.sheet = sheet
            self.r1, self.c1, self.r2, self.c2 = r1, c1, r2, c2

        @property
        def Value2(self):
            return tuple(
                tuple(self.sheet.values.get((r, c)) for c in range(self.c1, self.c2 + 1))
                for r in range(self.r1, self.r2 + 1)
            )

        @Value2.setter
        def Value2(self, matrix):
            for dr, row_vals in enumerate(matrix):
                for dc, val in enumerate(row_vals):
                    self.sheet.Cells(self.r1 + dr, self.c1 + dc).Value2 = val

        @property
        def Formula(self):
            return None

        @Formula.setter
        def Formula(self, matrix):
            for dr, row_vals in enumerate(matrix):
                for dc, val in enumerate(row_vals):
                    self.sheet.Cells(self.r1 + dr, self.c1 + dc).Formula = val

        @property
        def NumberFormat(self):
            return None

        @NumberFormat.setter
        def NumberFormat(self, fmt):
            for r in range(self.r1, self.r2 + 1):
                for c in range(self.c1, self.c2 + 1):
                    self.sheet.Cells(r, c).NumberFormat = fmt

    class _CellsProxy:
        def __init__(self, sheet):
            self.sheet = sheet

        def Clear(self):
            self.sheet.cells.clear()
            self.sheet.values.clear()

        def __call__(self, row, col):
            return self.sheet.cells.setdefault((row, col), _Cell())

    class _Sheet:
        def __init__(self):
            self.cells = {}
            self.values = {}
            self.Cells = _CellsProxy(self)

        def Range(self, cell1, cell2):
            # Map coordinates by object identity in self.cells
            coords = {id(v): k for k, v in self.cells.items()}
            r1, c1 = coords[id(cell1)]
            r2, c2 = coords[id(cell2)]
            return _Range(self, r1, c1, r2, c2)

    sheet = _Sheet()
    driver = WindowsComWindDriver()
    driver.stable_seconds = 0.0
    open_calls = []
    close_calls = []

    def fake_open():
        open_calls.append(1)
        driver._app = SimpleNamespace(Calculate=lambda: _populate_values(), CalculationState=0)
        driver._book = SimpleNamespace(Worksheets=lambda _idx: sheet)

    def fake_close():
        close_calls.append(1)
        driver._app = None
        driver._book = None

    def _populate_values():
        # Populate control or business values based on A2 cell.
        code = sheet.cells[(2, 1)].Value2
        if code == CONTROL_CODE:
            sheet.values[(2, 3)] = CONTROL_EXPECTED["b_dq_avgprice"]
            sheet.values[(2, 4)] = CONTROL_EXPECTED["b_dq_volume"]
            sheet.values[(2, 5)] = CONTROL_EXPECTED["b_dq_amount"]
        else:
            sheet.values[(2, 3)] = 101.25
            sheet.values[(2, 4)] = 5000.0
            sheet.values[(2, 5)] = 50625000.0
            sheet.values[(2, 6)] = 10.5
            sheet.values[(3, 6)] = 20.0

    monkeypatch.setattr(driver, "_open", fake_open)
    monkeypatch.setattr(driver, "close", fake_close)
    monkeypatch.setattr(driver, "_sheet", lambda: sheet)

    provider = WindProvider(driver="win_com", wind_driver=driver)
    assert provider.supports_batch_session() is True
    assert provider.preferred_batch_max_formulas() == 400

    sess = provider.open_batch_session("win-test")
    assert sess is not None
    assert sess.control_verified is True
    assert len(open_calls) == 1

    batch = WindBatch(
        batch_index=1,
        batch_id="win-test-wb-1",
        rows=(
            WindBatchRow("102480879.IB", "IB", "2026-10-19", ("avg_price", "face_volume", "amount", "balance")),
            WindBatchRow("102480879.SZ", "SZ", "2026-10-19", ("balance",)),
        ),
        formula_count=5,
        bond_codes=("102480879.IB", "102480879.SZ"),
    )
    out = sess.run_batch(batch)
    assert len(out) == 2
    assert out[0]["confirmed"] is True
    assert out[0]["b_dq_avgprice"] == 101.25
    assert out[0]["b_info_outstandingbalance"] == 10.5
    assert out[1]["confirmed"] is True
    assert out[1]["b_dq_avgprice"] is None
    assert out[1]["b_info_outstandingbalance"] == 20.0
    assert len(open_calls) == 1

    sess.close_workbook()
    assert len(close_calls) == 1
    assert sess.workbook_name is None


def test_search_issuers_only_filters_non_bond_issuers():
    from backend.app.providers.dm_provider import DMProvider

    class _FakeClient:
        def __init__(self):
            self.calls = []

        def search(self, keyword, page_size=20):
            self.calls.append((keyword, page_size))
            return {
                "comInfoWithScore": {
                    "results": [
                        {"comUniCode": 304317150, "comFullName": "大连金湾网苑", "comShortName": None, "bondIssueStatus": 0},
                        {"comUniCode": 10254578, "comFullName": "珠海汇金科技股份有限公司", "comShortName": "汇金科技", "bondIssueStatus": 0},
                        {"comUniCode": 10002770, "comFullName": "珠海华发实业股份有限公司", "comShortName": "华发股份", "bondIssueStatus": 1},
                        {"comUniCode": 10005701, "comFullName": "珠海格力集团有限公司", "comShortName": None, "bondIssueStatus": 1},
                    ]
                }
            }

        def close(self):
            pass

    fake_client = _FakeClient()
    provider = DMProvider()
    provider._client = lambda force=False: fake_client

    res = provider.search_issuers_only("珠海", limit=20)
    assert fake_client.calls == [("珠海", 100)]
    codes = [item["com_uni_code"] for item in res["issuers"]]
    assert codes == [10002770, 10005701]


def test_contiguous_trading_ranges_merges_weekends_and_holidays_but_splits_covered_days():
    from backend.app.services.import_runner import contiguous_trading_ranges

    open_days = [
        "2026-09-30",  # Wed before National Day holiday
        "2026-10-08",  # Thu after holiday
        "2026-10-09",  # Fri
        "2026-10-12",  # Mon (across weekend)
        "2026-10-13",  # Tue
    ]
    # All open days missing -> 1 single merged window across holiday + weekend
    assert contiguous_trading_ranges(open_days, open_days) == [("2026-09-30", "2026-10-13")]
    # 2026-10-09 already covered -> splits around it so covered day is not re-fetched
    missing_with_hole = ["2026-09-30", "2026-10-08", "2026-10-12", "2026-10-13"]
    assert contiguous_trading_ranges(missing_with_hole, open_days) == [
        ("2026-09-30", "2026-10-08"),
        ("2026-10-12", "2026-10-13"),
    ]
