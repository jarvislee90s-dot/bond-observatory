"""Three-state gap planning: what actually needs fetching for one bond.

The planner is the single source of truth used by preflight estimates, plan creation and
resume. All three must agree, otherwise a resumed run can silently skip or repeat work.

Three-state rules (frozen in the phase-2 invariants):
  * ``wind_interbank_daily``: a row with OK or NO_TRADE is *answered* — never re-fetched,
    and NO_TRADE never excuses a different date.
  * ``historical_outstanding``: only ``is_approx = 0`` is exact; missing or ``is_approx = 1``
    is a Wind gap.
  * DM coverage is measured by ``dm_valuations`` (the increment ruler).
"""
from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, Field


ChannelMode = Literal["DM_WIND", "DM_ONLY"]
ActionType = Literal["FULL", "INCREMENTAL", "WIND_GAP_ONLY", "SKIP"]


class GapPlannerError(RuntimeError):
    """Raised when a window cannot be planned (e.g. no calendar for the market)."""


class BondGapPlan(BaseModel):
    bond_code: str
    market: str
    action_type: ActionType
    dm_missing_dates: list[str] = Field(default_factory=list)
    dm_review_dates: list[str] = Field(default_factory=list)
    wind_ib_missing_dates: list[str] = Field(default_factory=list)
    wind_out_missing_dates: list[str] = Field(default_factory=list)
    skipped_ok_or_notrade_days: int = 0
    target_start: str | None = None
    target_end: str | None = None
    # Review evidence is preserved in checkpoint/plan output.  A date is listed in
    # ``dm_review_dates`` only when the persisted collection checkpoint shows a pagination
    # interruption or partial import — zero trades alone never implies missing collection.
    dm_review_reason: dict[str, str] = Field(default_factory=dict)
    dm_coverage_known: bool = True
    dm_coverage_note: str | None = None
    calendar_coverage: dict | None = None
    # Round-5 valuation state evidence carried in the plan/checkpoint:
    # dates where the source explicitly returned an empty valuation (confirmed empty, no
    # rows manufactured), dates whose extraction failed (never treated as empty), the
    # bond's own valuation expectation floor (listing date when known, else issue date)
    # and lifecycle flags for the UI (outside life / no open trading days).
    dm_confirmed_empty_dates: list[str] = Field(default_factory=list)
    dm_failed_dates: list[str] = Field(default_factory=list)
    dm_listing_date: str | None = None
    dm_expected_from: str | None = None
    dm_first_valuation_date: str | None = None
    outside_life: bool = False
    no_trading_days: bool = False
    fundamentals_pending: bool = False
    skip_reason: str | None = None
    wind_out_expected_from: str | None = None

    def needs_work(self) -> bool:
        return self.action_type != "SKIP"


def calendar_gaps(connection: sqlite3.Connection, market: str, start: date, end: date) -> list[list[str]]:
    """Return missing-calendar spans for one market inside ``start..end`` (inclusive).

    Coverage is verified day-by-day against ``market_calendar``; weekdays are never assumed
    to be open or closed.  A missing day breaks the window into spans; when none of the
    window is recorded the whole range is returned as one locatable gap.
    """
    start_iso, end_iso = start.isoformat(), end.isoformat()
    recorded = {
        row[0] for row in connection.execute(
            "SELECT trade_date FROM market_calendar WHERE market=? AND trade_date BETWEEN ? AND ?",
            (market, start_iso, end_iso),
        )
    }
    gaps: list[list[str]] = []
    cursor = start
    gap_start: date | None = None
    while cursor <= end:
        if cursor.isoformat() not in recorded:
            if gap_start is None:
                gap_start = cursor
        elif gap_start is not None:
            gaps.append([gap_start.isoformat(), (cursor - timedelta(days=1)).isoformat()])
            gap_start = None
        cursor += timedelta(days=1)
    if gap_start is not None:
        gaps.append([gap_start.isoformat(), end_iso])
    return gaps


def calendar_coverage(connection: sqlite3.Connection, market: str, start: date, end: date) -> dict:
    """Explicit coverage descriptor for a market/window; never fabricates weekday data."""
    gaps = calendar_gaps(connection, market, start, end)
    total_days = (end - start).days + 1
    missing_days = sum(
        (date.fromisoformat(hi) - date.fromisoformat(lo)).days + 1 for lo, hi in gaps
    )
    return {
        "market": market,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "covered": not gaps,
        "covered_days": total_days - missing_days,
        "total_days": total_days,
        "gaps": gaps,
        "all_missing": bool(gaps) and len(gaps) == 1 and gaps[0][0] == start.isoformat() and gaps[0][1] == end.isoformat(),
    }


def _trading_days(connection: sqlite3.Connection, market: str, start: date, end: date) -> list[str]:
    """Open days for the window; raises a locatable error on missing calendar coverage.

    A partially covered window or a completely missing window is not silently guessed from
    weekdays: callers get the market, the missing spans and an actionable hint so the user
    can sync/fill the calendar first.  Known closed days are simply skipped.
    """
    coverage = calendar_coverage(connection, market, start, end)
    if not coverage["covered"]:
        spans = "、".join(f"{lo}~{hi}" for lo, hi in coverage["gaps"])
        kind = "整段缺失" if coverage["all_missing"] else "缺失日历段"
        raise GapPlannerError(
            f"CALENDAR_MISSING:{market}:{spans}（{kind}，请先同步或补录 {market} 市场交易日历后重试）"
        )
    return [row[0] for row in connection.execute(
        "SELECT trade_date FROM market_calendar WHERE market=? AND is_open=1 "
        "AND trade_date BETWEEN ? AND ? ORDER BY trade_date",
        (market, start.isoformat(), end.isoformat()),
    )]



def known_bond_lookup(connection: sqlite3.Connection, code: str):
    return connection.execute("SELECT 1 FROM bonds WHERE bond_code=?", (code,)).fetchone()


def _review_evidence(connection: sqlite3.Connection, code: str, start: str, end: str) -> tuple[list[str], dict[str, str]]:
    """Dates needing trade/valuation re-check from persisted partial-import evidence.

    Only explicit metadata in a prior checkpoint (``review_dates`` /
    ``pagination_interrupted_dates`` / ``partial_import_dates``) counts; a bond with zero
    trades but complete valuation coverage is never flagged.
    """
    dates: set[str] = set()
    reasons: dict[str, str] = {}
    try:
        rows = connection.execute(
            "SELECT status, checkpoint_json FROM import_plan_items WHERE bond_code=? "
            "AND checkpoint_json IS NOT NULL "
            "AND (checkpoint_json LIKE '%review_%' OR checkpoint_json LIKE '%pagination_interrupted_dates%' "
            "OR checkpoint_json LIKE '%partial_%') "
            "ORDER BY updated_at ASC, rowid ASC",
            (code,),
        ).fetchall()
    except sqlite3.DatabaseError:
        return [], {}
    import json as _json
    for status, raw in rows:
        try:
            checkpoint = _json.loads(raw or "{}")
        except ValueError:
            continue
        if not isinstance(checkpoint, dict):
            continue
        for key in ("review_dates", "pagination_interrupted_dates", "partial_import_dates"):
            values = checkpoint.get(key)
            if isinstance(values, list):
                for day in values:
                    if isinstance(day, str) and start <= day <= end:
                        dates.add(day)
                        reasons[day] = key
        if checkpoint.get("partial_import") and isinstance(checkpoint.get("partial_dates"), list):
            for day in checkpoint["partial_dates"]:
                if isinstance(day, str) and start <= day <= end:
                    dates.add(day)
                    reasons[day] = "partial_import"
        if status == "DONE":
            for day in checkpoint.get("review_cleared_dates") or []:
                if isinstance(day, str) and start <= day <= end:
                    dates.discard(day)
                    reasons.pop(day, None)
    return sorted(dates), reasons

def _valuation_evidence(connection: sqlite3.Connection, code: str, start: str, end: str) -> dict:
    """Persisted source-state evidence for valuation dates (never inferred from age).

    Reads only explicit metadata written by a previous run: confirmed empty dates
    (source answered null) and extraction failures.  A bond with no rows and no such
    evidence has unknown coverage — never "failed" merely because it is old.
    """
    empty: dict[str, str] = {}
    failed: dict[str, str] = {}
    complete_through: str | None = None
    try:
        rows = connection.execute(
            "SELECT checkpoint_json FROM import_plan_items WHERE bond_code=? "
            "AND checkpoint_json IS NOT NULL ORDER BY updated_at DESC LIMIT 20",
            (code,),
        ).fetchall()
    except sqlite3.DatabaseError:
        return {"empty": {}, "failed": {}, "complete_through": None}
    import json as _json
    for (raw,) in rows:
        try:
            checkpoint = _json.loads(raw or "{}")
        except ValueError:
            continue
        if not isinstance(checkpoint, dict):
            continue
        for day in checkpoint.get("confirmed_empty_dates") or []:
            if isinstance(day, str) and start <= day <= end:
                empty.setdefault(day, str(checkpoint.get("empty_reason") or "source_null"))
        for day in checkpoint.get("extraction_failed_dates") or []:
            if isinstance(day, str) and start <= day <= end:
                failed.setdefault(day, str(checkpoint.get("failed_reason") or "extract_failed"))
        through = checkpoint.get("dm_complete_through") or (checkpoint.get("dm_windows") or {}).get("complete_through")
        if isinstance(through, str) and start <= through <= end:
            complete_through = max(complete_through or through, through)
    return {"empty": empty, "failed": failed, "complete_through": complete_through}


def _bond_listing_date(bond_meta: dict) -> str | None:
    import json as _json
    extra = bond_meta.get("extra_json")
    if isinstance(extra, str) and extra:
        try:
            value = (_json.loads(extra) or {}).get("list_date")
            if isinstance(value, str) and len(value) == 10:
                return value
        except ValueError:
            pass
    if isinstance(bond_meta.get("list_date"), str) and len(str(bond_meta["list_date"])) == 10:
        return str(bond_meta["list_date"])
    return None


def _date_set(connection: sqlite3.Connection, sql: str, values: list) -> set[str]:
    return {row[0] for row in connection.execute(sql, values)}


def compute_bond_gap(
    connection: sqlite3.Connection,
    bond_meta: dict,
    date_start: str,
    date_end: str,
    channel_mode: ChannelMode,
    backfill_wind_gaps: bool,
) -> BondGapPlan:
    code = str(bond_meta["bond_code"])
    market = str(bond_meta["market"])
    requested_start, requested_end = date.fromisoformat(date_start), date.fromisoformat(date_end)

    issue = bond_meta.get("issue_date") or bond_meta.get("interest_start")
    listing = _bond_listing_date(bond_meta)
    life_start = issue or listing
    if bond_meta.get("fundamentals_status") == "pending":
        return BondGapPlan(
            bond_code=code, market=market, action_type="SKIP",
            fundamentals_pending=True, skip_reason="待核基本要素",
            target_start=requested_start.isoformat(), target_end=requested_end.isoformat(),
        )

    # Clip to the bond's own life: fetching before issue or after maturity is meaningless and
    # would inflate every estimate.  Valuation expectation starts at the listing date when
    # known (never older than issue/interest start), because a bond may list after issue and
    # a valuation is not expected on its interest-start day if listing is later.
    maturity = bond_meta.get("maturity_date")
    if life_start and date.fromisoformat(life_start) > requested_end:
        return BondGapPlan(
            bond_code=code, market=market, action_type="SKIP",
            outside_life=True, skip_reason="区间在发行前",
            target_start=life_start, target_end=requested_end.isoformat(),
            dm_listing_date=listing,
        )
    start = max(requested_start, date.fromisoformat(life_start)) if life_start else requested_start
    end = min(requested_end, date.fromisoformat(maturity)) if maturity else requested_end
    if end < start:
        return BondGapPlan(bond_code=code, market=market, action_type="SKIP",
                           outside_life=True, skip_reason="已到期",
                           target_start=start.isoformat(), target_end=end.isoformat(),
                           dm_listing_date=listing)
    expected_from = start
    if listing:
        listing_day = date.fromisoformat(listing)
        expected_from = max(start, listing_day)
    outstanding_anchor = bond_meta.get("interest_start") or bond_meta.get("issue_date") or listing
    outstanding_from = max(requested_start, date.fromisoformat(outstanding_anchor)) if outstanding_anchor else start
    coverage_info = calendar_coverage(connection, market, start, end)
    trading_all = _trading_days(connection, market, start, end)
    if not trading_all:
        return BondGapPlan(bond_code=code, market=market, action_type="SKIP",
                           target_start=start.isoformat(), target_end=end.isoformat(),
                           calendar_coverage=coverage_info, no_trading_days=True,
                           skip_reason="无交易日",
                           dm_listing_date=listing, dm_expected_from=expected_from.isoformat(),
                           wind_out_expected_from=outstanding_from.isoformat())
    trading = [day for day in trading_all if date.fromisoformat(day) >= expected_from]
    if not trading:
        return BondGapPlan(bond_code=code, market=market, action_type="SKIP",
                           target_start=start.isoformat(), target_end=end.isoformat(),
                           calendar_coverage=coverage_info, skip_reason="未上市",
                           dm_listing_date=listing, dm_expected_from=expected_from.isoformat(),
                           wind_out_expected_from=outstanding_from.isoformat())

    is_callable = bool(bond_meta.get("callable_flag")) and not bool(bond_meta.get("perpetual_flag"))
    if is_callable:
        import json as _json
        val_rows = connection.execute(
            "SELECT trade_date, ytm_pct, yte_pct, source_json FROM dm_valuations "
            "WHERE bond_code=? AND trade_date BETWEEN ? AND ?",
            [code, expected_from.isoformat(), end.isoformat()],
        ).fetchall()
        valued = set()
        for t_date, ytm_v, yte_v, s_json in val_rows:
            if (ytm_v is not None and yte_v is None) or (ytm_v is None and yte_v is not None):
                missing_basis = "YTE" if yte_v is None else "YTM"
                confirmed_null = False
                if s_json:
                    try:
                        bs = (_json.loads(s_json) or {}).get("basis_states") or {}
                        confirmed_null = bs.get(missing_basis) == "source_null"
                    except (TypeError, ValueError):
                        pass
                if not confirmed_null:
                    continue
            valued.add(t_date)
    else:
        valued = _date_set(
            connection,
            "SELECT trade_date FROM dm_valuations WHERE bond_code=? AND trade_date BETWEEN ? AND ?",
            [code, expected_from.isoformat(), end.isoformat()],
        )
    first_val_row = connection.execute(
        "SELECT min(trade_date) FROM dm_valuations WHERE bond_code=?", (code,)
    ).fetchone()
    first_valuation_date = first_val_row[0] if first_val_row and first_val_row[0] else None
    dm_missing = sorted(set(trading) - valued)
    # Review evidence: only persisted evidence of a partial/paginated-interrupted import
    # flags dates for re-check; zero trades alone never implies missing collection.
    review_dates, review_reason = _review_evidence(connection, code, expected_from.isoformat(), end.isoformat())
    evidence = _valuation_evidence(connection, code, expected_from.isoformat(), end.isoformat())
    # Coverage known only from actual persisted completeness evidence or a fully valued
    # window; lacking that, a bond with no rows (even an old one) is "unknown", never
    # "failed" and never silently "complete".
    dm_coverage_known = (not dm_missing) or bool(evidence["complete_through"] and evidence["complete_through"] >= end.isoformat())
    dm_coverage_note = None if dm_coverage_known else "历史覆盖未知：缺少可核完整性证据，零行不推断失败"

    # Wind scope: only when the run actually wants Wind. With backfill off, only the days
    # this run touches (the DM gaps) are considered; with it on, the whole window.
    wind_scope: set[str] = set()
    wind_ib_missing: list[str] = []
    wind_out_missing: list[str] = []
    skipped = 0
    if channel_mode == "DM_WIND":
        wind_scope = set(trading if backfill_wind_gaps else dm_missing)
        if market == "IB":
            answered = _date_set(
                connection,
                "SELECT trade_date FROM wind_interbank_daily WHERE bond_code=? AND fetch_status IN ('OK','NO_TRADE') "
                "AND trade_date BETWEEN ? AND ?",
                [code, start.isoformat(), end.isoformat()],
            )
            # OK and NO_TRADE both answer the day.
            skipped = len(set(trading) & answered)
            wind_ib_missing = sorted(wind_scope - answered)
        exact = _date_set(
            connection,
            "SELECT trade_date FROM historical_outstanding WHERE bond_code=? AND is_approx=0 "
            "AND source_label NOT LIKE '待核%' AND trade_date BETWEEN ? AND ?",
            [code, outstanding_from.isoformat(), end.isoformat()],
        )
        # Wind balance starts from verified issue/interest_start date rather than mechanically
        # waiting for listing date; when backfill_wind_gaps is off, include pre-listing
        # outstanding days alongside DM gap days when DM has work for this bond.
        out_scope = set(
            day for day in trading_all if date.fromisoformat(day) >= outstanding_from
        ) if backfill_wind_gaps else (
            set(wind_scope) | (
                {day for day in trading_all
                 if date.fromisoformat(day) >= outstanding_from and date.fromisoformat(day) < expected_from}
                if dm_missing else set()
            )
        )
        wind_out_missing = sorted(out_scope - exact)

    has_dm = bool(dm_missing) or bool(review_dates)
    known_bond = connection.execute("SELECT 1 FROM bonds WHERE bond_code=?", (code,)).fetchone() is not None
    if has_dm:
        action: ActionType = "INCREMENTAL" if known_bond else "FULL"
    elif wind_ib_missing or wind_out_missing:
        action = "WIND_GAP_ONLY"
    else:
        action = "SKIP"

    return BondGapPlan(
        bond_code=code,
        market=market,
        action_type=action,
        dm_missing_dates=dm_missing,
        dm_review_dates=review_dates,
        dm_review_reason=review_reason,
        dm_coverage_known=dm_coverage_known,
        dm_coverage_note=dm_coverage_note,
        calendar_coverage=coverage_info,
        wind_ib_missing_dates=wind_ib_missing,
        wind_out_missing_dates=wind_out_missing,
        skipped_ok_or_notrade_days=skipped,
        target_start=start.isoformat(),
        target_end=end.isoformat(),
        dm_confirmed_empty_dates=sorted(d for d in evidence["empty"] if d in set(dm_missing) or d in set(review_dates)),
        dm_failed_dates=sorted(evidence["failed"]),
        dm_listing_date=listing,
        dm_expected_from=expected_from.isoformat(),
        wind_out_expected_from=outstanding_from.isoformat(),
        dm_first_valuation_date=first_valuation_date,
        skip_reason=("已有覆盖" if action == "SKIP" else None),
    )


#: Default estimator parameters (overridable by callers/tests).  Costs are billed per
#: actual source work: each contiguous DM gap-window (capped at dm_window_days), each Wind
#: 20-row batch, plus measurable run-level startup / positive-control overhead.  Legacy
#: ``*_seconds_override`` parameters pin a whole-source total; that total is allocated to
#: bonds by their actual window/batch share and never added once per bond.
ESTIMATE_DEFAULTS = {
    "row_bytes": 256,
    "dm_window_days": 20,
    "dm_window_seconds": 2.0,
    "dm_startup_seconds": 1.0,
    "dm_trade_density": 0.5,
    "wind_batch_rows": 20,
    "wind_batch_seconds": 13.0,
    "wind_startup_seconds": 3.0,
    "wind_control_seconds": 15.0,
    "dm_seconds_override": None,
    "wind_seconds_override": None,
}


def _dm_windows_for(plan: BondGapPlan, window_days: int) -> int:
    """Actual DM fetch windows for this bond: contiguous spans split at the day cap."""
    days = sorted(set(plan.dm_missing_dates) | set(plan.dm_review_dates))
    if not days:
        return 0
    cap = max(1, int(window_days or 20))
    windows = 0
    run = 1
    for previous, current in zip(days, days[1:]):
        if (date.fromisoformat(current) - date.fromisoformat(previous)).days == 1 and run < cap:
            run += 1
        else:
            windows += 1
            run = 1
    return windows + 1


def _span_batches(days: list[str], batch_rows: int) -> int:
    """Count batches after splitting dates into contiguous spans (matching ImportRunner)."""
    if not days:
        return 0
    ordered = sorted(set(days))
    cap = max(1, int(batch_rows or 20))
    batches = 0
    span_len = 1
    for previous, current in zip(ordered, ordered[1:]):
        try:
            contiguous = (date.fromisoformat(current) - date.fromisoformat(previous)).days == 1
        except ValueError:
            contiguous = True
        if contiguous:
            span_len += 1
        else:
            batches += (span_len + cap - 1) // cap
            span_len = 1
    batches += (span_len + cap - 1) // cap
    return batches


def _wind_batch_breakdown(plan: BondGapPlan, batch_rows: int) -> tuple[int, int]:
    """Actual Wind batches per source kind, split by contiguous date spans."""
    return (
        _span_batches(plan.wind_ib_missing_dates, batch_rows),
        _span_batches(plan.wind_out_missing_dates, batch_rows),
    )


def _wind_batches_for(plan: BondGapPlan, batch_rows: int) -> int:
    """Actual Wind batches: contiguous-span batches per source kind within the 20-row cap."""
    ib_batches, out_batches = _wind_batch_breakdown(plan, batch_rows)
    return ib_batches + out_batches


def _measured_density(connection: sqlite3.Connection, bonds: list[dict]) -> tuple[float | None, str]:
    """Average trades per valued bond-day from local history for these markets.

    Uses real stored rows when the library has enough history (>=20 valued bond-days);
    otherwise callers fall back to the documented default density.
    """
    markets = sorted({str(b.get("market") or "") for b in bonds if isinstance(b, dict) and b.get("market")})
    if not markets:
        return None, "default"
    try:
        codes = [str(b.get("bond_code")) for b in bonds if isinstance(b, dict) and b.get("bond_code")]
        if not codes:
            return None, "default"
        placeholders = ",".join("?" for _ in codes[:500])
        sample = codes[:500]
        valued = connection.execute(
            f"SELECT count(*) FROM dm_valuations WHERE bond_code IN ({placeholders})", sample
        ).fetchone()[0]
        if valued < 20:
            return None, "default"
        trades = connection.execute(
            f"SELECT count(*) FROM dm_trades WHERE bond_code IN ({placeholders})", sample
        ).fetchone()[0]
        if trades <= 0:
            return None, "default"
        density = min(50.0, max(0.05, trades / valued))
        return round(density, 4), "local_history"
    except sqlite3.DatabaseError:
        return None, "default"


def _estimate_for_plan(connection: sqlite3.Connection, plan: BondGapPlan, bond: dict, channel_mode: str,
                       params: dict) -> dict:
    """Per-bond rows/bytes/windows/batches (cost shares are allocated in estimate_plan)."""
    pending = plan.action_type != "SKIP"
    dm_days = len(set(plan.dm_missing_dates) | set(plan.dm_review_dates))
    wind_ib = len(plan.wind_ib_missing_dates)
    wind_out = len(plan.wind_out_missing_dates)
    bond_exists = bool(connection.execute("SELECT 1 FROM bonds WHERE bond_code=?", (plan.bond_code,)).fetchone())
    new_master = 1 if (not bond_exists and plan.action_type == "FULL") else 0
    trades_est = int(round(dm_days * float(params.get("dm_trade_density", 0.5)))) if dm_days else 0
    exchange_days = dm_days if (bond.get("market") in ("SH", "SZ", "BJ") and dm_days) else 0
    rows = new_master + dm_days + trades_est + exchange_days + wind_ib + wind_out
    byte_est = rows * int(params.get("row_bytes", 256))
    dm_windows = _dm_windows_for(plan, int(params.get("dm_window_days", 20))) if pending else 0
    wind_ib_batches, wind_out_batches = _wind_batch_breakdown(plan, int(params.get("wind_batch_rows", 20))) if pending else (0, 0)
    wind_batches = wind_ib_batches + wind_out_batches
    return {
        "rows": rows, "bytes": byte_est, "pending": pending,
        "dm_days": dm_days, "wind_rows": wind_ib + wind_out,
        "dm_windows": dm_windows, "wind_batches": wind_batches,
        "wind_ib_batches": wind_ib_batches, "wind_out_batches": wind_out_batches,
    }


def estimate_plan(connection: sqlite3.Connection, bonds: list[dict], date_start: str, date_end: str,
                  channel_mode: ChannelMode, backfill_wind_gaps: bool,
                  params: dict | None = None) -> dict:
    """Aggregate per-bond plans into the preflight estimate shown before execution.

    Pure read: it creates no plan row and performs no external request.  Costs follow the
    real collection shape: DM billed per contiguous gap-window (capped at dm_window_days),
    Wind per 20-row batch, plus measurable run-level startup / positive-control overhead.
    An explicit ``*_seconds_override`` pins a whole-source total which is allocated across
    bonds by their actual window/batch share (never added per bond).  Thresholds:
    >500 bonds or >1800s HIGH; otherwise >=250 bonds or >=900s WARN.
    """
    options = {**ESTIMATE_DEFAULTS, **(params or {})}
    if not params or "dm_trade_density" not in params:
        measured, density_source = _measured_density(connection, bonds)
        if measured is not None:
            options["dm_trade_density"] = measured
        else:
            density_source = "default"
    else:
        density_source = "explicit"
    plans = [compute_bond_gap(connection, bond, date_start, date_end, channel_mode, backfill_wind_gaps) for bond in bonds]
    from backend.app.providers.wind_batches import DEFAULT_MAX_FORMULAS, plan_wind_batches
    wind_schedule = plan_wind_batches(
        plans,
        max_formulas=int(options.get("wind_max_formulas", DEFAULT_MAX_FORMULAS)),
    )
    counts = {"FULL": 0, "INCREMENTAL": 0, "WIND_GAP_ONLY": 0, "SKIP": 0}
    dm_days = wind_ib_days = wind_out_days = 0
    estimated_rows = estimated_bytes = 0
    details = []
    pending_bonds = 0
    dm_windows_total = 0
    wind_batches_total = wind_schedule.total_batches
    wind_ib_batches_total = wind_out_batches_total = 0
    dm_eligible_bonds = wind_eligible_bonds = 0
    for plan, bond in zip(plans, bonds, strict=True):
        counts[plan.action_type] += 1
        dm_days += len(plan.dm_missing_dates)
        wind_ib_days += len(plan.wind_ib_missing_dates)
        wind_out_days += len(plan.wind_out_missing_dates)
        item = _estimate_for_plan(connection, plan, bond, channel_mode, options)
        bond_formulas = wind_schedule.per_bond_formulas.get(plan.bond_code, 0)
        item["wind_formulas"] = bond_formulas
        item["wind_ib_applicable"] = plan.market == "IB"
        if item["pending"]:
            pending_bonds += 1
        estimated_rows += item["rows"]
        estimated_bytes += item["bytes"]
        dm_windows_total += item["dm_windows"]
        wind_ib_batches_total += item["wind_ib_batches"]
        wind_out_batches_total += item["wind_out_batches"]
        if item["dm_windows"]:
            dm_eligible_bonds += 1
        if bond_formulas:
            wind_eligible_bonds += 1
        details.append({
            **plan.model_dump(), **item,
            "short_name": bond.get("short_name") if isinstance(bond, dict) else None,
            "channel_mode": channel_mode,
            "dm_seconds": 0.0, "wind_seconds": 0.0, "estimated_seconds": 0.0,
        })

    # Source totals: per actual batches plus run-level overhead when work exists.
    has_dm_work = dm_windows_total > 0
    has_wind_work = wind_batches_total > 0
    if options.get("dm_seconds_override") is not None:
        dm_total = float(options["dm_seconds_override"]) if has_dm_work else 0.0
        dm_cost_source = "explicit_total"
    else:
        dm_total = (dm_windows_total * float(options["dm_window_seconds"])
                    + (float(options.get("dm_startup_seconds", 0.0)) if has_dm_work else 0.0)) if has_dm_work else 0.0
        dm_cost_source = "window_batches"
    if options.get("wind_seconds_override") is not None:
        wind_total = float(options["wind_seconds_override"]) if has_wind_work else 0.0
        wind_cost_source = "explicit_total"
    else:
        wind_total = (
            wind_batches_total * float(options["wind_batch_seconds"])
            + (float(options.get("wind_startup_seconds", 0.0)) + float(options.get("wind_control_seconds", 0.0))
               if has_wind_work else 0.0)
        ) if has_wind_work else 0.0
        wind_cost_source = "batch_rows" if (params and "wind_batch_seconds" in params) else "unified_wind_batches"
    # Allocate the source totals across bonds by actual source formula/window share.
    for detail in details:
        share_dm = (detail["dm_windows"] / dm_windows_total) if dm_windows_total else 0.0
        share_wind = (detail["wind_formulas"] / wind_schedule.total_formulas) if wind_schedule.total_formulas else 0.0
        detail["dm_seconds"] = round(dm_total * share_dm, 6)
        detail["wind_seconds"] = round(wind_total * share_wind, 6)
        detail["estimated_seconds"] = round(dm_total * share_dm + wind_total * share_wind, 6)
    total_seconds = round(dm_total + wind_total, 3)
    total_bonds = len(bonds)
    if total_bonds > 500 or total_seconds > 1800:
        risk = "HIGH"
    elif total_bonds >= 250 or total_seconds >= 900:
        risk = "WARN"
    else:
        risk = "LOW"
    return {
        "counts": counts,
        "attempted_bonds": pending_bonds,
        "total_bonds": total_bonds,
        "dm_missing_days": dm_days,
        "wind_ib_missing_days": wind_ib_days,
        "wind_out_missing_days": wind_out_days,
        "dm_windows_total": dm_windows_total,
        "wind_batches_total": wind_batches_total,
        "wind_ib_batches_total": wind_ib_batches_total,
        "wind_out_batches_total": wind_out_batches_total,
        "wind_formulas_total": wind_schedule.total_formulas,
        "wind_workbooks": wind_schedule.workbook_count,
        "wind_control_batches": wind_schedule.control_batches,
        "wind_metric_fetches": wind_schedule.total_batches + wind_schedule.control_batches,
        "estimated_rows": estimated_rows,
        "estimated_bytes": estimated_bytes,
        "dm_seconds": round(dm_total, 3),
        "wind_seconds": round(wind_total, 3),
        "estimated_seconds": total_seconds,
        "risk_level": risk,
        "plans": details,
        "estimate_basis": {
            "row_bytes": options["row_bytes"],
            "row_bytes_source": "default",
            "dm_window_days": options["dm_window_days"],
            "dm_window_seconds": options["dm_window_seconds"],
            "dm_startup_seconds": options.get("dm_startup_seconds", 0.0),
            "dm_trade_density": options["dm_trade_density"],
            "density_source": density_source,
            "dm_cost_source": dm_cost_source,
            "wind_batch_rows": options["wind_batch_rows"],
            "wind_batch_seconds": options["wind_batch_seconds"],
            "wind_startup_seconds": options.get("wind_startup_seconds", 0.0),
            "wind_control_seconds": options.get("wind_control_seconds", 0.0),
            "wind_cost_source": wind_cost_source,
            "explicit_seconds_override": options["dm_seconds_override"] is not None or options["wind_seconds_override"] is not None,
            "basis_note": ("使用本机历史成交密度（成交笔数/估值日）；行宽与耗时为默认参数"
                           if density_source == "local_history" else
                           "无足够本机历史样本：使用默认密度、行宽与耗时参数"),
            "estimate_range": {"low_ratio": 0.7, "high_ratio": 1.5},
            "risk_thresholds": {"high_bonds": 500, "high_seconds": 1800, "warn_bonds": 250, "warn_seconds": 900},
        },
    }
