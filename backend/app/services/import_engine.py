"""Phase-2 import engine: plan lifecycle, per-bond atomic commits and resume.

Design points that the invariant tests rely on:
  * one active plan at a time, enforced by the schema's partial unique index;
  * a bond's business rows and its ``import_plan_items`` status move in ONE transaction, so a
    crash never leaves a half-written bond or a DONE item without data;
  * every write is idempotent (INSERT OR IGNORE / UPSERT), so re-running a bond or a plan
    never duplicates rows;
  * pause/resume only flips plan status; the item table is the resume map.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Iterable, Literal

from backend.app.providers.base import NormalizedBatch
from backend.app.providers.gap_planner import BondGapPlan, compute_bond_gap

PlanStatus = Literal["DRAFT", "RUNNING", "PAUSED_CAPTCHA", "PAUSED_USER", "COMPLETED", "ABANDONED"]
ACTIVE_STATUSES = ("RUNNING", "PAUSED_CAPTCHA", "PAUSED_USER")
#: A DRAFT plan also owns the single-open slot: it was confirmed by the user and must stay
#: resumable after the window is closed mid-wizard.
OPEN_STATUSES = ("DRAFT", *ACTIVE_STATUSES)
TERMINAL_STATUSES = ("COMPLETED", "ABANDONED")


class PlanConflictError(RuntimeError):
    """A plan is already active; the caller must surface 409 and offer resume/abandon."""


class PlanStateError(RuntimeError):
    pass


class PlanEstimateStaleError(RuntimeError):
    """The gap or identity snapshot changed between estimate and plan creation."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _new_plan_id() -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{uuid.uuid4().hex[:6]}"


# ------------------------------------------------------------------ writes
_BOND_COLUMNS = ("bond_code", "short_name", "issuer", "market", "category", "bond_type",
                 "issue_method", "issue_date", "interest_start", "maturity_date",
                 "first_exercise_date", "issue_size_wan", "term_structure", "callable_flag",
                 "perpetual_flag", "cashflow_flag", "historical_terms_json", "waves_json",
                 "extra_json", "updated_at")
_TRADE_COLUMNS = ("dedup_hash", "bond_code", "trade_date", "trade_time", "channel", "clean_price",
                  "ytm_pct", "yte_pct", "display_yield_pct", "yield_basis", "tenor_years",
                  "tenor_source", "volume_wan", "seq_in_bucket", "price_flag", "source_json", "imported_at")
_VALUATION_COLUMNS = ("bond_code", "trade_date", "clean_price", "ytm_pct", "yte_pct", "tenor_years",
                      "tenor_source", "valuation_source", "source_json", "imported_at")
_WIND_COLUMNS = ("bond_code", "trade_date", "fetch_status", "avg_clean_price", "face_volume_wan",
                 "amount_wan", "source_label", "source_json", "imported_at")
_EXCHANGE_COLUMNS = ("bond_code", "trade_date", "avg_clean_price", "face_volume_wan", "amount_wan",
                     "trade_count", "source_label", "source_json", "imported_at")
_OUTSTANDING_COLUMNS = ("bond_code", "trade_date", "outstanding_wan", "is_approx", "source_label", "imported_at")
_CURVE_REGISTRY_COLUMNS = ("curve_id", "family", "curve_type", "tenors_json", "coverage_end", "updated_at")
_BENCHMARK_COLUMNS = ("curve_id", "trade_date", "tenor_years", "yield_pct", "source_json")


def _insert(connection: sqlite3.Connection, table: str, columns: tuple[str, ...], rows: Iterable[dict], *, upsert: bool = False) -> int:
    """Insert rows, treating an existing PK as "already have it".

    ``INSERT OR IGNORE`` is deliberately NOT used: it also swallows NOT NULL / CHECK
    violations, which would silently drop a malformed source row while reporting success.
    Here a duplicate PK is detected explicitly (existing row with the same key is skipped)
    and every other integrity error propagates, so a bad batch aborts its bond transaction.
    """
    rows = [row for row in rows if row]
    if not rows:
        return 0
    placeholders = ",".join("?" for _ in columns)
    sql = f"INSERT INTO {table}({','.join(columns)}) VALUES({placeholders})"
    count = 0
    for row in rows:
        values = [row.get(column) for column in columns]
        try:
            connection.execute(sql, values)
            count += 1
        except sqlite3.IntegrityError:
            if upsert:
                updates = ",".join(f"{column}=excluded.{column}" for column in columns if column not in ("bond_code", "trade_date"))
                connection.execute(
                    f"INSERT INTO {table}({','.join(columns)}) VALUES({placeholders}) "
                    f"ON CONFLICT DO UPDATE SET {updates}",
                    values,
                )
                count += 1
                continue
            # A duplicate primary key is the expected idempotent case; anything else is a real
            # data defect and must fail the bond.
            key_columns = {"bonds": ("bond_code",), "dm_valuations": ("bond_code", "trade_date"),
                           "dm_trades": ("dedup_hash",), "wind_interbank_daily": ("bond_code", "trade_date"),
                           "dm_exchange_daily": ("bond_code", "trade_date"),
                           "historical_outstanding": ("bond_code", "trade_date")}.get(table)
            if key_columns and _row_exists(connection, table, key_columns, row):
                continue
            raise
    return count


def _row_exists(connection: sqlite3.Connection, table: str, key_columns: tuple[str, ...], row: dict) -> bool:
    where = " AND ".join(f"{column}=?" for column in key_columns)
    found = connection.execute(
        f"SELECT 1 FROM {table} WHERE {where}", [row.get(column) for column in key_columns]
    ).fetchone()
    return found is not None


def _upsert_valuations_fill_null(connection: sqlite3.Connection, rows: Iterable[dict]) -> int:
    """Insert dm_valuations, or backfill only NULL columns on an existing date row.

    Existing non-NULL values (e.g. a previously collected YTM or clean_price) are never
    overwritten when a later run backfills the missing basis (e.g. YTE).
    """
    rows = [row for row in rows if row]
    if not rows:
        return 0
    placeholders = ",".join("?" for _ in _VALUATION_COLUMNS)
    sql = f"INSERT INTO dm_valuations({','.join(_VALUATION_COLUMNS)}) VALUES({placeholders})"
    count = 0
    for row in rows:
        values = [row.get(column) for column in _VALUATION_COLUMNS]
        try:
            connection.execute(sql, values)
            count += 1
        except sqlite3.IntegrityError:
            existing = connection.execute(
                "SELECT * FROM dm_valuations WHERE bond_code=? AND trade_date=?",
                (row.get("bond_code"), row.get("trade_date")),
            ).fetchone()
            if existing is None:
                raise
            current = dict(existing)
            updates: dict[str, object] = {}
            for col in ("clean_price", "ytm_pct", "yte_pct", "tenor_years", "tenor_source", "valuation_source"):
                if current.get(col) is None and row.get(col) is not None:
                    updates[col] = row.get(col)
            if row.get("source_json"):
                try:
                    cur_meta = json.loads(current.get("source_json") or "{}")
                except (TypeError, ValueError):
                    cur_meta = {}
                try:
                    new_meta = json.loads(row.get("source_json") or "{}")
                except (TypeError, ValueError):
                    new_meta = {}
                if isinstance(cur_meta, dict) and isinstance(new_meta, dict):
                    merged = dict(cur_meta)
                    changed_meta = False
                    for k, v in new_meta.items():
                        if k == "basis_states" and isinstance(v, dict):
                            cur_bs = dict(merged.get("basis_states") or {})
                            for b, st in v.items():
                                if cur_bs.get(b) != "valid" and st is not None:
                                    cur_bs[b] = st
                                    changed_meta = True
                            merged["basis_states"] = cur_bs
                        elif merged.get(k) is None and v is not None:
                            merged[k] = v
                            changed_meta = True
                    if changed_meta:
                        updates["source_json"] = json.dumps(merged, ensure_ascii=False)
            if updates:
                assignments = ",".join(f"{col}=?" for col in updates)
                connection.execute(
                    f"UPDATE dm_valuations SET {assignments} WHERE bond_code=? AND trade_date=?",
                    [*updates.values(), row.get("bond_code"), row.get("trade_date")],
                )
                count += 1
    return count


def apply_batch(connection: sqlite3.Connection, batch: NormalizedBatch,
                *, seed_bonds: list[dict] | None = None) -> dict[str, int]:
    """Write one bond's batch. Caller owns the transaction.

    ``seed_bonds`` carries identities confirmed by a human before the first collection
    (a new bond has no row yet). They are inserted first — inside the same transaction as
    the business rows — so a first import writes the master record and its data together
    or not at all; a failure can never leave an empty shell bond.
    """
    written: dict[str, int] = {}
    # Bond metadata first so the child rows satisfy the FK.
    seed_rows = [_bond_row(bond) for bond in (seed_bonds or [])]
    written["bonds"] = _insert(connection, "bonds", _BOND_COLUMNS, [*seed_rows, *batch.bonds])
    written["dm_valuations"] = _upsert_valuations_fill_null(connection, batch.dm_valuations)
    written["dm_trades"] = _insert(connection, "dm_trades", _TRADE_COLUMNS, batch.dm_trades)
    written["dm_exchange_daily"] = _insert(connection, "dm_exchange_daily", _EXCHANGE_COLUMNS, batch.dm_exchange_daily)
    written["wind_interbank_daily"] = _insert(connection, "wind_interbank_daily", _WIND_COLUMNS, batch.wind_interbank_daily)
    # Exact Wind balances supersede DM approximations and pending-unit rows for the same day.
    for row in batch.historical_outstanding:
        if int(row.get("is_approx") or 0) == 0 and not str(row.get("source_label") or "").startswith("待核"):
            connection.execute(
                "DELETE FROM historical_outstanding WHERE bond_code=? AND trade_date=? "
                "AND (is_approx=1 OR source_label LIKE '待核%')",
                (row["bond_code"], row["trade_date"]),
            )
    written["historical_outstanding"] = _insert(connection, "historical_outstanding", _OUTSTANDING_COLUMNS, batch.historical_outstanding)
    written["curve_registry"] = _insert(connection, "curve_registry", _CURVE_REGISTRY_COLUMNS, batch.curve_registry, upsert=True)
    written["benchmark_curves"] = _insert(connection, "benchmark_curves", _BENCHMARK_COLUMNS, batch.benchmark_curves, upsert=True)
    return written


def pending_identity(item: dict) -> dict | None:
    """The pre-existing identity stored for a not-yet-local bond, if any."""
    raw = item.get("checkpoint_json")
    if not raw:
        return None
    try:
        checkpoint = json.loads(raw)
    except (TypeError, ValueError):
        return None
    identity = checkpoint.get("identity") if isinstance(checkpoint, dict) else None
    return identity if isinstance(identity, dict) else None


def _bond_row(identity: dict) -> dict:
    """Map a confirmed selection identity onto the bonds table's columns.

    ``callable_flag``/``perpetual_flag``/``cashflow_flag`` are NOT NULL with a DB default,
    but the insert lists them explicitly, so they must be supplied here. They are unknown at
    search-confirmation time, not false, so the flags are written as 0 and the identity
    record keeps the raw ``remainingTenor``/``rating`` for a later Wind refresh.
    """
    code = str(identity["bond_code"])
    return {
        "bond_code": code,
        "short_name": identity.get("short_name") or code,
        "issuer": identity.get("issuer") or "",
        "market": identity.get("market") or code.rsplit(".", 1)[-1],
        "issue_method": identity.get("issue_method"),
        "issue_date": identity.get("issue_date"),
        "interest_start": identity.get("interest_start"),
        "maturity_date": identity.get("maturity_date"),
        "issue_size_wan": identity.get("issue_size_wan"),
        "callable_flag": int(identity.get("callable_flag") or 0),
        "perpetual_flag": int(identity.get("perpetual_flag") or 0),
        "cashflow_flag": int(identity.get("cashflow_flag") or 0),
        "extra_json": json.dumps(
            {k: identity[k] for k in ("com_uni_code", "bond_uni_code", "source", "full_name",
                                      "remaining_tenor", "rating", "public_offering", "list_date",
                                      "issue_tenor")
             if identity.get(k) is not None},
            ensure_ascii=False,
        ) if any(identity.get(k) is not None for k in ("com_uni_code", "bond_uni_code", "source", "full_name",
                                                       "list_date", "issue_tenor")) else None,
        "updated_at": _now(),
    }


# ------------------------------------------------------------------ plans
def active_plan(connection: sqlite3.Connection) -> dict | None:
    """The one open plan, DRAFT included.

    A draft created just before the window closed is exactly the case the banner must
    recover; returning it here (while the partial index still governs start/pause) lets the
    UI offer "continue/abandon" without treating a half-prepared plan as started work.
    """
    row = connection.execute(
        "SELECT * FROM import_plans WHERE status IN ('DRAFT','RUNNING','PAUSED_CAPTCHA','PAUSED_USER') "
        "ORDER BY created_at LIMIT 1"
    ).fetchone()
    return dict(row) if row else None


def recover_interrupted(connection: sqlite3.Connection) -> int:
    """Repair a plan whose worker died with the process.

    Called once at application startup, after the single-instance lock is held, so no old
    worker can still be running. A RUNNING plan becomes PAUSED_USER and any RUNNING item
    (including an item left in a plan that was already paused before the process died)
    returns to PENDING; the per-bond transaction means any partially answered bond was
    never committed, so re-planning it from the real table state is correct.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        plans = [row[0] for row in connection.execute(
            "SELECT plan_id FROM import_plans WHERE status IN ('RUNNING','PAUSED_USER','PAUSED_CAPTCHA')"
        )]
        running = {row[0] for row in connection.execute(
            "SELECT plan_id FROM import_plans WHERE status='RUNNING'"
        )}
        total = 0
        for plan_id in plans:
            total += connection.execute(
                "UPDATE import_plan_items SET status='PENDING', updated_at=? "
                "WHERE plan_id=? AND status='RUNNING'",
                (_now(), plan_id),
            ).rowcount
            if plan_id in running:
                connection.execute(
                    "UPDATE import_plans SET status='PAUSED_USER', updated_at=? WHERE plan_id=?",
                    (_now(), plan_id),
                )
        connection.commit()
        return len(running) + total
    except Exception:
        connection.rollback()
        raise


def ensure_import_plan_columns(connection: sqlite3.Connection) -> None:
    cols = {row[1] for row in connection.execute("PRAGMA table_info(import_plans)")}
    added = False
    for col in ("input_outcomes_json", "summary_json"):
        if col not in cols:
            connection.execute(f"ALTER TABLE import_plans ADD COLUMN {col} TEXT")
            added = True
    if added:
        connection.commit()


def compute_plan_summary(plan: dict, items: list[dict], input_outcomes: list[dict] | None = None) -> dict:
    written_bonds = 0
    zero_write_bonds = 0
    skipped_bonds = 0
    failed_bonds = 0
    pending_bonds = 0
    for item in items:
        st = item.get("status")
        cp = {}
        if item.get("checkpoint_json"):
            try:
                cp = json.loads(item["checkpoint_json"]) or {}
            except (TypeError, ValueError):
                cp = {}
        if st == "DONE":
            w_rows = cp.get("written_rows")
            if w_rows is not None:
                if int(w_rows) > 0:
                    written_bonds += 1
                else:
                    zero_write_bonds += 1
            elif cp.get("changed_tables"):
                written_bonds += 1
            else:
                zero_write_bonds += 1
        elif st == "SKIPPED":
            skipped_bonds += 1
        elif st == "FAILED":
            failed_bonds += 1
        else:
            pending_bonds += 1

    raw_inputs = len(input_outcomes) if isinstance(input_outcomes, list) else len(items)
    excluded_inputs = (
        sum(1 for o in input_outcomes if o.get("decision") == "excluded")
        if isinstance(input_outcomes, list) else 0
    )
    duplicate_inputs = (
        sum(1 for o in input_outcomes if o.get("decision") == "duplicate")
        if isinstance(input_outcomes, list) else 0
    )
    confirmed_bonds = len(items)
    all_covered = bool(items) and all(
        item.get("status") == "SKIPPED" and item.get("skip_reason") == "已有覆盖"
        for item in items
    )
    return {
        "raw_inputs": raw_inputs,
        "confirmed_bonds": confirmed_bonds,
        "written_bonds": written_bonds,
        "skipped_bonds": skipped_bonds,
        "zero_write_bonds": zero_write_bonds,
        "failed_bonds": failed_bonds,
        "pending_bonds": pending_bonds,
        "excluded_inputs": excluded_inputs,
        "duplicate_inputs": duplicate_inputs,
        "all_covered": all_covered,
    }


def create_plan(connection: sqlite3.Connection, *, channel_mode: str, backfill_wind_gaps: bool,
                date_start: str, date_end: str, bonds: list[dict],
                expected_fingerprint: str | None = None,
                fingerprint_fn=None,
                input_outcomes: list[dict] | None = None) -> dict:
    """Persist a DRAFT plan plus one item per bond, refusing a second open plan.

    Items are planned with the same function preflight uses, so the estimate the user
    approved and the work that later runs cannot disagree.

    A DRAFT plan blocks a second create as well: otherwise two wizards could prepare plans
    concurrently and the later ``start`` would hit the partial unique index with an opaque
    IntegrityError instead of the 409 the UI expects. The single-active index still governs
    start/pause; this check makes the conflict happen at the earliest, clearest point.
    """
    open_plan = None
    now = _now()
    plan_id = _new_plan_id()
    ensure_import_plan_columns(connection)
    try:
        # The check-and-insert must be one immediate transaction: two wizards opening at the
        # same moment would otherwise both pass the read and the later one would fail with an
        # opaque IntegrityError (or, for two DRAFTs, not fail at all).
        connection.execute("BEGIN IMMEDIATE")
        open_plan = connection.execute(
            "SELECT plan_id FROM import_plans WHERE status IN ('DRAFT','RUNNING','PAUSED_CAPTCHA','PAUSED_USER') LIMIT 1"
        ).fetchone()
        if open_plan is not None:
            raise PlanConflictError("an import plan is already open (draft or active)")
        plans = [compute_bond_gap(connection, bond, date_start, date_end, channel_mode, backfill_wind_gaps) for bond in bonds]
        if expected_fingerprint and fingerprint_fn is not None:
            actual_fingerprint = fingerprint_fn([plan.model_dump() for plan in plans])
            if actual_fingerprint != expected_fingerprint:
                raise PlanEstimateStaleError("estimate fingerprint mismatch inside create transaction")
        outcomes_json = json.dumps(input_outcomes, ensure_ascii=False) if input_outcomes is not None else None
        connection.execute(
            "INSERT INTO import_plans(plan_id,status,channel_mode,backfill_wind_gaps,date_start,date_end,"
            "total_bonds,completed_bonds,failed_bonds,input_outcomes_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,0,0,?,?,?)",
            (plan_id, "DRAFT", channel_mode, 1 if backfill_wind_gaps else 0, date_start, date_end, len(plans), outcomes_json, now, now),
        )
        for bond, plan in zip(bonds, plans, strict=True):
            # A bond confirmed by search but not yet local has no master row; its identity is
            # persisted with the item so the first successful collection can write the master
            # row in the same transaction. Nothing is written for it at create time.
            identity = {k: bond[k] for k in ("short_name", "issuer", "market", "issue_date", "maturity_date",
                                             "interest_start", "first_exercise_date", "issue_size_wan",
                                             "com_uni_code", "bond_uni_code",
                                             "expected_com_uni_code", "expected_bond_uni_code",
                                             "source", "full_name", "remaining_tenor", "rating",
                                             "public_offering", "callable_flag", "perpetual_flag",
                                             "list_date", "issue_tenor", "fundamentals_status",
                                             "fundamentals_source")
                        if isinstance(bond, dict) and bond.get(k) is not None}
            checkpoint = {"plan": plan.model_dump(), "bond_meta": dict(identity)}
            if plan.action_type == "SKIP":
                checkpoint["skip_reason"] = plan.skip_reason or "未记录跳过原因"
            if bond.get("source") == "dm_selection":
                identity["bond_code"] = bond["bond_code"]
                identity["source"] = "dm_selection"
                checkpoint["identity"] = identity
            elif identity.get("expected_com_uni_code") is not None or identity.get("expected_bond_uni_code") is not None:
                checkpoint["expected_identity"] = {
                    k: identity[k] for k in ("expected_com_uni_code", "expected_bond_uni_code") if k in identity
                }
            connection.execute(
                "INSERT INTO import_plan_items(plan_id,bond_code,action_type,status,target_start,target_end,checkpoint_json,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (plan_id, plan.bond_code, plan.action_type, "SKIPPED" if plan.action_type == "SKIP" else "PENDING",
                 plan.target_start, plan.target_end, json.dumps(checkpoint, ensure_ascii=False), now),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return get_plan(connection, plan_id)


def get_plan(connection: sqlite3.Connection, plan_id: str, *, include_staging: bool = True) -> dict:
    row = connection.execute("SELECT * FROM import_plans WHERE plan_id=?", (plan_id,)).fetchone()
    if row is None:
        raise PlanStateError(f"unknown plan: {plan_id}")
    plan = dict(row)
    items = [dict(item) for item in connection.execute(
        "SELECT * FROM import_plan_items WHERE plan_id=? ORDER BY bond_code", (plan_id,)
    )]
    for item in items:
        cp = {}
        if item.get("checkpoint_json"):
            try:
                cp = json.loads(item["checkpoint_json"]) or {}
            except (TypeError, ValueError):
                cp = {}
        if not include_staging and "staging" in cp:
            # Pollers need progress and write summaries, not uncommitted source data.
            cp.pop("staging")
            item["checkpoint_json"] = json.dumps(cp, ensure_ascii=False)
        if "written_rows" in cp:
            item["written_rows"] = cp["written_rows"]
        elif item.get("status") == "DONE":
            item["written_rows"] = 1 if cp.get("changed_tables") else 0
        if item.get("status") == "SKIPPED":
            gap = cp.get("gap") or cp.get("plan") or {}
            item["skip_reason"] = gap.get("skip_reason") or cp.get("skip_reason") or "未记录跳过原因"
    input_outcomes = None
    if plan.get("input_outcomes_json"):
        try:
            input_outcomes = json.loads(plan["input_outcomes_json"])
        except (TypeError, ValueError):
            input_outcomes = None
    plan["input_outcomes"] = input_outcomes
    if input_outcomes is None:
        plan["input_outcomes_note"] = "旧方案未记录输入去向"
    plan["items"] = items
    # Snapshot fields consumed by the shell progress panel and write notifications.
    plan["current_bond"] = next((item["bond_code"] for item in items if item["status"] == "RUNNING"), None)
    plan["skipped_bonds"] = sum(1 for item in items if item["status"] == "SKIPPED")
    plan["done_bonds"] = sum(1 for item in items if item["status"] == "DONE")
    plan["summary"] = compute_plan_summary(plan, items, input_outcomes)
    return plan


def start_plan(connection: sqlite3.Connection, plan_id: str) -> dict:
    connection.execute("BEGIN IMMEDIATE")
    try:
        row = connection.execute("SELECT status FROM import_plans WHERE plan_id=?", (plan_id,)).fetchone()
        if row is None:
            raise PlanStateError(f"unknown plan: {plan_id}")
        if row[0] != "DRAFT":
            raise PlanStateError(f"plan {plan_id} cannot start from {row[0]}")
        changed = connection.execute(
            "UPDATE import_plans SET status='RUNNING', updated_at=? WHERE plan_id=? AND status='DRAFT'",
            (_now(), plan_id),
        ).rowcount
        if changed != 1:
            raise PlanStateError(f"plan {plan_id} state changed concurrently")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return get_plan(connection, plan_id)


def pause_plan(connection: sqlite3.Connection, plan_id: str, status: PlanStatus = "PAUSED_USER") -> dict:
    if status not in ("PAUSED_CAPTCHA", "PAUSED_USER"):
        raise PlanStateError("pause status must be PAUSED_CAPTCHA or PAUSED_USER")
    connection.execute("BEGIN IMMEDIATE")
    try:
        row = connection.execute("SELECT status FROM import_plans WHERE plan_id=?", (plan_id,)).fetchone()
        if row is None:
            raise PlanStateError(f"unknown plan: {plan_id}")
        current = row[0]
        if current in TERMINAL_STATUSES:
            raise PlanStateError(f"plan {plan_id} is already {current}")
        if current == "DRAFT":
            raise PlanStateError(f"plan {plan_id} has not started")
        changed = connection.execute(
            "UPDATE import_plans SET status=?, updated_at=? WHERE plan_id=? AND status NOT IN ('COMPLETED','ABANDONED')",
            (status, _now(), plan_id),
        ).rowcount
        if changed != 1:
            raise PlanStateError(f"plan {plan_id} state changed concurrently")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return get_plan(connection, plan_id)


def resume_plan(connection: sqlite3.Connection, plan_id: str) -> dict:
    connection.execute("BEGIN IMMEDIATE")
    try:
        row = connection.execute("SELECT status FROM import_plans WHERE plan_id=?", (plan_id,)).fetchone()
        if row is None:
            raise PlanStateError(f"unknown plan: {plan_id}")
        if row[0] not in ("PAUSED_CAPTCHA", "PAUSED_USER"):
            raise PlanStateError(f"plan {plan_id} is not paused")
        changed = connection.execute(
            "UPDATE import_plans SET status='RUNNING', updated_at=? WHERE plan_id=? "
            "AND status IN ('PAUSED_CAPTCHA','PAUSED_USER')",
            (_now(), plan_id),
        ).rowcount
        if changed != 1:
            raise PlanStateError(f"plan {plan_id} state changed concurrently")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return get_plan(connection, plan_id)


def abandon_plan(connection: sqlite3.Connection, plan_id: str) -> dict:
    """Release the single-active lock; already committed bonds stay.

    A terminal plan is refused: "abandon" must never rewrite a completed history entry.
    The terminal check and update share one write transaction.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        row = connection.execute("SELECT status FROM import_plans WHERE plan_id=?", (plan_id,)).fetchone()
        if row is None:
            raise PlanStateError(f"unknown plan: {plan_id}")
        if row[0] in TERMINAL_STATUSES:
            raise PlanStateError(f"plan {plan_id} is already {row[0]}")
        changed = connection.execute(
            "UPDATE import_plans SET status='ABANDONED', updated_at=? WHERE plan_id=? "
            "AND status NOT IN ('COMPLETED','ABANDONED')",
            (_now(), plan_id),
        ).rowcount
        if changed != 1:
            raise PlanStateError(f"plan {plan_id} state changed concurrently")
        # Clear any isolated mid-bond staging for this abandoned plan.
        for code, raw_cp in connection.execute(
            "SELECT bond_code, checkpoint_json FROM import_plan_items WHERE plan_id=? AND checkpoint_json IS NOT NULL",
            (plan_id,),
        ).fetchall():
            try:
                cp = json.loads(raw_cp or "{}")
            except ValueError:
                cp = {}
            if isinstance(cp, dict) and "staging" in cp:
                cp.pop("staging", None)
                connection.execute(
                    "UPDATE import_plan_items SET checkpoint_json=?, updated_at=? WHERE plan_id=? AND bond_code=?",
                    (json.dumps(cp, ensure_ascii=False), _now(), plan_id, code),
                )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return get_plan(connection, plan_id)

def finish_plan(connection: sqlite3.Connection, plan_id: str) -> dict:
    """COMPLETED only when every item is terminal; otherwise hold in PAUSED_USER.

    A concurrent abandon/complete is never overwritten; the update is conditional under
    the write lock and counters come from the current item rows.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        current = connection.execute("SELECT status FROM import_plans WHERE plan_id=?", (plan_id,)).fetchone()
        if current is None:
            raise PlanStateError(f"unknown plan: {plan_id}")
        if current[0] in TERMINAL_STATUSES:
            connection.commit()
            return get_plan(connection, plan_id)
        counts = {row[0]: row[1] for row in connection.execute(
            "SELECT status, count(*) FROM import_plan_items WHERE plan_id=? GROUP BY status", (plan_id,)
        )}
        failed = counts.get("FAILED", 0)
        pending = counts.get("PENDING", 0) + counts.get("RUNNING", 0)
        done = counts.get("DONE", 0) + counts.get("SKIPPED", 0)
        if current[0] == "RUNNING":
            status = "COMPLETED" if failed == 0 and pending == 0 else "PAUSED_USER"
        else:
            status = current[0]
        connection.execute(
            "UPDATE import_plans SET status=?, completed_bonds=?, failed_bonds=?, updated_at=? WHERE plan_id=? "
            "AND status NOT IN ('ABANDONED','COMPLETED')",
            (status, done, failed, _now(), plan_id),
        )
        connection.commit()
        return get_plan(connection, plan_id)
    except Exception:
        connection.rollback()
        raise


def claim_bond(connection: sqlite3.Connection, plan_id: str, bond_code: str) -> bool:
    """Claim one PENDING item for execution under the write lock.

    The plan must still be RUNNING: a pause/abandon that landed after the loop read the
    snapshot must prevent a new bond from starting.  Returns True only when the row
    actually transitioned PENDING -> RUNNING.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        plan = connection.execute("SELECT status FROM import_plans WHERE plan_id=?", (plan_id,)).fetchone()
        if plan is None or plan[0] != "RUNNING":
            connection.rollback()
            return False
        changed = connection.execute(
            "UPDATE import_plan_items SET status='RUNNING', updated_at=? "
            "WHERE plan_id=? AND bond_code=? AND status='PENDING'",
            (_now(), plan_id, bond_code),
        ).rowcount
        connection.commit()
        return changed == 1
    except Exception:
        connection.rollback()
        raise


def save_bond_staging(connection: sqlite3.Connection, plan_id: str, bond_code: str, staging: dict,
                      *, keep_running: bool = False) -> bool:
    """Persist isolated mid-bond staging in checkpoint_json (requeue to PENDING unless keep_running)."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        plan = connection.execute("SELECT status FROM import_plans WHERE plan_id=?", (plan_id,)).fetchone()
        if plan is None or plan[0] in TERMINAL_STATUSES:
            connection.rollback()
            return False
        row = connection.execute(
            "SELECT checkpoint_json FROM import_plan_items WHERE plan_id=? AND bond_code=?",
            (plan_id, bond_code),
        ).fetchone()
        if row is None:
            connection.rollback()
            return False
        try:
            cp = json.loads(row[0] or "{}")
        except ValueError:
            cp = {}
        if not isinstance(cp, dict):
            cp = {}
        cp["staging"] = staging
        next_status = "RUNNING" if keep_running else "PENDING"
        connection.execute(
            "UPDATE import_plan_items SET status=?, checkpoint_json=?, updated_at=? "
            "WHERE plan_id=? AND bond_code=? AND status IN ('PENDING','RUNNING')",
            (next_status, json.dumps(cp, ensure_ascii=False), _now(), plan_id, bond_code),
        )
        connection.commit()
        return True
    except Exception:
        connection.rollback()
        raise


def skip_bond(connection: sqlite3.Connection, plan_id: str, bond_code: str,
              checkpoint: dict | None = None) -> bool:
    """Mark a claimed bond SKIPPED when a live gap recheck finds no work.

    Pause at the bond boundary allows the in-flight item to finish, but abandon and any
    terminal plan are absolute.  The item must already be RUNNING (or still PENDING for a
    direct unit call); the update and completed counter share one transaction.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        plan = connection.execute("SELECT status FROM import_plans WHERE plan_id=?", (plan_id,)).fetchone()
        if plan is None or plan[0] in TERMINAL_STATUSES:
            connection.rollback()
            return False
        item = connection.execute(
            "SELECT status FROM import_plan_items WHERE plan_id=? AND bond_code=?", (plan_id, bond_code)
        ).fetchone()
        if item is None or item[0] not in ("PENDING", "RUNNING"):
            connection.rollback()
            return False
        changed = connection.execute(
            "UPDATE import_plan_items SET status='SKIPPED', checkpoint_json=?, updated_at=? "
            "WHERE plan_id=? AND bond_code=? AND status IN ('PENDING','RUNNING')",
            (json.dumps(checkpoint or {}, ensure_ascii=False), _now(), plan_id, bond_code),
        ).rowcount
        if changed != 1:
            connection.rollback()
            return False
        done = connection.execute(
            "SELECT count(*) FROM import_plan_items WHERE plan_id=? AND status IN ('DONE','SKIPPED')", (plan_id,)
        ).fetchone()[0]
        connection.execute(
            "UPDATE import_plans SET completed_bonds=?, updated_at=? WHERE plan_id=?", (done, _now(), plan_id)
        )
        connection.commit()
        return True
    except Exception:
        connection.rollback()
        raise


def commit_bond(connection: sqlite3.Connection, plan_id: str, bond_code: str,
                batch: NormalizedBatch, checkpoint: dict | None = None,
                seed_bonds: list[dict] | None = None) -> dict:
    """One bond, one transaction: business rows + item status + counters.

    Failure rolls back both, so a resumed run re-plans that bond from the real table state.
    ``seed_bonds`` is the human-confirmed identity for a bond not yet in ``bonds``; it is
    written in the same transaction, so the first collection either lands completely
    (master row + data + DONE) or not at all.

    The plan/item state is re-read *inside* BEGIN IMMEDIATE: a concurrent abandon must
    reject late writes, and pause at the bond boundary may allow an already-RUNNING item
    to finish.  Every counter update checks the row it changed.
    """
    try:
        connection.execute("BEGIN IMMEDIATE")
        current = connection.execute(
            "SELECT status FROM import_plans WHERE plan_id=?", (plan_id,)
        ).fetchone()
        if current is None:
            raise PlanStateError(f"unknown plan: {plan_id}")
        item = connection.execute(
            "SELECT status FROM import_plan_items WHERE plan_id=? AND bond_code=?", (plan_id, bond_code)
        ).fetchone()
        item_state = item[0] if item else None
        # Pause takes effect at the next bond boundary: an already-RUNNING item may finish.
        # ABANDONED/COMPLETED are absolute and never accept a late write.
        allowed = current[0] == "RUNNING" or (
            current[0] in ("PAUSED_USER", "PAUSED_CAPTCHA") and item_state == "RUNNING"
        )
        if not allowed:
            raise PlanStateError(f"plan {plan_id} is {current[0]}, not RUNNING")
        written = apply_batch(connection, batch, seed_bonds=seed_bonds)
        written_rows = sum(int(count or 0) for count in written.values())
        checkpoint_payload = {
            **(checkpoint or {}),
            "changed_tables": [table for table, count in written.items() if count],
            "written_rows": written_rows,
        }
        changed = connection.execute(
            "UPDATE import_plan_items SET status='DONE', checkpoint_json=?, updated_at=? "
            "WHERE plan_id=? AND bond_code=? AND status IN ('PENDING','RUNNING')",
            (json.dumps(checkpoint_payload, ensure_ascii=False), _now(), plan_id, bond_code),
        ).rowcount
        if changed != 1:
            raise PlanStateError(f"import item {bond_code} is no longer pending")
        done = connection.execute(
            "SELECT count(*) FROM import_plan_items WHERE plan_id=? AND status IN ('DONE','SKIPPED')", (plan_id,)
        ).fetchone()[0]
        updated = connection.execute(
            "UPDATE import_plans SET completed_bonds=?, updated_at=? WHERE plan_id=? "
            "AND status NOT IN ('ABANDONED','COMPLETED')", (done, _now(), plan_id)
        ).rowcount
        if updated != 1:
            raise PlanStateError(f"plan {plan_id} state changed concurrently")
        connection.commit()
        return written
    except Exception:
        connection.rollback()
        raise

def mark_bond_failed(connection: sqlite3.Connection, plan_id: str, bond_code: str, error: str, checkpoint: dict | None = None) -> None:
    """Record a failure without touching business rows; terminal plans are immutable."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        plan = connection.execute("SELECT status FROM import_plans WHERE plan_id=?", (plan_id,)).fetchone()
        if plan is None or plan[0] in TERMINAL_STATUSES:
            connection.commit()
            return
        item = connection.execute(
            "SELECT status FROM import_plan_items WHERE plan_id=? AND bond_code=?", (plan_id, bond_code)
        ).fetchone()
        if item is None or item[0] not in ("PENDING", "RUNNING"):
            connection.commit()
            return
        changed = connection.execute(
            "UPDATE import_plan_items SET status='FAILED', error_message=?, checkpoint_json=?, updated_at=? "
            "WHERE plan_id=? AND bond_code=? AND status IN ('PENDING','RUNNING')",
            (error[:500], json.dumps(checkpoint or {}, ensure_ascii=False), _now(), plan_id, bond_code),
        ).rowcount
        if changed != 1:
            connection.commit()
            return
        failed = connection.execute(
            "SELECT count(*) FROM import_plan_items WHERE plan_id=? AND status='FAILED'", (plan_id,)
        ).fetchone()[0]
        connection.execute(
            "UPDATE import_plans SET failed_bonds=?, updated_at=? WHERE plan_id=? AND status NOT IN ('ABANDONED','COMPLETED')",
            (failed, _now(), plan_id),
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise

def retry_failed_items(connection: sqlite3.Connection, plan_id: str) -> int:
    """Reset FAILED items to PENDING so 'only retry failures' can run."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        plan = connection.execute("SELECT status FROM import_plans WHERE plan_id=?", (plan_id,)).fetchone()
        if plan is None:
            raise PlanStateError(f"unknown plan: {plan_id}")
        if plan[0] in TERMINAL_STATUSES:
            raise PlanStateError(f"plan {plan_id} is already {plan[0]}")
        cursor = connection.execute(
            "UPDATE import_plan_items SET status='PENDING', error_message=NULL, updated_at=? "
            "WHERE plan_id=? AND status='FAILED'",
            (_now(), plan_id),
        )
        retried = cursor.rowcount
        if retried:
            connection.execute(
                "UPDATE import_plans SET failed_bonds=0, "
                "status=CASE WHEN status='DRAFT' THEN status ELSE 'RUNNING' END, updated_at=? WHERE plan_id=?",
                (_now(), plan_id),
            )
        connection.commit()
        return retried
    except Exception:
        connection.rollback()
        raise
