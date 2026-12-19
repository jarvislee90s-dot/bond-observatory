from __future__ import annotations

import os
import statistics
import time
from pathlib import Path

import pytest
import sqlite3
from fastapi.testclient import TestClient

from backend.app.main import create_app
from tests.backend.conftest import TOKEN


def test_basket_query_filter_sort_pagination(client, auth):
    response = client.post(
        "/api/observatory/basket/query",
        headers=auth,
        json={"market": "SZ", "search": "万科", "sort_metric": "face", "page": 1, "page_size": 50, "sort_start": "2025-01-01", "sort_end": "2026-12-06"},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert {"total", "page", "page_size", "items", "facets"} <= payload.keys()
    assert payload["total"] >= 1 and len(payload["items"]) <= 50
    for item in payload["items"]:
        assert item["market"] == "SZ"
        assert {"faceWan", "tradeDays", "turnoverPct"} <= item["liquidity"].keys()
        assert {"hasApproxOutstanding", "missingWindInterbankDays", "noTradeDays"} <= item["coverage"].keys()


def test_meta_issuers_and_trades_contract(client, auth):
    meta = client.get("/api/observatory/meta", headers=auth)
    assert meta.status_code == 200
    assert len(meta.json()["defaultIds"]) == 4
    assert meta.json()["calendarBounds"]["last"] == "2027-12-31"
    issuers = client.get("/api/observatory/issuers?q=华发&limit=30", headers=auth)
    assert issuers.status_code == 200 and len(issuers.json()) <= 30
    selection = client.post(
        "/api/observatory/selection", headers=auth,
        json={"ids": ["148775.SZ"], "start": "2025-01-01", "end": "2026-12-06", "details": False},
    )
    assert selection.status_code == 200, selection.text
    assert {"observations", "quantities", "curveNodes", "curveTenors", "calendar", "closedCalendar", "sourceRows", "coverageAlerts"} <= selection.json().keys()
    trades = client.get("/api/observatory/trades?bond_code=148775.SZ&start=2025-01-01&end=2026-12-06&page=1&page_size=100", headers=auth)
    assert trades.status_code == 200
    assert len(trades.json()["items"]) <= 100
    assert trades.json()["total"] >= len(trades.json()["items"])


@pytest.mark.parametrize(
    ("bond_code", "approx", "missing"),
    # 232680045.IB full-range window 2025-01-01..2026-12-06 has 27 uncollected
    # days (2026-10-21..11-26) beyond its 3 NO_TRADE days, so it alerts;
    # the NO_TRADE-only window expectation lives in
    # test_self_review_boundaries (2026-01-04..06 silent).
    [("240531.SH", 1, 0), ("232480007.IB", 0, 1), ("232680045.IB", 0, 1)],
)
def test_selection_coverage_alerts_exact_semantics(client, auth, bond_code, approx, missing):
    response = client.post(
        "/api/observatory/selection", headers=auth,
        json={"ids": [bond_code], "start": "2025-01-01", "end": "2026-12-06", "details": False},
    )
    assert response.status_code == 200
    alerts = response.json()["coverageAlerts"]
    assert len(alerts["approxOutstanding"]) == approx
    assert len(alerts["missingWindInterbank"]) == missing
    if missing:
        assert alerts["missingWindInterbank"][0]["missingDays"] >= 15


def test_wind_three_states_match_selection_and_list_filters(client, auth, golden_db):
    days = ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"]
    with sqlite3.connect(golden_db) as connection:
        for code, name in (("TESTDMONLY.IB", "纯DM测试"), ("TESTGAPPED.IB", "首尾缺口测试"), ("TESTNOTRADE.IB", "无成交测试")):
            connection.execute(
                "INSERT INTO bonds(bond_code,short_name,issuer,market,updated_at) VALUES(?,?,?,?,?)",
                (code, name, "HTTP边界发行人", "IB", "2026-12-06T00:00:00Z"),
            )
            connection.executemany(
                "INSERT INTO dm_valuations(bond_code,trade_date,clean_price,ytm_pct,valuation_source,imported_at) VALUES(?,?,?,?,?,?)",
                [(code, day, 99.5, 2.1, "DM中债估值", "2026-12-06T00:00:00Z") for day in days],
            )
        connection.executemany(
            "INSERT INTO wind_interbank_daily(bond_code,trade_date,fetch_status,avg_clean_price,face_volume_wan,amount_wan,imported_at) VALUES(?,?,?,?,?,?,?)",
            [("TESTGAPPED.IB", day, "OK", 99.5, 1000, 995, "2026-12-06T00:00:00Z") for day in days[1:3]],
        )
        connection.executemany(
            "INSERT INTO wind_interbank_daily(bond_code,trade_date,fetch_status,imported_at) VALUES(?,?,?,?)",
            [("TESTNOTRADE.IB", day, "NO_TRADE", "2026-12-06T00:00:00Z") for day in days],
        )
    expected = {"TESTDMONLY.IB": (5, 0, 1), "TESTGAPPED.IB": (3, 0, 1), "TESTNOTRADE.IB": (0, 5, 0)}
    for code, (missing_days, no_trade_days, filtered_total) in expected.items():
        selection = client.post("/api/observatory/selection", headers=auth, json={"ids": [code], "start": days[0], "end": days[-1]}).json()
        alerts = selection["coverageAlerts"]["missingWindInterbank"]
        assert (alerts[0]["missingDays"] if alerts else 0) == missing_days
        item = client.post("/api/observatory/basket/query", headers=auth, json={"search": code, "sort_start": days[0], "sort_end": days[-1]}).json()["items"][0]
        assert item["coverage"]["missingWindInterbankDays"] == missing_days
        assert item["coverage"]["noTradeDays"] == no_trade_days
        filtered = client.post("/api/observatory/basket/query", headers=auth, json={"search": code, "coverage_filter": "missing_wind", "sort_start": days[0], "sort_end": days[-1]}).json()
        assert filtered["total"] == filtered_total


@pytest.mark.skipif(not os.environ.get("BOND_OBS_STRESS_DB"), reason="Set BOND_OBS_STRESS_DB to the isolated 50k database")
def test_basket_query_stress_50k_latency():
    path = Path(os.environ["BOND_OBS_STRESS_DB"]).resolve()
    app = create_app(db_path=path, local_token=TOKEN)
    headers = {"X-Local-Token": TOKEN, "Origin": "tauri://localhost"}
    durations = []
    with TestClient(app) as client:
        for index in range(20):
            started = time.perf_counter()
            response = client.post(
                "/api/observatory/basket/query", headers=headers,
                json={"search": f"合成发行人{index % 100:04d}", "market": "IB", "sort_metric": "face", "sort_start": "2026-09-01", "sort_end": "2026-12-06", "page": 1, "page_size": 50},
            )
            durations.append((time.perf_counter() - started) * 1000)
            assert response.status_code == 200
            assert len(response.json()["items"]) <= 50
    ordered = sorted(durations)
    p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95) - 1)]
    print(f"50k basket P95: {p95:.2f}ms; median: {statistics.median(durations):.2f}ms")
    assert p95 < 100
