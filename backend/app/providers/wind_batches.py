"""Pure Wind batch planning shared by preflight estimation (B09) and execution (B08).

Builds a deterministic, single-workbook multi-metric schedule from real bond gaps:
  * Unique key: ``(bond_code, trade_date, metric)``
  * Columns per row: ``bond_code, trade_date, avg_price, face_volume, amount, balance``
  * Only missing metrics are scheduled; exchange bonds (SH/SZ/BJ) never schedule IB
    price/volume/amount metrics.
  * Each batch packs whole ``(bond_code, trade_date)`` rows up to ``max_formulas``
    actual Wind formulas (default 60).  If adding a whole row would exceed the cap,
    the row starts the next batch.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.app.providers.gap_planner import BondGapPlan

DEFAULT_MAX_FORMULAS = 60
WINDOWS_COM_MAX_FORMULAS = 400
IB_METRICS: tuple[str, ...] = ("avg_price", "face_volume", "amount")
ALL_METRICS: tuple[str, ...] = ("avg_price", "face_volume", "amount", "balance")


@dataclass(frozen=True)
class WindBatchRow:
    bond_code: str
    market: str
    trade_date: str
    metrics: tuple[str, ...]

    @property
    def formula_count(self) -> int:
        return len(self.metrics)


@dataclass(frozen=True)
class WindBatch:
    batch_index: int
    batch_id: str
    rows: tuple[WindBatchRow, ...]
    formula_count: int
    bond_codes: tuple[str, ...]


@dataclass(frozen=True)
class WindBatchPlan:
    batches: tuple[WindBatch, ...]
    total_formulas: int
    total_batches: int
    workbook_count: int
    control_batches: int
    per_bond_formulas: dict[str, int]
    per_bond_batches: dict[str, tuple[int, ...]]


def plan_wind_batches(
    bond_plans: list[BondGapPlan],
    *,
    max_formulas: int = DEFAULT_MAX_FORMULAS,
    plan_id: str = "plan",
    completed_keys: set[tuple[str, str, str]] | None = None,
) -> WindBatchPlan:
    """Build the unified Wind batch schedule from per-bond gap plans."""
    cap = max(4, int(max_formulas or DEFAULT_MAX_FORMULAS))
    done_keys = completed_keys or set()
    rows: list[WindBatchRow] = []
    per_bond_formulas: dict[str, int] = {}

    for plan in bond_plans:
        code = plan.bond_code
        per_bond_formulas.setdefault(code, 0)
        if plan.action_type == "SKIP":
            continue
        ib_set = set(plan.wind_ib_missing_dates) if plan.market == "IB" else set()
        out_set = set(plan.wind_out_missing_dates)
        for day in sorted(ib_set | out_set):
            metrics = tuple(
                m for m in (
                    *(m for m in IB_METRICS if day in ib_set),
                    *(("balance",) if day in out_set else ()),
                )
                if (code, day, m) not in done_keys
            )
            if not metrics:
                continue
            rows.append(WindBatchRow(bond_code=code, market=plan.market, trade_date=day, metrics=metrics))
            per_bond_formulas[code] += len(metrics)

    batches: list[WindBatch] = []
    current: list[WindBatchRow] = []
    current_formulas = 0
    per_bond_batch_sets: dict[str, list[int]] = {code: [] for code in per_bond_formulas}

    def _flush() -> None:
        if not current:
            return
        idx = len(batches) + 1
        seen_codes: list[str] = []
        for r in current:
            if r.bond_code not in seen_codes:
                seen_codes.append(r.bond_code)
            if idx not in per_bond_batch_sets[r.bond_code]:
                per_bond_batch_sets[r.bond_code].append(idx)
        batches.append(WindBatch(
            batch_index=idx,
            batch_id=f"{plan_id}-wb-{idx}",
            rows=tuple(current),
            formula_count=current_formulas,
            bond_codes=tuple(seen_codes),
        ))

    for row in rows:
        if current and current_formulas + row.formula_count > cap:
            _flush()
            current = []
            current_formulas = 0
        current.append(row)
        current_formulas += row.formula_count
    _flush()

    total_formulas = sum(b.formula_count for b in batches)
    has_work = bool(batches)
    return WindBatchPlan(
        batches=tuple(batches),
        total_formulas=total_formulas,
        total_batches=len(batches),
        workbook_count=1 if has_work else 0,
        control_batches=1 if has_work else 0,
        per_bond_formulas=per_bond_formulas,
        per_bond_batches={k: tuple(v) for k, v in per_bond_batch_sets.items()},
    )
