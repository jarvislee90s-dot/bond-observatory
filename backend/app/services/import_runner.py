"""Background plan executor: the single owner of a running import.

Why a thread-per-app and not a thread-per-request: the wizard must return as soon as the user
confirms, the progress panel polls a snapshot while the user browses other pages, and a
second ``execute`` call must never start a competing loop. This module is the only place that
drives providers for a plan.

Execution contract (plan §0.4):
  * before each bond the plan and item are re-read under the database; a pause/abandon that
    landed in the meantime stops the loop at that bond boundary;
  * the *actual* gap is recomputed from the live tables, so a resumed or restarted run never
    re-requests dates that are already complete, and an item whose gap closed becomes SKIP;
  * per-source slices: DM only for ``dm_missing_dates`` (+review dates), Wind only for
    ``wind_ib_missing_dates`` / ``wind_out_missing_dates``;
  * DM_ONLY never constructs a Wind provider; a missing Wind driver degrades explicitly and
    is recorded in the checkpoint instead of silently writing partial data;
  * the business write and the item's DONE state share one transaction (import_engine).
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
import traceback
from datetime import date
from pathlib import Path
from typing import Callable

from backend.app.db.connection import open_connection
from backend.app.providers.base import NormalizedBatch
from backend.app.providers.dm_cdp import DMAuthRequiredError
from backend.app.providers.gap_planner import compute_bond_gap
from backend.app.providers.wind_provider import WindUnavailableError
from backend.app.services import import_engine
from backend.app.services.error_text import safe_error
from workflow.vendor.dm_history_mcp.errors import DmError


def contiguous_ranges(days: list[str]) -> list[tuple[str, str]]:
    """Sorted ISO dates -> inclusive contiguous spans.

    A gap of 3 scattered days becomes three one-day windows instead of one 60-day window,
    which is what keeps "no requests for already complete dates" true for Wind and DM alike.
    """
    if not days:
        return []
    ordered = sorted(set(days))
    spans: list[tuple[str, str]] = []
    start = previous = date.fromisoformat(ordered[0])
    for value in ordered[1:]:
        day = date.fromisoformat(value)
        if (day - previous).days == 1:
            previous = day
            continue
        spans.append((start.isoformat(), previous.isoformat()))
        start = previous = day
    spans.append((start.isoformat(), previous.isoformat()))
    return spans


def contiguous_trading_ranges(days: list[str], open_days: list[str] | None) -> list[tuple[str, str]]:
    """Collapse missing dates across weekends/holidays while splitting on covered trading days."""
    if not days:
        return []
    if not open_days:
        return contiguous_ranges(days)
    ordered_open = sorted(set(open_days))
    pos = {day: idx for idx, day in enumerate(ordered_open)}
    ordered = sorted(set(days))
    spans: list[tuple[str, str]] = []
    span_start = span_end = ordered[0]
    for day in ordered[1:]:
        prev_idx = pos.get(span_end)
        curr_idx = pos.get(day)
        if prev_idx is not None and curr_idx is not None and curr_idx == prev_idx + 1:
            span_end = day
            continue
        if (date.fromisoformat(day) - date.fromisoformat(span_end)).days == 1:
            span_end = day
            continue
        spans.append((span_start, span_end))
        span_start = span_end = day
    spans.append((span_start, span_end))
    return spans


def _load_open_days(db, market: str, start: str, end: str) -> list[str]:
    rows = db.execute(
        "SELECT trade_date FROM market_calendar WHERE market=? AND is_open=1 AND trade_date BETWEEN ? AND ? ORDER BY trade_date",
        (market, start, end),
    ).fetchall()
    return [row[0] for row in rows]


class PlanPermissionDenied(RuntimeError):
    """The DM account lacks permission for a requested business endpoint."""


class _PausedMidBond(Exception):
    """Internal control-flow signal: pause requested before starting the next batch."""


def _check_confirmed_scope(checkpoint, gap):
    # A newer local record may shrink the work, but never widen a confirmed plan.
    original = checkpoint.get("plan") or {}
    for group in (("dm_missing_dates", "dm_review_dates"), ("wind_ib_missing_dates",), ("wind_out_missing_dates",)):
        approved = {d for key in group for d in original.get(key, [])}
        if original and any(set(getattr(gap, key)) - approved for key in group):
            raise RuntimeError("ESTIMATE_STALE")


def _row_digest(row):
    return hashlib.sha256(json.dumps(row, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _verified_wind_keys(ctx):
    from backend.app.providers.wind_batches import IB_METRICS
    code = ctx["code"]
    stage = ctx["staging"]["wind_rows"]
    marked = {tuple(k) for k in stage.get("completed_keys", [])
              if isinstance(k, list) and len(k) == 3 and all(isinstance(v, str) for v in k)}
    valid = set()
    for kind, days, metrics in (("ib", ctx["ib_days"], IB_METRICS), ("balance", ctx["out_days"], ("balance",))):
        for day in days:
            row = stage[kind].get(day)
            keys = {(code, day, metric) for metric in metrics}
            if (keys <= marked and isinstance(row, dict) and row.get("bond_code") == code
                    and stage.get("digests", {}).get(f"{kind}:{day}") == _row_digest(row)
                    and row.get("trade_date") == day and (kind != "balance" or row.get("is_approx") == 0)):
                valid.update(keys)
            else:
                stage[kind].pop(day, None)
    stage["completed_keys"] = [list(key) for key in sorted(valid)]
    return valid


class ImportRunner:
    """Owns the one background thread for a plan and the stop signals it observes."""

    def __init__(self, db_path: Path, *, provider_factory: Callable[[dict, bool], object] | None = None,
                 wind_factory: Callable[[], object] | None = None, enabled: bool = True,
                 on_write: Callable[[str, list[str], dict], None] | None = None) -> None:
        self.db_path = Path(db_path)
        self.enabled = bool(enabled)
        self._on_write = on_write
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._plan_id: str | None = None
        # Set while the current thread is winding down (stop requested or exit in
        # progress).  A dispatch arriving during that window must not be told "already
        # running": the exiting worker will not execute new work, so accepting it would
        # leave a RUNNING plan with no executor.
        self._stopping = False
        self._closed = False
        self._progress: dict[str, dict] = {}
        self._provider_factory = provider_factory or _default_provider
        self._wind_factory = wind_factory or _default_wind
        self.last_error: str | None = None

    def progress_snapshot(self, plan_id: str) -> dict | None:
        with self._lock:
            snap = self._progress.get(plan_id)
            if snap is None:
                return None
            out = dict(snap)
            if out.get("started_at_ts"):
                out["elapsed_seconds"] = round(max(0.0, time.monotonic() - out["started_at_ts"]), 1)
            if out.get("activity_ts"):
                out["waiting_seconds"] = round(max(0.0, time.monotonic() - out["activity_ts"]), 1)
            return out

    def _set_progress(self, plan_id: str, **fields) -> None:
        with self._lock:
            cur = self._progress.setdefault(plan_id, {
                "current_bond": None,
                "source": None,
                "stage": "IDLE",
                "date_start": None,
                "date_end": None,
                "current_batch": 0,
                "total_batches": 0,
                "completed_units": 0,
                "total_units": 0,
                "started_at": _iso_now(),
                "started_at_ts": time.monotonic(),
                "last_activity_at": _iso_now(),
                "activity_ts": time.monotonic(),
                "last_error": None,
                "retry_hint": None,
            })
            cur.update(fields)
            cur["last_activity_at"] = _iso_now()
            cur["activity_ts"] = time.monotonic()

    def _should_pause(self, plan_id: str) -> bool:
        if self._stopping:
            return True
        try:
            with open_connection(self.db_path, verify=False) as db:
                row = db.execute("SELECT status FROM import_plans WHERE plan_id=?", (plan_id,)).fetchone()
                return row is None or row[0] != "RUNNING"
        except Exception:
            return True

    # ----------------------------------------------------------------- control
    @property
    def running_plan_id(self) -> str | None:
        thread = self._thread
        if thread is not None and thread.is_alive() and not self._stopping:
            return self._plan_id
        return None

    @property
    def exiting(self) -> bool:
        thread = self._thread
        return bool(thread is not None and thread.is_alive() and self._stopping)

    def dispatch(self, plan_id: str) -> dict:
        """Start the executor once. A second dispatch for the same plan is refused.

        ``/start`` and the compatibility ``/execute`` both land here: exactly one loop per
        plan, owned by this object, so a double click cannot race two collections.
        A worker that is still winding down is never treated as an active executor: the
        caller gets ``EXITING`` so it can compensate the plan back to PAUSED_USER.
        """
        with self._lock:
            if not self.enabled or self._closed:
                return {"accepted": False, "reason": "EXITING" if self._closed else "ANOTHER_PLAN_RUNNING",
                        "plan_id": plan_id, "running_plan_id": None,
                        "detail": "EXITING" if self._closed else "ANOTHER_INSTANCE_ACTIVE"}
            if self._thread is not None and self._thread.is_alive():
                if self._stopping:
                    return {"accepted": False, "reason": "EXITING", "plan_id": plan_id,
                            "running_plan_id": None}
                if self._plan_id == plan_id:
                    return {"accepted": False, "reason": "ALREADY_RUNNING", "plan_id": plan_id}
                return {"accepted": False, "reason": "ANOTHER_PLAN_RUNNING", "plan_id": self._plan_id, "running_plan_id": self._plan_id}
            # A previous thread may have exited without clearing _plan_id (e.g. a failure
            # before its finally ran or a kill); the same plan may start again, a different
            # one is allowed only when the old thread is no longer alive.
            thread = threading.Thread(target=self._run, args=(plan_id,), name=f"import-{plan_id}", daemon=True)
            self._thread, self._plan_id = thread, plan_id
            self._stopping = False
            self.last_error = None
            self._progress.pop(plan_id, None)
            try:
                thread.start()
            except Exception as exc:
                self._thread, self._plan_id = None, None
                self.last_error = f"{type(exc).__name__}: {exc}"
                return {"accepted": False, "reason": "DISPATCH_FAILED", "plan_id": plan_id}
            return {"accepted": True, "plan_id": plan_id}

    def wait(self, timeout: float | None = None) -> None:
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def begin_exit(self) -> None:
        """Mark the current worker as exiting (e.g. a pause was requested)."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                self._stopping = True

    def worker_alive(self, plan_id: str | None = None) -> bool:
        with self._lock:
            thread = self._thread
            if thread is None or not thread.is_alive():
                return False
            return plan_id is None or self._plan_id is None or self._plan_id == plan_id

    def wait_for_exit(self, timeout: float = 2.0) -> bool:
        """Wait for an exiting worker to finish; True when no worker remains alive."""
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        return not (thread is not None and thread.is_alive())

    def stop(self) -> None:
        """Signal the loop to stop at the next bond boundary (used on app shutdown).

        Marks the worker as exiting first, so a concurrent dispatch/resume observes a
        handoff instead of a live executor.  An owned RUNNING plan is parked to
        PAUSED_USER after the worker exits, guaranteeing no unowned RUNNING state remains.
        """
        with self._lock:
            self._closed = True
            if self._thread is not None and self._thread.is_alive():
                self._stopping = True
            plan_id = self._plan_id
        if plan_id:
            try:
                with open_connection(self.db_path, verify=False) as db:
                    plan = import_engine.get_plan(db, plan_id)
                    if plan["status"] == "RUNNING":
                        import_engine.pause_plan(db, plan_id, "PAUSED_USER")
            except Exception:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=15.0)

    # -------------------------------------------------------------------- loop
    def _run(self, plan_id: str) -> None:
        provider = None
        wind = None
        try:
            with open_connection(self.db_path, verify=False) as db:
                plan = import_engine.get_plan(db, plan_id)
            offline = _offline_enabled()
            provider = self._provider_factory(plan, offline)
            if plan["channel_mode"] == "DM_WIND":
                wind = self._wind_factory()
            if (
                plan["channel_mode"] == "DM_WIND"
                and wind is not None
                and getattr(wind, "supports_batch_session", lambda: False)()
            ):
                self._run_wind_batch_pipeline(plan_id, provider, wind)
                return
            while True:
                if self._stopping:
                    return
                with open_connection(self.db_path, verify=False) as db:
                    plan = import_engine.get_plan(db, plan_id)
                    if plan["status"] != "RUNNING":
                        with self._lock:
                            self._stopping = True
                        return
                    pending = [item for item in plan["items"] if item["status"] == "PENDING"]
                    if not pending:
                        import_engine.finish_plan(db, plan_id)
                        return
                    item = pending[0]
                    # Claim under the write lock: a pause/abandon that landed after the
                    # snapshot must prevent this bond from starting.  The claim also
                    # makes a restarted runner unable to run the same bond twice.
                    if not import_engine.claim_bond(db, plan_id, item["bond_code"]):
                        continue
                self._execute_bond(plan, item, provider, wind)
        except _PausedMidBond:
            # Requeue every claimed item atomically, retaining its last durable staging.
            self._pause(plan_id, "PAUSED_USER", "PAUSED_USER")
        except DMAuthRequiredError as exc:
            self._pause(plan_id, "PAUSED_CAPTCHA", exc.reason)
        except PlanPermissionDenied:
            self.last_error = "DM_PERMISSION_DENIED"
            try:
                with open_connection(self.db_path, verify=False) as db:
                    running = db.execute(
                        "SELECT bond_code FROM import_plan_items WHERE plan_id=? AND status='RUNNING'",
                        (plan_id,),
                    ).fetchall()
                    for (bond_code,) in running:
                        import_engine.mark_bond_failed(db, plan_id, bond_code, "DM_PERMISSION_DENIED")
            except Exception:
                pass
            self._pause(plan_id, "PAUSED_USER", "DM_PERMISSION_DENIED")
        except (ConnectionError, TimeoutError, OSError) as exc:
            # Continuous network loss / sleep is a global interruption: pause and return
            # the in-flight bond to PENDING so the next resume asks only for it.
            self.last_error = safe_error(exc)
            self._pause(plan_id, "PAUSED_USER", "NETWORK_INTERRUPTED")
        except Exception as exc:  # a loop-level failure must leave the plan resumable
            # Never persist/print raw exception text: third-party errors can carry request
            # URLs, signed parameters or local paths.  Keep only a whitelisted code.
            self.last_error = safe_error(exc)
            self._pause(plan_id, "PAUSED_USER", self.last_error)
        finally:
            for resource in (provider, wind):
                try:
                    if resource is not None and hasattr(resource, "close"):
                        resource.close()
                except Exception:
                    pass
            with self._lock:
                self._thread = None
                self._plan_id = None
                self._stopping = False

    def _pause(self, plan_id: str, status: str, reason: str) -> None:
        """Pause the plan and always requeue a still-RUNNING item.

        A manual pause followed by an auth exception must not leave the in-flight item
        RUNNING forever: even when the plan is already PAUSED_*, the orphaned item is
        returned to PENDING in the same transaction.  Completed items stay DONE.
        """
        self._set_progress(plan_id, stage="PAUSED", last_error=reason,
                           retry_hint="确认范围已变化，请放弃旧方案并重新预估" if reason == "ESTIMATE_STALE" else "已保留断点")
        try:
            with open_connection(self.db_path, verify=False) as db:
                now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                db.execute("BEGIN IMMEDIATE")
                try:
                    row = db.execute("SELECT status FROM import_plans WHERE plan_id=?", (plan_id,)).fetchone()
                    if row is None or row[0] in import_engine.TERMINAL_STATUSES:
                        db.rollback()
                        return
                    # Only the owning executor may rewrite a RUNNING plan.  A plan already
                    # paused by the user is upgraded only for a human verification stop;
                    # any other late error must not overwrite PAUSED_USER or leave an
                    # orphan RUNNING item behind.
                    if row[0] == "RUNNING" or (row[0] == "PAUSED_USER" and status == "PAUSED_CAPTCHA"):
                        db.execute(
                            "UPDATE import_plans SET status=?, updated_at=? WHERE plan_id=? AND status = ?",
                            (status, now, plan_id, row[0]),
                        )
                    db.execute(
                        "UPDATE import_plan_items SET status='PENDING', updated_at=? "
                        "WHERE plan_id=? AND status='RUNNING'",
                        (now, plan_id),
                    )
                    db.commit()
                except Exception:
                    db.rollback()
                    raise
        except Exception:
            pass

    def _trusted_issue_size(self, row, identity) -> float | None:
        """Trusted local issuance size for approximate balance fallback, or None."""
        for source in (row, identity):
            if isinstance(source, dict) and source.get("issue_size_wan"):
                try:
                    value = float(source["issue_size_wan"])
                except (TypeError, ValueError):
                    continue
                if value > 0:
                    return value
        return None

    @staticmethod
    def _approximate_balances(code: str, dates: list[str], size: float, imported_at: str) -> list[dict]:
        return [{
            "bond_code": code,
            "trade_date": day,
            "outstanding_wan": float(size),
            "is_approx": 1,
            "source_label": "DM发行规模近似",
            "imported_at": imported_at,
        } for day in sorted(set(dates))]

    def _run_wind_batch_pipeline(self, plan_id: str, provider, wind) -> None:
        """Unified DM + single-workbook multi-metric Wind pipeline (R01-R04).

        1. Plans each PENDING bond, runs its DM windows (with staging & pause checks).
        2. Packs all remaining Wind gaps across all bonds into one ``plan_wind_batches``
           schedule (subtracting already-staged Wind keys on resume/restart).
        3. Opens ONE ``WindBatchSession``, runs positive control once, executes batches,
           persists per-bond Wind staging after every batch, and commits each bond
           atomically as soon as all its Wind batches finish.
        """
        import uuid
        from backend.app.providers.wind_batches import plan_wind_batches

        with open_connection(self.db_path, verify=False) as db:
            plan = import_engine.get_plan(db, plan_id)
        if plan["status"] != "RUNNING":
            return
        pending_items = [item for item in plan["items"] if item["status"] == "PENDING"]
        if not pending_items:
            with open_connection(self.db_path, verify=False) as db:
                import_engine.finish_plan(db, plan_id)
            return

        wind_contexts: list[dict] = []
        for item in pending_items:
            if self._should_pause(plan_id):
                raise _PausedMidBond()
            code = item["bond_code"]
            with open_connection(self.db_path, verify=False) as db:
                if not import_engine.claim_bond(db, plan_id, code):
                    continue
                checkpoint = json.loads(item["checkpoint_json"] or "{}") if item.get("checkpoint_json") else {}
                identity = import_engine.pending_identity(item)
                row = db.execute("SELECT * FROM bonds WHERE bond_code=?", (code,)).fetchone()
                bond_meta = dict(row) if row is not None else (identity or {"bond_code": code, "market": code.rsplit(".", 1)[-1]})
                if row is not None and isinstance(checkpoint.get("bond_meta"), dict):
                    for k, v in checkpoint["bond_meta"].items():
                        if not bond_meta.get(k) and v is not None:
                            bond_meta[k] = v
                gap = compute_bond_gap(
                    db, bond_meta, plan["date_start"], plan["date_end"],
                    plan["channel_mode"], bool(plan["backfill_wind_gaps"]),
                )
                _check_confirmed_scope(checkpoint, gap)
                if not gap.needs_work():
                    import_engine.skip_bond(
                        db, plan_id, code,
                        {**checkpoint, "gap": gap.model_dump(),
                         "sources": {"dm": {"days": 0}, "wind": {"days": 0}}},
                    )
                    continue
                dm_missing_for_open = sorted(set(gap.dm_missing_dates) | set(gap.dm_review_dates))
                open_days = (
                    _load_open_days(db, gap.market, dm_missing_for_open[0], dm_missing_for_open[-1])
                    if dm_missing_for_open else []
                )

            raw_staging = checkpoint.get("staging")
            staging = (
                raw_staging
                if isinstance(raw_staging, dict)
                and raw_staging.get("plan_id") == plan_id
                and raw_staging.get("bond_code") == code
                and raw_staging.get("version") == 1
                else None
            )
            if staging is None:
                staging = {
                    "version": 1, "plan_id": plan_id, "bond_code": code,
                    "dm_windows": {}, "wind_rows": {"ib": {}, "balance": {}, "completed_keys": []},
                }
            wind_rows_stage = staging.setdefault("wind_rows", {"ib": {}, "balance": {}, "completed_keys": []})
            wind_rows_stage.setdefault("ib", {})
            wind_rows_stage.setdefault("balance", {})
            wind_rows_stage.setdefault("completed_keys", [])

            batch = NormalizedBatch()
            sources: dict = {}
            dm_missing = set(gap.dm_missing_dates)
            dm_review = set(gap.dm_review_dates)
            dm_days = sorted(dm_missing | dm_review)
            confirmed_empty: dict[str, str] = {}
            extraction_failed: dict[str, str] = {}
            dm_complete_through: str | None = None
            dm_windows_ranges = contiguous_trading_ranges(dm_days, open_days) if dm_days else []

            try:
                if dm_days:
                    part_all = NormalizedBatch()
                    total_dm_windows = len(dm_windows_ranges)
                    for win_idx, (start, end) in enumerate(dm_windows_ranges, 1):
                        win_key = f"{start}..{end}"
                        staged_win = (staging.get("dm_windows") or {}).get(win_key)
                        if isinstance(staged_win, dict) and isinstance(staged_win.get("batch"), dict):
                            s_batch = staged_win["batch"]
                            for slot in ("bonds", "dm_valuations", "dm_trades", "dm_exchange_daily", "historical_outstanding"):
                                getattr(part_all, slot).extend(s_batch.get(slot) or [])
                            confirmed_empty.update(staged_win.get("confirmed_empty") or {})
                            if staged_win.get("complete"):
                                dm_complete_through = end if dm_complete_through is None else max(dm_complete_through, end)
                            continue
                        if self._should_pause(plan_id):
                            with open_connection(self.db_path, verify=False) as sdb:
                                import_engine.save_bond_staging(sdb, plan_id, code, staging)
                            raise _PausedMidBond()
                        self._set_progress(
                            plan_id, current_bond=code, source="DM", stage="DM_WINDOW",
                            date_start=start, date_end=end,
                            current_batch=win_idx, total_batches=total_dm_windows,
                            completed_units=win_idx - 1, total_units=total_dm_windows,
                        )
                        expected: dict = {}
                        expected_identity = checkpoint.get("expected_identity") or {}
                        for src in (expected_identity, identity, bond_meta):
                            if isinstance(src, dict):
                                for key, target_key in (
                                    ("expected_com_uni_code", "expected_com_uni_code"),
                                    ("com_uni_code", "expected_com_uni_code"),
                                    ("expected_bond_uni_code", "expected_bond_uni_code"),
                                    ("bond_uni_code", "expected_bond_uni_code"),
                                ):
                                    if src.get(key) is not None and target_key not in expected:
                                        expected[target_key] = src[key]
                        issue_size = float(bond_meta["issue_size_wan"]) if bond_meta.get("issue_size_wan") else None
                        expected_window_dates = [d for d in dm_days if start <= d <= end]
                        part = provider.fetch({"bondCode": code, "start": start, "end": end,
                                               "expected_dates": expected_window_dates,
                                               "issue_size_wan": issue_size, **expected})
                        _merge(part_all, part, ("bonds", "dm_valuations", "dm_trades", "dm_exchange_daily", "historical_outstanding"))
                        evidence = getattr(part, "valuation_evidence", None) or {}
                        part_failed = {
                            str(k): str(v) for k, v in (evidence.get("failed_reasons") or {}).items()
                            if start <= str(k) <= end
                        }
                        if part_failed:
                            extraction_failed.update(part_failed)
                            raise RuntimeError("INCOMPLETE_DM_VALUATIONS_FOR_GAP")
                        part_empty = {str(k): str(v) for k, v in (evidence.get("confirmed_empty_dates") or {}).items()
                                      if start <= str(k) <= end}
                        confirmed_empty.update(part_empty)
                        in_window = [r for r in part.dm_valuations if start <= r.get("trade_date", "") <= end]
                        trade_window = [r for r in part.dm_trades if start <= r.get("trade_date", "") <= end]
                        needed = sorted(d for d in dm_days if start <= d <= end)
                        if needed and not in_window and not trade_window and not any(day in confirmed_empty for day in needed):
                            raise RuntimeError("EMPTY_BATCH_FOR_GAP")
                        for day in needed:
                            has_val = any(r["trade_date"] == day for r in in_window)
                            if day in dm_missing and not (has_val or day in confirmed_empty):
                                raise RuntimeError("INCOMPLETE_DM_VALUATIONS_FOR_GAP")
                            if day in dm_review and evidence.get("trades_complete") is not True:
                                raise RuntimeError("INCOMPLETE_DM_TRADES_FOR_REVIEW")
                        if any(w.get("complete") for w in (evidence.get("windows") or [])):
                            dm_complete_through = end if dm_complete_through is None else max(dm_complete_through, end)
                        staging.setdefault("dm_windows", {})[win_key] = {
                            "batch": {slot: list(getattr(part, slot))
                                      for slot in ("bonds", "dm_valuations", "dm_trades", "dm_exchange_daily", "historical_outstanding")},
                            "confirmed_empty": dict(part_empty),
                            "complete": any(w.get("complete") for w in (evidence.get("windows") or [])),
                        }
                        with open_connection(self.db_path, verify=False) as sdb:
                            if not import_engine.save_bond_staging(sdb, plan_id, code, staging, keep_running=True):
                                raise _PausedMidBond()
                    _merge(batch, part_all, ("bonds", "dm_valuations", "dm_trades", "dm_exchange_daily", "historical_outstanding"))
                    sources["dm"] = {"days": len(dm_days), "windows": len(dm_windows_ranges),
                                     "confirmed_empty_dates": sorted(confirmed_empty),
                                     "completed_through": dm_complete_through}
                else:
                    sources["dm"] = {"days": 0, "skipped": "no_gap"}
            except _PausedMidBond:
                raise
            except (DMAuthRequiredError, ConnectionError, TimeoutError, PlanPermissionDenied):
                raise
            except Exception as exc:
                if isinstance(exc, DmError) and exc.code == "API_UNAVAILABLE":
                    raise ConnectionError("API_UNAVAILABLE") from exc
                denied = isinstance(exc, DmError) and exc.code == "PERMISSION_DENIED"
                failure = {**checkpoint, "staging": staging}
                if isinstance(exc, DmError) and exc.code == "PAGINATION_INCOMPLETE":
                    failure["review_dates"] = [d for d in dm_days if start <= d <= end]
                    failure["pagination_interrupted_dates"] = failure["review_dates"]
                if extraction_failed:
                    failure["extraction_failed_dates"] = sorted(extraction_failed)
                with open_connection(self.db_path, verify=False) as db:
                    import_engine.mark_bond_failed(db, plan_id, code,
                                                   "DM_PERMISSION_DENIED" if denied else safe_error(exc), failure)
                if denied:
                    self.last_error = "DM_PERMISSION_DENIED"
                    self._pause(plan_id, "PAUSED_USER", self.last_error)
                    return
                continue

            ib_days = sorted(set(gap.wind_ib_missing_dates))
            out_days = sorted(set(gap.wind_out_missing_dates))
            valuation_checkpoint = {}
            if dm_days:
                valuation_checkpoint = {
                    "confirmed_empty_dates": sorted(confirmed_empty),
                    "empty_reason": next(iter(confirmed_empty.values()), None) if confirmed_empty else None,
                    "extraction_failed_dates": sorted(extraction_failed),
                    "failed_reason": next(iter(extraction_failed.values()), None) if extraction_failed else None,
                    "dm_complete_through": dm_complete_through,
                    "partial_valuation_dates": sorted(confirmed_empty),
                }
            base_checkpoint = {
                k: v for k, v in checkpoint.items()
                if k not in ("review_dates", "pagination_interrupted_dates", "partial_import_dates",
                             "partial_dates", "partial_import", "staging")
            }
            if dm_review:
                base_checkpoint["review_cleared_dates"] = sorted(dm_review)

            ctx = {
                "code": code, "gap": gap, "batch": batch, "staging": staging,
                "sources": sources, "valuation_checkpoint": valuation_checkpoint,
                "base_checkpoint": base_checkpoint, "identity": identity, "row": row,
                "ib_days": ib_days, "out_days": out_days,
            }
            if not ib_days and not out_days:
                sources["wind"] = {"days": 0, "skipped": "no_gap"}
                self._commit_wind_context(plan_id, ctx)
            else:
                with open_connection(self.db_path, verify=False) as sdb:
                    import_engine.save_bond_staging(sdb, plan_id, code, staging, keep_running=True)
                wind_contexts.append(ctx)

        if not wind_contexts:
            with open_connection(self.db_path, verify=False) as db:
                import_engine.finish_plan(db, plan_id)
            return

        # Build unified Wind batch plan subtracting already-staged keys.
        completed_keys: set[tuple[str, str, str]] = set()
        for ctx in wind_contexts:
            completed_keys.update(_verified_wind_keys(ctx))
        wind_schedule = plan_wind_batches(
            [ctx["gap"] for ctx in wind_contexts],
            max_formulas=getattr(wind, "preferred_batch_max_formulas", lambda: 60)(),
            plan_id=plan_id,
            completed_keys=completed_keys,
        )
        ctx_by_code = {ctx["code"]: ctx for ctx in wind_contexts}

        if wind_schedule.total_batches == 0:
            for ctx in wind_contexts:
                self._finalize_wind_context(plan_id, ctx)
            with open_connection(self.db_path, verify=False) as db:
                import_engine.finish_plan(db, plan_id)
            return

        if self._should_pause(plan_id):
            with open_connection(self.db_path, verify=False) as sdb:
                for ctx in wind_contexts:
                    import_engine.save_bond_staging(sdb, plan_id, ctx["code"], ctx["staging"], keep_running=False)
            raise _PausedMidBond()

        self._set_progress(
            plan_id,
            current_bond=",".join(ctx_by_code.keys()),
            source="Wind",
            stage="WIND_CONTROL",
            date_start=plan["date_start"],
            date_end=plan["date_end"],
            current_batch=0,
            total_batches=wind_schedule.total_batches,
            formula_count=wind_schedule.total_formulas,
            involved_bonds=list(ctx_by_code.keys()),
        )
        if self._should_pause(plan_id):
            raise _PausedMidBond()
        if not wind.check_health().available:
            raise WindUnavailableError("WIND_DRIVER_UNAVAILABLE")
        if self._should_pause(plan_id):
            raise _PausedMidBond()
        sess = wind.open_batch_session(f"{plan_id}-{uuid.uuid4().hex[:6]}",
                                       should_pause=lambda: self._should_pause(plan_id))
        if sess is None:
            raise _PausedMidBond()
        max_batch_for_bond = {
            code: max(batches) if batches else 0
            for code, batches in wind_schedule.per_bond_batches.items()
        }
        committed_codes: set[str] = set()
        try:
            for wb in wind_schedule.batches:
                if self._should_pause(plan_id):
                    with open_connection(self.db_path, verify=False) as sdb:
                        for c, ctx in ctx_by_code.items():
                            if c not in committed_codes:
                                import_engine.save_bond_staging(sdb, plan_id, c, ctx["staging"], keep_running=False)
                    raise _PausedMidBond()
                self._set_progress(
                    plan_id,
                    current_bond=",".join(wb.bond_codes),
                    source="Wind",
                    stage="WIND_BATCH",
                    date_start=wb.rows[0].trade_date,
                    date_end=wb.rows[-1].trade_date,
                    current_batch=wb.batch_index,
                    total_batches=wind_schedule.total_batches,
                    completed_units=wb.batch_index - 1,
                    total_units=wind_schedule.total_batches,
                    formula_count=wb.formula_count,
                    involved_bonds=list(wb.bond_codes),
                )
                if self._should_pause(plan_id):
                    raise _PausedMidBond()
                raw_rows = sess.run_batch(wb)
                by_bond = wind.normalize_batch_rows(wb, raw_rows)
                with open_connection(self.db_path, verify=False) as sdb:
                    for row_spec in wb.rows:
                        c, day = row_spec.bond_code, row_spec.trade_date
                        wstage = ctx_by_code[c]["staging"]["wind_rows"]
                        norm = by_bond.get(c, {})
                        for metric in row_spec.metrics:
                            kind = "balance" if metric == "balance" else "ib"
                            if any(r["trade_date"] == day for r in norm.get(kind, [])):
                                wstage["completed_keys"].append([c, day, metric])
                    for c, norm in by_bond.items():
                        wstage = ctx_by_code[c]["staging"]["wind_rows"]
                        for kind in ("ib", "balance"):
                            for record in norm.get(kind, []):
                                day = record["trade_date"]
                                wstage[kind][day] = record
                                wstage.setdefault("digests", {})[f"{kind}:{day}"] = _row_digest(record)
                        if not import_engine.save_bond_staging(sdb, plan_id, c, ctx_by_code[c]["staging"], keep_running=True):
                            raise _PausedMidBond()
                self._set_progress(
                    plan_id,
                    completed_units=wb.batch_index,
                    last_success_at=_iso_now(),
                )
                for c in wb.bond_codes:
                    if wb.batch_index >= max_batch_for_bond.get(c, 0):
                        self._finalize_wind_context(plan_id, ctx_by_code[c])
                        committed_codes.add(c)
            for c, ctx in ctx_by_code.items():
                if c not in committed_codes:
                    self._finalize_wind_context(plan_id, ctx)
                    committed_codes.add(c)
        finally:
            sess.close_workbook()
        with open_connection(self.db_path, verify=False) as db:
            import_engine.finish_plan(db, plan_id)

    def _finalize_wind_context(self, plan_id: str, ctx: dict) -> None:
        code = ctx["code"]
        wstage = ctx["staging"].get("wind_rows") or {}
        ib_map = wstage.get("ib") or {}
        bal_map = wstage.get("balance") or {}
        try:
            if ctx["ib_days"]:
                missing_ib = [d for d in ctx["ib_days"] if d not in ib_map]
                if missing_ib:
                    raise RuntimeError("INCOMPLETE_WIND_IB_FOR_GAP")
                ctx["batch"].wind_interbank_daily.extend(ib_map[d] for d in ctx["ib_days"])
                ctx["sources"]["wind_ib"] = {"driver": "mac_applescript", "days": len(ctx["ib_days"])}
            if ctx["out_days"]:
                missing_out = [
                    d for d in ctx["out_days"]
                    if d not in bal_map or int(bal_map[d].get("is_approx") or 0) != 0
                ]
                if missing_out:
                    raise RuntimeError("INCOMPLETE_WIND_OUTSTANDING_FOR_GAP")
                ctx["batch"].historical_outstanding.extend(bal_map[d] for d in ctx["out_days"])
                ctx["sources"]["wind_out"] = {"driver": "mac_applescript", "days": len(ctx["out_days"])}
            ctx["sources"]["wind"] = {"driver": "mac_applescript", "single_workbook": True}
            self._commit_wind_context(plan_id, ctx)
        except Exception as exc:
            preserved = {
                **ctx["base_checkpoint"],
                **ctx["valuation_checkpoint"],
                "staging": ctx["staging"],
            }
            with open_connection(self.db_path, verify=False) as db:
                import_engine.mark_bond_failed(db, plan_id, code, safe_error(exc), checkpoint=preserved)

    def _commit_wind_context(self, plan_id: str, ctx: dict) -> None:
        code = ctx["code"]
        batch = ctx["batch"]
        business_rows = sum(len(getattr(batch, slot)) for slot in (
            "dm_valuations", "dm_trades", "dm_exchange_daily", "wind_interbank_daily", "historical_outstanding"))
        if business_rows == 0 and ctx["row"] is None:
            raise RuntimeError("NO_BUSINESS_ROWS_FOR_NEW_BOND")
        with open_connection(self.db_path, verify=False) as db:
            written = import_engine.commit_bond(
                db, plan_id, code, batch,
                {**ctx["base_checkpoint"], **ctx["valuation_checkpoint"], "sources": ctx["sources"],
                 "gap": ctx["gap"].model_dump(),
                 "completed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
                seed_bonds=[ctx["identity"]] if ctx["identity"] and ctx["row"] is None else None,
            )
        if self._on_write is not None:
            try:
                self._on_write(code, [table for table, count in written.items() if count], written)
            except Exception:
                pass

    def _execute_bond(self, plan: dict, item: dict, provider, wind) -> None:
        """One claimed bond: recompute its real gap, fetch only missing slices, commit atomically.

        Every requested source and date window is validated separately: a master bond row
        or one source's data cannot mark an empty/windless window DONE.  Any failure marks
        the item FAILED (not DONE), so retry/resume can pick it up again.
        """
        code = item["bond_code"]
        plan_id = plan["plan_id"]
        checkpoint = _checkpoint(item)
        identity = checkpoint.get("identity")
        with open_connection(self.db_path, verify=False) as db:
            row = db.execute("SELECT * FROM bonds WHERE bond_code=?", (code,)).fetchone()
            if row is None:
                if not identity:
                    import_engine.mark_bond_failed(db, plan_id, code, "UNVERIFIED_NEW_BOND")
                    return
                bond_meta = dict(identity)
                bond_meta.setdefault("bond_code", code)
                bond_meta.setdefault("market", identity.get("market") or code.rsplit(".", 1)[-1])
            else:
                bond_meta = dict(row)
                if isinstance(checkpoint.get("bond_meta"), dict):
                    for k, v in checkpoint["bond_meta"].items():
                        if not bond_meta.get(k) and v is not None:
                            bond_meta[k] = v
            gap = compute_bond_gap(db, bond_meta, plan["date_start"], plan["date_end"],
                                  plan["channel_mode"], bool(plan["backfill_wind_gaps"]))
            _check_confirmed_scope(checkpoint, gap)
            issue_size = self._trusted_issue_size(bond_meta, identity)
            dm_all_days = sorted(set(gap.dm_missing_dates) | set(gap.dm_review_dates))
            open_days = _load_open_days(db, gap.market, dm_all_days[0], dm_all_days[-1]) if dm_all_days else []
        if not gap.needs_work():
            with open_connection(self.db_path, verify=False) as db:
                if not import_engine.skip_bond(db, plan_id, code,
                                              {**checkpoint, "gap": gap.model_dump(),
                                               "sources": {"dm": {"days": 0}, "wind": {"days": 0}}}):
                    # Plan/terminal state changed concurrently: nothing to write.
                    return
            return

        batch = NormalizedBatch()
        sources: dict = {}
        try:
            dm_missing = set(gap.dm_missing_dates)
            dm_review = set(gap.dm_review_dates)
            dm_days = sorted(dm_missing | dm_review)
            dm_windows_ranges = contiguous_ranges(dm_days) if dm_days else []
            ib_days = sorted(set(gap.wind_ib_missing_dates)) if plan["channel_mode"] == "DM_WIND" else []
            out_days = sorted(set(gap.wind_out_missing_dates)) if plan["channel_mode"] == "DM_WIND" else []
            ib_ranges = contiguous_ranges(ib_days) if ib_days else []
            out_ranges = contiguous_ranges(out_days) if out_days else []
            total_batches = len(dm_windows_ranges) + len(ib_ranges) + len(out_ranges)
            completed_batches = 0
            self._set_progress(
                plan_id,
                current_bond=code,
                source="DM",
                stage="PLANNING",
                date_start=gap.target_start,
                date_end=gap.target_end,
                current_batch=0,
                total_batches=total_batches,
                completed_units=0,
                total_units=len(dm_days) + len(ib_days) + len(out_days),
                last_error=None,
                retry_hint=None,
            )

            raw_staging = checkpoint.get("staging")
            staging = (
                raw_staging
                if isinstance(raw_staging, dict)
                and raw_staging.get("plan_id") == plan_id
                and raw_staging.get("bond_code") == code
                and raw_staging.get("version") == 1
                else None
            )
            if staging is None:
                staging = {"version": 1, "plan_id": plan_id, "bond_code": code,
                           "dm_windows": {}, "wind_ib": {}, "wind_out": {}}

            def _pause_and_stage() -> None:
                with open_connection(self.db_path, verify=False) as sdb:
                    import_engine.save_bond_staging(sdb, plan_id, code, staging)
                raise _PausedMidBond()

            confirmed_empty: dict[str, str] = {}
            extraction_failed: dict[str, str] = {}
            dm_complete_through = None
            if dm_days:
                part_all = NormalizedBatch()
                for start, end in dm_windows_ranges:
                    win_key = f"{start}..{end}"
                    staged_win = (staging.get("dm_windows") or {}).get(win_key)
                    if isinstance(staged_win, dict) and isinstance(staged_win.get("batch"), dict):
                        s_batch = staged_win["batch"]
                        for slot in ("bonds", "dm_valuations", "dm_trades", "dm_exchange_daily", "historical_outstanding"):
                            getattr(part_all, slot).extend(s_batch.get(slot) or [])
                        confirmed_empty.update(staged_win.get("confirmed_empty") or {})
                        if staged_win.get("complete"):
                            dm_complete_through = end if dm_complete_through is None else max(dm_complete_through, end)
                        completed_batches += 1
                        continue
                    if self._should_pause(plan_id):
                        _pause_and_stage()
                    self._set_progress(
                        plan_id,
                        current_bond=code,
                        source="DM",
                        stage="DM_WINDOW",
                        date_start=start,
                        date_end=end,
                        current_batch=completed_batches + 1,
                        total_batches=total_batches,
                    )
                    expected = {}
                    expected_identity = checkpoint.get("expected_identity") or {}
                    for source in (expected_identity, identity, bond_meta):
                        if isinstance(source, dict):
                            for key, target_key in (
                                ("expected_com_uni_code", "expected_com_uni_code"),
                                ("com_uni_code", "expected_com_uni_code"),
                                ("expected_bond_uni_code", "expected_bond_uni_code"),
                                ("bond_uni_code", "expected_bond_uni_code"),
                            ):
                                if source.get(key) is not None and target_key not in expected:
                                    expected[target_key] = source[key]
                            if isinstance(source.get("extra_json"), str) and source["extra_json"]:
                                try:
                                    extra = json.loads(source["extra_json"]) or {}
                                except ValueError:
                                    extra = {}
                                if extra.get("com_uni_code") is not None and "expected_com_uni_code" not in expected:
                                    expected["expected_com_uni_code"] = extra["com_uni_code"]
                                if extra.get("bond_uni_code") is not None and "expected_bond_uni_code" not in expected:
                                    expected["expected_bond_uni_code"] = extra["bond_uni_code"]
                    expected_window_dates = [d for d in dm_days if start <= d <= end]
                    part = provider.fetch({"bondCode": code, "start": start, "end": end,
                                           "expected_dates": expected_window_dates,
                                           "issue_size_wan": issue_size, **expected})
                    _merge(part_all, part, ("bonds", "dm_valuations", "dm_trades", "dm_exchange_daily",
                                            "historical_outstanding"))
                    evidence = getattr(part, "valuation_evidence", None) or {}
                    part_failed = {
                        str(k): str(v) for k, v in (evidence.get("failed_reasons") or {}).items()
                        if start <= str(k) <= end
                    }
                    if part_failed:
                        # An extraction failure on any requested date invalidates this
                        # window: it must not be mistaken for a confirmed empty date and
                        # must not be masked by a valid value on another date.
                        extraction_failed.update(part_failed)
                        raise RuntimeError("INCOMPLETE_DM_VALUATIONS_FOR_GAP")
                    part_empty = dict(evidence.get("confirmed_empty_dates") or {})
                    part_empty = {str(k): str(v) for k, v in part_empty.items() if start <= str(k) <= end}
                    confirmed_empty.update(part_empty)
                    in_window = [r for r in part.dm_valuations if start <= r.get("trade_date", "") <= end]
                    trade_window = [r for r in part.dm_trades if start <= r.get("trade_date", "") <= end]
                    needed = sorted(
                        d for d in dm_days if start <= d <= end
                    )
                    # Per-window validation is per requested date and depends on what this
                    # window actually requested:
                    #   * missing valuation dates normally need a valuation row; a date the
                    #     source explicitly confirmed empty is satisfied by that evidence;
                    #   * review-only dates (checkpoint evidence that a prior pagination /
                    #     partial import interrupted collection) are satisfied by ANY answer
                    #     for the date (a valuation OR a trade row);
                    #   * a window with no requested result at all fails.
                    if needed and not in_window and not trade_window and not any(
                        day in confirmed_empty for day in needed
                    ):
                        raise RuntimeError("EMPTY_BATCH_FOR_GAP")
                    for day in needed:
                        has_val = any(r["trade_date"] == day for r in in_window)
                        if day in dm_missing and not (has_val or day in confirmed_empty):
                            raise RuntimeError("INCOMPLETE_DM_VALUATIONS_FOR_GAP")
                        # Review-flagged date: valuation or partial trades never prove trade
                        # collection is complete; require explicit trades_complete is True.
                        if day in dm_review and evidence.get("trades_complete") is not True:
                            raise RuntimeError("INCOMPLETE_DM_TRADES_FOR_REVIEW")
                    if any(w.get("complete") for w in (evidence.get("windows") or [])):
                        dm_complete_through = end if dm_complete_through is None else max(dm_complete_through, end)
                    win_key = f"{start}..{end}"
                    staging.setdefault("dm_windows", {})[win_key] = {
                        "batch": {
                            slot: list(getattr(part, slot))
                            for slot in ("bonds", "dm_valuations", "dm_trades", "dm_exchange_daily", "historical_outstanding")
                        },
                        "confirmed_empty": dict(part_empty),
                        "complete": any(w.get("complete") for w in (evidence.get("windows") or [])),
                    }
                    with open_connection(self.db_path, verify=False) as sdb:
                        if not import_engine.save_bond_staging(sdb, plan_id, code, staging, keep_running=True):
                            raise _PausedMidBond()
                    completed_batches += 1
                    self._set_progress(
                        plan_id,
                        completed_units=completed_batches,
                        current_batch=completed_batches,
                    )
                _merge(batch, part_all, ("bonds", "dm_valuations", "dm_trades", "dm_exchange_daily",
                                         "historical_outstanding"))
                sources["dm"] = {"days": len(dm_days), "windows": len(contiguous_ranges(dm_days)),
                                 "windows_detail": contiguous_ranges(dm_days),
                                 "confirmed_empty_dates": sorted(confirmed_empty),
                                 "completed_through": dm_complete_through}
                # Carry the source-state evidence on the batch for the checkpoint.
                batch.valuation_evidence = {
                    "confirmed_empty_dates": confirmed_empty,
                    "extraction_failed_dates": extraction_failed,
                    "complete_through": dm_complete_through,
                }
            else:
                sources["dm"] = {"days": 0, "skipped": "no_gap"}

            if plan["channel_mode"] == "DM_WIND":
                ib_days = sorted(set(gap.wind_ib_missing_dates))
                out_days = sorted(set(gap.wind_out_missing_dates))
                if ib_days or out_days:
                    def wind_availability(obj) -> tuple[bool, bool]:
                        """Return (usable, explicitly_absent).

                        Only a genuinely absent driver (``None`` or driver ``none``) is the
                        documented degradation path.  An installed driver that fails its
                        health/probe, control or stability check is an error for this bond.
                        """
                        if obj is None:
                            return False, True
                        if getattr(obj, "driver", "none") == "none":
                            return False, True
                        try:
                            health = obj.check_health()
                            available = bool(getattr(health, "available", False))
                        except Exception:
                            available = False
                        return available, False

                    available, explicitly_absent = wind_availability(wind)
                    if not available and not explicitly_absent:
                        raise RuntimeError("WIND_DRIVER_UNAVAILABLE")
                    if explicitly_absent:
                        # Explicit degradation: record the reason and, only when a trusted
                        # local issuance size exists, write approximate balances.  Missing
                        # size stays unknown rather than fabricating a balance.  On a
                        # Wind-only gap (valued days already exist) a missing driver cannot
                        # be reported as successful empty batch: fail with a clear code.
                        sources["wind"] = {"driver": "none", "degraded": True,
                                           "ib_days": len(ib_days), "balance_days": len(out_days),
                                           "reason": "WIND_DRIVER_ABSENT"}
                        if gap.action_type == "WIND_GAP_ONLY":
                            raise RuntimeError("WIND_DRIVER_ABSENT_FOR_GAP")
                        if out_days and issue_size:
                            observed_days = sorted({r["trade_date"] for r in batch.dm_valuations}
                                                   | {r["trade_date"] for r in batch.dm_trades})
                            approx_days = [d for d in observed_days if d in set(out_days)]
                            batch.historical_outstanding.extend(
                                self._approximate_balances(code, approx_days, issue_size, _iso_now()))
                    else:
                        try:
                            if ib_days:
                                for start, end in contiguous_ranges(ib_days):
                                    if self._should_pause(plan_id):
                                        _pause_and_stage()
                                    self._set_progress(
                                        plan_id, current_bond=code, source="Wind", stage="WIND_IB_BATCH",
                                        date_start=start, date_end=end,
                                        current_batch=completed_batches + 1, total_batches=total_batches,
                                    )
                                    part = wind.fetch({"codes": [code], "start": start, "end": end,
                                                       "dates": _days_in(start, end, ib_days), "kind": "ib"})
                                    returned = {r["trade_date"] for r in part.wind_interbank_daily}
                                    needed = [d for d in ib_days if start <= d <= end]
                                    if any(day not in returned for day in needed):
                                        raise RuntimeError("INCOMPLETE_WIND_IB_FOR_GAP")
                                    _merge(batch, part, ("wind_interbank_daily",))
                                    completed_batches += 1
                                    self._set_progress(plan_id, completed_units=completed_batches, current_batch=completed_batches)
                                sources["wind_ib"] = {"driver": getattr(wind, "driver", "unknown"),
                                                      "days": len(ib_days), "windows": contiguous_ranges(ib_days)}
                            if out_days:
                                for start, end in contiguous_ranges(out_days):
                                    if self._should_pause(plan_id):
                                        _pause_and_stage()
                                    self._set_progress(
                                        plan_id, current_bond=code, source="Wind", stage="WIND_OUT_BATCH",
                                        date_start=start, date_end=end,
                                        current_batch=completed_batches + 1, total_batches=total_batches,
                                    )
                                    part = wind.fetch({"codes": [code], "start": start, "end": end,
                                                       "dates": _days_in(start, end, out_days), "kind": "balance"})
                                    returned = {r["trade_date"] for r in part.historical_outstanding
                                                if int(r.get("is_approx") or 0) == 0}
                                    needed = [d for d in out_days if start <= d <= end]
                                    if any(day not in returned for day in needed):
                                        raise RuntimeError("INCOMPLETE_WIND_OUTSTANDING_FOR_GAP")
                                    _merge(batch, part, ("historical_outstanding",))
                                    completed_batches += 1
                                    self._set_progress(plan_id, completed_units=completed_batches, current_batch=completed_batches)
                                sources["wind_out"] = {"driver": getattr(wind, "driver", "unknown"),
                                                       "days": len(out_days), "windows": contiguous_ranges(out_days)}
                            sources["wind"] = {"driver": getattr(wind, "driver", "unknown")}
                        except WindUnavailableError as exc:
                            # Only the explicit "no driver" case degrades; a control failure
                            # or unexpected driver error is a bond failure and must not be
                            # masked as a successful degraded run.
                            if getattr(wind, "driver", "none") != "none":
                                raise RuntimeError("WIND_DRIVER_UNAVAILABLE") from exc
                            sources["wind"] = {"driver": "none", "degraded": True,
                                               "ib_days": len(ib_days), "balance_days": len(out_days),
                                               "reason": safe_error(exc)}
                            if out_days and issue_size:
                                observed_days = sorted({r["trade_date"] for r in batch.dm_valuations}
                                                       | {r["trade_date"] for r in batch.dm_trades})
                                approx_days = [d for d in observed_days if d in set(out_days)]
                                batch.historical_outstanding.extend(
                                    self._approximate_balances(code, approx_days, issue_size, _iso_now()))
                else:
                    sources["wind"] = {"days": 0, "skipped": "no_gap"}
            else:
                sources["wind"] = {"days": 0, "not_applicable": True}

            # Final guard: a batch must contain actual business rows for at least one
            # requested source, OR a complete source answer confirming every requested
            # DM date is explicitly empty (a legitimate no-valuation day is not rolled
            # back).  The master row alone never counts as collection.
            business_rows = sum(len(getattr(batch, slot)) for slot in (
                "dm_valuations", "dm_trades", "dm_exchange_daily", "wind_interbank_daily",
                "historical_outstanding"))
            dm_all_confirmed_empty = bool(dm_days) and all(day in confirmed_empty for day in dm_days)
            is_new_bond = row is None
            if business_rows == 0 and is_new_bond:
                # A brand-new bond must never be written as an empty master shell: with
                # no business row at all there is nothing to keep; it stays retryable and
                # the UI reports "未取得业务数据".
                raise RuntimeError("NO_BUSINESS_ROWS_FOR_NEW_BOND")
            if business_rows == 0 and not dm_all_confirmed_empty:
                raise RuntimeError("EMPTY_BATCH_FOR_GAP")
            if gap.action_type != "SKIP" and not any(
                r.get("is_approx") == 0 for r in batch.historical_outstanding
            ) and gap.wind_out_missing_dates and sources.get("wind", {}).get("degraded"):
                # Degraded with no trusted size: keep a warning in checkpoint, no fake row.
                sources["wind"]["no_trusted_issue_size"] = True

            valuation_checkpoint = {}
            if dm_days:
                valuation_checkpoint = {
                    "confirmed_empty_dates": sorted(confirmed_empty),
                    "empty_reason": (next(iter(confirmed_empty.values()), None)
                                     if confirmed_empty else None),
                    "extraction_failed_dates": sorted(extraction_failed),
                    "failed_reason": (next(iter(extraction_failed.values()), None)
                                      if extraction_failed else None),
                    "dm_complete_through": dm_complete_through,
                    "partial_valuation_dates": sorted(confirmed_empty),
                }
            base_checkpoint = {
                k: v for k, v in checkpoint.items()
                if k not in ("review_dates", "pagination_interrupted_dates", "partial_import_dates",
                             "partial_dates", "partial_import", "staging")
            }
            if dm_review:
                base_checkpoint["review_cleared_dates"] = sorted(dm_review)
            with open_connection(self.db_path, verify=False) as db:
                written = import_engine.commit_bond(
                    db, plan_id, code, batch,
                    {**base_checkpoint, **valuation_checkpoint, "sources": sources,
                     "gap": gap.model_dump(),
                     "completed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())},
                    seed_bonds=[identity] if identity and row is None else None,
                )
            if self._on_write is not None:
                try:
                    self._on_write(code, [table for table, count in written.items() if count], written)
                except Exception:
                    pass
        except _PausedMidBond:
            raise
        except (DMAuthRequiredError, ConnectionError, TimeoutError, PlanPermissionDenied) as exc:
            raise
        except Exception as exc:
            # DmApiClient maps repeated transport failures to DmError(API_UNAVAILABLE) and
            # explicit permission refusal to PERMISSION_DENIED.  Both are global conditions:
            # pause and requeue (not repeated per-bond failures).
            if type(exc).__name__ == "DmError" and getattr(exc, "code", "") == "PERMISSION_DENIED":
                raise PlanPermissionDenied("DM_PERMISSION_DENIED") from exc
            if type(exc).__name__ == "DmError" and getattr(exc, "code", "") == "API_UNAVAILABLE":
                raise ConnectionError("API_UNAVAILABLE") from exc
            failure_checkpoint = dict(checkpoint)
            if type(exc).__name__ == "DmError" and getattr(exc, "code", "") == "PAGINATION_INCOMPLETE":
                interrupted = sorted(set(gap.dm_missing_dates) | set(gap.dm_review_dates))
                failure_checkpoint.update({
                    "pagination_interrupted_dates": interrupted,
                    "review_dates": interrupted,
                    "failure_code": "PAGINATION_INCOMPLETE",
                })
            elif str(exc) in ("INCOMPLETE_DM_VALUATIONS_FOR_GAP",):
                # A failed extraction on a requested valuation window is recorded so the
                # next plan/estimate can show it as failed (never silently empty).  Dates
                # are recomputed from the gap so the evidence is locatable.
                failure_checkpoint.update({
                    "extraction_failed_dates": sorted(set(gap.dm_missing_dates) | set(gap.dm_review_dates)),
                    "failed_reason": "DM 估值提取失败或分页/字段异常",
                    "failure_code": "INCOMPLETE_DM_VALUATIONS_FOR_GAP",
                })
            with open_connection(self.db_path, verify=False) as db:
                import_engine.mark_bond_failed(db, plan_id, code, safe_error(exc), failure_checkpoint)
            return

def _checkpoint(item: dict) -> dict:
    try:
        value = json.loads(item.get("checkpoint_json") or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _merge(batch: NormalizedBatch, part: NormalizedBatch, slots: tuple[str, ...]) -> None:
    for slot in slots:
        getattr(batch, slot).extend(getattr(part, slot))


def _days_in(start: str, end: str, allowed: list[str]) -> list[str]:
    wanted = set(allowed)
    return [day for day in wanted if start <= day <= end]


def _iso_now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _offline_enabled() -> bool:
    from backend.app.services import runtime_guard
    return runtime_guard.offline_source_enabled()


def _default_provider(plan: dict, offline: bool):
    from backend.app.providers import dm_credentials
    from backend.app.providers.dm_provider import DMProvider
    if offline:
        from backend.app.routers.import_routes import OfflineDMProvider
        return OfflineDMProvider(channel_mode=plan["channel_mode"])
    return DMProvider(channel_mode=plan["channel_mode"], session=dm_credentials.load_dm_session())


def _default_wind():
    from backend.app.providers.wind_provider import WindProvider
    return WindProvider()
