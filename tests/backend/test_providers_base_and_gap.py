from __future__ import annotations

import math
from typing import Any, ClassVar, Literal

import pytest


# --------------------------------------------------------------- TET pipeline


def test_tet_pipeline_executes_in_strict_order():
    """fetch() must run transform_query -> extract_raw -> transform_data, once each."""
    from backend.app.providers.base import BaseProvider, NormalizedBatch

    calls: list[str] = []

    class Recorder(BaseProvider):
        name: ClassVar[str] = "recorder"

        def check_health(self):
            raise NotImplementedError

        def transform_query(self, params: dict) -> dict:
            calls.append("query")
            return {"code": params["code"], "start": "2026-01-01"}

        def extract_raw(self, query: dict) -> Any:
            calls.append("extract")
            return {"rows": [{"bond_code": query["code"], "trade_date": "2026-01-02"}]}

        def transform_data(self, raw: Any, query: dict) -> NormalizedBatch:
            calls.append("transform")
            return NormalizedBatch(dm_valuations=raw["rows"])

    batch = Recorder().fetch({"code": "232680045.IB"})
    assert calls == ["query", "extract", "transform"]
    assert batch.dm_valuations[0]["bond_code"] == "232680045.IB"


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_normalized_batch_rejects_non_finite_numbers(bad):
    """A source must never smuggle NaN/Infinity into SQLite."""
    from backend.app.providers.base import NormalizedBatch

    with pytest.raises(ValueError):
        NormalizedBatch(dm_valuations=[{"bond_code": "X.IB", "trade_date": "2026-01-02", "clean_price": bad}])
    # Nested inside a list/dict is rejected too.
    with pytest.raises(ValueError):
        NormalizedBatch(bonds=[{"bond_code": "X.IB", "terms": [{"value": bad}]}])


def test_normalized_batch_slots_are_independent_and_unknown_fields_rejected():
    from backend.app.providers.base import NormalizedBatch

    a = NormalizedBatch()
    b = NormalizedBatch()
    a.dm_valuations.append({"bond_code": "X.IB"})
    assert b.dm_valuations == []  # no shared mutable default
    with pytest.raises(ValueError):
        NormalizedBatch(unexpected_table=[{}])


def test_provider_registry_rejects_duplicates_and_reports_health():
    from backend.app.providers.base import BaseProvider, NormalizedBatch, ProviderHealth, ProviderRegistry

    class Ok(BaseProvider):
        name: ClassVar[str] = "ok"

        def check_health(self):
            return ProviderHealth(available=True, driver="http", detail="fine", checked_at="2026-12-14T00:00:00Z")

        def transform_query(self, params): return params
        def extract_raw(self, query): return None
        def transform_data(self, raw, query): return NormalizedBatch()

    registry = ProviderRegistry()
    registry.register(Ok())
    with pytest.raises(ValueError):
        registry.register(Ok())
    assert registry.get("ok") is not None
    assert registry.health_report()["ok"]["available"] is True


# --------------------------------------------------------------- gap planner


def test_gap_planner_skips_wind_ok_and_no_trade_dates(golden_db):
    """OK and NO_TRADE dates are already answered; they must never be re-fetched."""
    from contextlib import closing

    from backend.app.db.connection import open_connection
    from backend.app.providers.gap_planner import compute_bond_gap

    with closing(open_connection(golden_db)) as db:
        row = dict(db.execute("SELECT * FROM bonds WHERE bond_code='232680045.IB'").fetchone())
        plan = compute_bond_gap(db, row, "2026-01-04", "2026-01-06", "DM_WIND", True)
    # All three January days are NO_TRADE rows in the golden sample.
    assert plan.skipped_ok_or_notrade_days == 3
    assert plan.wind_ib_missing_dates == []


def test_gap_planner_detects_is_approx_for_wind_backfill(golden_db):
    """An approximate balance day is a Wind gap even when the valuation already exists."""
    import sqlite3
    from contextlib import closing

    from backend.app.db.connection import open_connection
    from backend.app.providers.gap_planner import compute_bond_gap

    day = "2025-01-02"
    with sqlite3.connect(golden_db) as db:
        db.execute(
            "INSERT OR IGNORE INTO dm_valuations(bond_code,trade_date,imported_at) VALUES(?,?,?)",
            ("240531.SH", day, "2026-12-01T00:00:00Z"),
        )
        db.execute(
            "UPDATE historical_outstanding SET is_approx=1 WHERE bond_code='240531.SH' AND trade_date=?",
            (day,),
        )
        db.commit()

    with closing(open_connection(golden_db)) as db:
        row = dict(db.execute("SELECT * FROM bonds WHERE bond_code='240531.SH'").fetchone())
        skip = compute_bond_gap(db, row, day, day, "DM_WIND", False)
        fixed = compute_bond_gap(db, row, day, day, "DM_WIND", True)
    assert skip.action_type == "SKIP"
    assert fixed.action_type == "WIND_GAP_ONLY"
    assert fixed.wind_out_missing_dates == [day]


def test_gap_planner_dm_only_never_requests_wind(golden_db):
    from contextlib import closing

    from backend.app.db.connection import open_connection
    from backend.app.providers.gap_planner import compute_bond_gap

    with closing(open_connection(golden_db)) as db:
        row = dict(db.execute("SELECT * FROM bonds WHERE bond_code='232480007.IB'").fetchone())
        plan = compute_bond_gap(db, row, "2026-01-01", "2026-12-31", "DM_ONLY", True)
    assert plan.wind_ib_missing_dates == []
    assert plan.wind_out_missing_dates == []


def test_gap_planner_clips_to_issue_and_maturity(golden_db):
    from contextlib import closing

    from backend.app.db.connection import open_connection
    from backend.app.providers.gap_planner import compute_bond_gap

    with closing(open_connection(golden_db)) as db:
        # 012680492.IB issues 2026-02-27: a 2019 window has nothing to collect once clipped.
        row = dict(db.execute("SELECT * FROM bonds WHERE bond_code='012680492.IB'").fetchone())
        plan = compute_bond_gap(db, row, "2019-01-01", "2019-12-31", "DM_WIND", True)
    assert plan.action_type == "SKIP"
    assert plan.dm_missing_dates == []
    # A bond without issue/maturity metadata keeps the requested window instead of failing.
    with closing(open_connection(golden_db)) as db:
        bare = dict(db.execute("SELECT * FROM bonds WHERE bond_code='232680045.IB'").fetchone())
        widened = compute_bond_gap(db, bare, "2026-06-01", "2026-06-30", "DM_WIND", True)
    assert widened.target_start == "2026-06-01" and widened.target_end == "2026-06-30"


# --------------------------------------------------------------- ChinaBond


def test_curve_windows():
    from backend.app.providers.chinabond_provider import split_windows

    assert list(split_windows("2026-01-01", "2026-03-06")) == [
        ("2026-01-01", "2026-01-31"),
        ("2026-02-01", "2026-03-03"),
        ("2026-03-04", "2026-03-06"),
    ]


def test_chinabond_provider_wraps_workflow_kernel_without_wind(monkeypatch):
    """The provider must reuse the workflow kernel's HTTP post, never a Wind driver."""
    from backend.app.providers import chinabond_provider

    calls: list[str] = []

    def fake_post(url, **kwargs):
        calls.append(url)
        if url == chinabond_provider.TREE:
            return [{"name": "中债国债收益率曲线", "id": "2c", "isParent": "false"}]
        return []

    monkeypatch.setattr(chinabond_provider, "post", fake_post)
    provider = chinabond_provider.ChinaBondProvider(
        registry=[{"family": "国开债", "curve_id": "2c", "provider_code": "2c", "tenors": [1.0, 3.0]}],
        baseline=[{"family": "国开债", "date": "2025-12-31", "tenor": 1.0, "value": 2.0}],
        control_day="2025-12-31",
    )
    health = provider.check_health()
    assert health.available is True
    assert health.driver == "http"
    # No Wind driver is ever consulted.
    assert "wind" not in health.driver.lower()
    assert calls == [] or all("chinabond" in url or url == chinabond_provider.TREE for url in calls)
