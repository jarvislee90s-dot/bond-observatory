"""Wind provider: cross-platform adapter around the repository's Wind kernel.

Three drivers, chosen at runtime:
  * ``win_com`` — Windows Excel via ``DispatchEx`` (isolated instance, ``Visible=False``);
  * ``mac_applescript`` — Excel for Mac driven by ``osascript`` with the same b_* formulas;
  * ``none`` — no driver: the DM_ONLY path keeps working and the UI reports Wind as unavailable.

The provider never writes SQLite; it returns a NormalizedBatch with the OK / NO_TRADE /
not-queried three-state split. All value normalisation (unit conversion, pending detection,
confirmed-blank vs unresolved) lives in :mod:`wind_base` so both platforms share it.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, ClassVar

from backend.app.providers.base import BaseProvider, NormalizedBatch, ProviderHealth
from backend.app.providers.wind_base import (
    BaseWindDriver, WindDriverUnavailableError, convert_yuan_to_wan, normalize_ib_day,
    normalize_outstanding, parse_wind_cell_value,
)

from workflow.vendor.wind_excel_fetch.core import METRICS, candidates, formulas, normalize_codes


class WindUnavailableError(RuntimeError):
    """Kept as the provider-level name; drivers raise WindDriverUnavailableError."""


class WindControlError(WindUnavailableError):
    """Positive-control failure, distinct from an absent driver (never silently degraded)."""


# ------------------------------------------------------------------ detection
def detect_driver() -> str:
    if os.name == "nt":
        return "win_com" if _has_win32com() and _excel_installation()[0] else "none"
    if sys.platform == "darwin":
        return "mac_applescript" if shutil.which("osascript") and _excel_installation()[0] else "none"
    return "none"


def _has_win32com() -> bool:
    try:
        import win32com.client  # noqa: F401
    except Exception:
        return False
    return True


def _excel_installation() -> tuple[bool, str | None, list[str]]:
    """Locate Microsoft Excel, including a non-default volume.

    The 2026-12-06 probe report found Excel at
    ``/Volumes/Macintosh HD/Applications/Microsoft Excel.app`` — not ``/Applications``.
    Trusting only the default directory would report "no Wind" on a machine that has a
    working Excel + Wind add-in, so macOS asks LaunchServices for the registered app and
    only then falls back to the common directories.
    """
    if os.name == "nt":
        roots = (
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
        )
        relative_candidates = (
            Path("Microsoft Office") / "root" / "Office16" / "EXCEL.EXE",
            Path("Microsoft Office") / "Office16" / "EXCEL.EXE",
            Path("Microsoft Office") / "Office15" / "EXCEL.EXE",
        )
        for root in roots:
            for rel in relative_candidates:
                candidate = Path(root) / rel
                if candidate.is_file():
                    return True, str(candidate), []
        try:
            import winreg

            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                for subkey in (
                    r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\excel.exe",
                    r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths\excel.exe",
                ):
                    try:
                        with winreg.OpenKey(hive, subkey) as key:
                            val, _ = winreg.QueryValueEx(key, "")
                            cleaned = str(val or "").strip().strip('"')
                            if cleaned and Path(cleaned).is_file():
                                return True, cleaned, []
                    except OSError:
                        continue
        except Exception:
            pass
        which_excel = shutil.which("EXCEL.EXE")
        if which_excel and Path(which_excel).is_file():
            return True, which_excel, []
        return False, None, []
    if sys.platform != "darwin":
        return False, None, []
    versions: list[str] = []
    for candidate in (
        Path("/Applications/Microsoft Excel.app"),
        Path("/Volumes/Macintosh HD/Applications/Microsoft Excel.app"),
        Path.home() / "Applications/Microsoft Excel.app",
    ):
        if candidate.is_dir():
            version = ""
            info = candidate / "Contents" / "Info.plist"
            if info.is_file():
                try:
                    import plistlib
                    with info.open("rb") as stream:
                        version = str(plistlib.load(stream).get("CFBundleShortVersionString") or "")
                except Exception:
                    version = ""
            return True, str(candidate), [v for v in [version] if v]
    if shutil.which("osascript"):
        try:
            result = subprocess.run(
                ["osascript", "-e", 'POSIX path of (path to application id "com.microsoft.Excel")'],
                capture_output=True, text=True, timeout=10,
            )
            if result.returncode == 0:
                location = result.stdout.strip().rstrip("/")
                if location and Path(location).exists():
                    return True, location, []
        except (OSError, subprocess.SubprocessError):
            pass
    return False, None, []


def _wind_addin_present() -> bool:
    """Check whether the Wind Excel add-in is installed on macOS or registered on Windows."""
    if os.name == "nt":
        try:
            import winreg

            checks = (
                (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Office\Excel\Addins\WDF.Addin"),
                (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Office\Excel\Addins\WDF.Addin"),
                (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Office\Excel\Addins\WDF.Addin"),
                (winreg.HKEY_CLASSES_ROOT, "WDF.Addin"),
            )
            for hive, subkey in checks:
                try:
                    with winreg.OpenKey(hive, subkey):
                        return True
                except OSError:
                    continue
        except Exception:
            return False
        return False
    if sys.platform != "darwin":
        return False
    root = Path.home() / "Library/Group Containers/UBF8T346G9.Office/User Content.localized/Add-ins/WindAddin"
    return (root / "bin").is_dir()


def _excel_app_installed() -> bool:
    return _excel_installation()[0]


def build_driver() -> BaseWindDriver | None:
    """Instantiate the platform driver, or None when the platform has no Wind path."""
    if os.name == "nt":
        from backend.app.providers.wind_win import WindowsComWindDriver
        return WindowsComWindDriver()
    if sys.platform == "darwin":
        from backend.app.providers.wind_mac import MacOsAppleScriptWindDriver
        return MacOsAppleScriptWindDriver()
    return None


class WindProvider(BaseProvider):
    """Collect Wind interbank daily rows and exact balances."""

    name: ClassVar[str] = "wind"

    def __init__(self, driver: str | None = None, script_runner=None,
                 wind_driver: BaseWindDriver | None = None) -> None:
        self.driver = driver or detect_driver()
        # Injected in tests so no real Excel is ever launched.
        if wind_driver is not None:
            self._driver = wind_driver
        elif script_runner is not None:
            from backend.app.providers.wind_mac import MacOsAppleScriptWindDriver
            self._driver = MacOsAppleScriptWindDriver(runner=script_runner)
        else:
            self._driver = build_driver()

    # ------------------------------------------------------------------ health
    def check_health(self) -> ProviderHealth:
        if self._driver is not None:
            health = self._driver.probe()
            return ProviderHealth(available=health.available, driver=health.driver or self.driver,
                                  detail=health.detail, checked_at=health.checked_at or _now())
        detail = {
            "win_com": "Excel COM (DispatchEx) 可用",
            "mac_applescript": "Excel for Mac + osascript 可用",
            "none": "未检测到 Excel/Wind 驱动（可继续使用 DM_ONLY）",
        }[self.driver]
        return ProviderHealth(available=self.driver != "none", driver=self.driver,
                              detail=detail, checked_at=_now())

    def probe_report(self) -> dict:
        """Explicit re-detection for the settings card's "重新检测" button."""
        installed, location, versions = _excel_installation()
        addin = _wind_addin_present()
        driver_health = self.check_health()
        return {
            "driver": self.driver,
            "available": driver_health.available,
            "detail": driver_health.detail,
            "excel_installed": installed,
            "excel_path": location,
            "excel_versions": versions,
            "wind_addin_present": addin,
            "osascript": bool(shutil.which("osascript")) if sys.platform == "darwin" else None,
            "win32com": _has_win32com() if os.name == "nt" else None,
            "hint": (
                driver_health.detail if driver_health.available else
                "未找到 Excel" if not installed else
                "Excel 已安装但 Wind 加载项未就绪：打开一次 Excel 并登录 Wind 客户端后重试"
            ),
        }

    def supports_batch_session(self) -> bool:
        """True when this provider uses a single-workbook multi-metric session."""
        if self.driver == "mac_applescript":
            from backend.app.providers.wind_mac import MacOsAppleScriptWindDriver
            return isinstance(self._driver, MacOsAppleScriptWindDriver)
        if self.driver == "win_com":
            from backend.app.providers.wind_win import WindowsComWindDriver
            return isinstance(self._driver, WindowsComWindDriver)
        return False

    def preferred_batch_max_formulas(self) -> int:
        """Windows COM handles much larger single-sheet formula blocks efficiently."""
        from backend.app.providers.wind_batches import DEFAULT_MAX_FORMULAS, WINDOWS_COM_MAX_FORMULAS
        return WINDOWS_COM_MAX_FORMULAS if self.driver == "win_com" else DEFAULT_MAX_FORMULAS

    def open_batch_session(self, session_tag: str, *, should_pause: Callable[[], bool] | None = None):
        """Open a single-workbook batch session and run positive control once."""
        if self.driver == "win_com":
            from backend.app.providers.wind_win import WindowsComWindBatchSession, WindowsComWindDriver
            if not isinstance(self._driver, WindowsComWindDriver):
                raise WindUnavailableError("batch session requires Windows COM Wind driver")
            sess = WindowsComWindBatchSession(self._driver, session_tag)
        elif self.driver == "mac_applescript":
            from backend.app.providers.wind_mac import MacOsAppleScriptWindDriver, WindBatchSession
            if not isinstance(self._driver, MacOsAppleScriptWindDriver):
                raise WindUnavailableError("batch session requires macOS AppleScript Wind driver")
            sess = WindBatchSession(self._driver, session_tag)
        else:
            raise WindUnavailableError("batch session requires a supported Wind driver")
        try:
            sess.open_workbook()
            if should_pause and should_pause():
                sess.close_workbook()
                return None
            sess.run_control()
        except WindDriverUnavailableError as exc:
            sess.close_workbook()
            msg = str(exc)
            if "正控" in msg or "CONTROL" in msg.upper():
                raise WindControlError(msg) from exc
            raise WindUnavailableError(msg) from exc
        return sess

    def normalize_batch_rows(self, batch, raw_rows: list[dict], imported_at: str | None = None) -> dict[str, dict]:
        """Normalize one WindBatch's raw rows into per-bond ``ib`` / ``balance`` records."""
        ts = imported_at or _now()
        by_bond: dict[str, dict] = {}
        for row_spec, raw_row in zip(batch.rows, raw_rows, strict=True):
            code = row_spec.bond_code
            bucket = by_bond.setdefault(code, {"ib": [], "balance": []})
            if any(m in row_spec.metrics for m in ("avg_price", "face_volume", "amount")):
                # Check explicit zero vs blank for NO_TRADE basis.
                vals = [raw_row.get(k) for k in ("b_dq_avgprice", "b_dq_volume", "b_dq_amount")]
                enriched = dict(raw_row)
                if enriched.get("confirmed") and all(v is not None and float(v) == 0.0 for v in vals):
                    enriched["no_trade_basis"] = "wind_explicit_zero"
                elif enriched.get("confirmed") and all(v is None for v in vals):
                    enriched["no_trade_basis"] = "wind_stable_blank"
                mapped_ib = normalize_ib_day(code, enriched, ts)
                if mapped_ib is not None:
                    bucket["ib"].append(mapped_ib)
            if "balance" in row_spec.metrics:
                mapped_out = normalize_outstanding(code, {
                    "trade_date": row_spec.trade_date,
                    "b_info_outstandingbalance": raw_row.get("b_info_outstandingbalance"),
                    "confirmed": raw_row.get("confirmed"),
                    "status": raw_row.get("status"),
                }, ts)
                if mapped_out is not None:
                    bucket["balance"].append(mapped_out)
        return by_bond

    def close(self) -> None:
        if self._driver is not None:
            self._driver.close()

    # -------------------------------------------------------------------- TET
    def transform_query(self, params: dict) -> dict:
        """Split the requested dates by Wind source.

        ``kind`` is ``"ib"`` for interbank daily quotes, ``"balance"`` for exact
        outstanding balances, or ``"both"`` (legacy).  The executor calls the two sources
        independently: an already-answered price/volume date must not be requested again
        just because its balance is missing, and an exchange bond must never receive an
        interbank quote request.
        """
        codes = normalize_codes(params.get("codes") or [params.get("bondCode") or ""])
        start, end = params["start"], params["end"]
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        days = params.get("dates")
        if days is None:
            days = [d.isoformat() for d in candidates(first, last)]
        else:
            # The executor passes exactly the missing dates; they must lie inside the window.
            for day in days:
                if not start <= day <= end:
                    raise ValueError(f"Wind date outside window: {day}")
        kind = params.get("kind") or "both"
        if kind not in ("both", "ib", "balance"):
            raise ValueError(f"unknown Wind source kind: {kind}")
        return {"codes": codes, "start": start, "end": end, "days": list(days), "kind": kind}

    def extract_raw(self, query: dict) -> Any:
        if self.driver == "none" or self._driver is None:
            raise WindUnavailableError("no Wind driver available")
        rows: dict[str, dict[str, Any]] = {}
        kind = query.get("kind", "both")
        try:
            for code in query["codes"]:
                market = code.rsplit(".", 1)[-1].upper()
                ib: list[dict] = []
                balance: list[dict] = []
                if kind in ("both", "ib") and market == "IB":
                    ib = self._driver.fetch_interbank_daily(code, query["days"])
                if kind in ("both", "balance"):
                    balance = self._driver.fetch_historical_outstanding(code, query["days"])
                rows[code] = {"ib": ib, "balance": balance, "market": market}
        except WindDriverUnavailableError as exc:
            message = str(exc)
            if "正控" in message or "control" in message.lower():
                raise WindControlError(message) from exc
            raise WindUnavailableError(message) from exc
        finally:
            # Each fetch owns its workbook; close it even when a later bond fails.
            self._driver.close()
        return {"rows": rows, "query": query}

    def transform_data(self, raw: Any, query: dict) -> NormalizedBatch:
        batch = NormalizedBatch()
        imported_at = _now()
        for code, series in raw["rows"].items():
            for row in series.get("ib") or []:
                mapped = normalize_ib_day(code, row, imported_at)
                if mapped is not None:
                    batch.wind_interbank_daily.append(mapped)
            for row in series.get("balance") or []:
                # Only confirmed cells may become exact rows; unresolved stays a gap.
                mapped = normalize_outstanding(code, row, imported_at)
                if mapped is not None:
                    batch.historical_outstanding.append(mapped)
        return batch


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def wind_formula_rows(day_index: int) -> list[str]:
    """The exact b_* formulas for one row (shared by COM and AppleScript drivers)."""
    return formulas(day_index)


__all__ = [
    "WindProvider", "WindUnavailableError", "WindDriverUnavailableError", "detect_driver",
    "wind_formula_rows", "METRICS", "build_driver", "normalize_ib_day", "normalize_outstanding",
    "convert_yuan_to_wan", "parse_wind_cell_value", "_excel_installation", "_wind_addin_present",
]
