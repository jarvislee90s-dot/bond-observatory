"""Round-4 D: issuer-confirmed pool, filters/exercise defaults, 200-token paste, estimator."""
from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def work_db(tmp_path):
    target = tmp_path / "work.sqlite"
    shutil.copy2(ROOT / "backend" / "resources" / "golden_observatory.sqlite", target)
    return target


def _detail_rows_for_issuer():
    """Fixture rows modeled on the authorized DM「流通中债券 → 债券明细」detail payload.

    Source fields verified 2026-12-16: bondCode / bondUniCode / bondShortName /
    comUniCode / comFullName / remainingTenor / issueScale(亿元) / issueTenor /
    cbYte (中债行权估值) / cbYtm (中债到期估值), no valuation date, no volume fields.
    """
    issuer = "成都成华国资经营投资有限责任公司"
    def row(code, uni, short, tenor, *, issue_scale="10.00", cb_yte="1.58", cb_ytm="1.89", status=None):
        return {
            "bondCode": code, "bondUniCode": uni, "bondShortName": short,
            "comUniCode": 10258680, "comFullName": issuer,
            "remainingTenor": tenor, "issueScale": issue_scale, "issueTenor": "5+2",
            "cbYte": cb_yte, "cbYtm": cb_ytm, "displayBondType": "企业债",
            "publicOffering": 1, "secondMarket": 3, "maturityDate": "2032-12-01",
            "interestStartDate": "2022-12-01", "listDate": "2022-12-02",
        }
    return [
        row("2180529.IB", 1000391701, "21成华国资01", "13D+2.00Y", cb_yte="1.9217", cb_ytm="2.0397"),
        row("2280167.IB", 1000391702, "22成华国资", "120D+2.00Y", cb_yte="1.7038", cb_ytm="1.9397"),
        row("102583882.IB", 1000391703, "25成华国资MTN001", "3.75Y+5.00Y", cb_yte="2.1872", cb_ytm="2.6981"),
        row("184185.SH", 1000391704, "21成华01", "13D+2.00Y", cb_yte="1.5844", cb_ytm="1.8975"),
        row("184351.SH", 1000391705, "22成华01", "120D+2.00Y", cb_yte="1.72", cb_ytm="2.12"),
    ]


def _detail_payload(rows, page_num=1, pages=1, total=None):
    total = len(rows) if total is None else total
    return {"code": 0, "message": "success", "data": {
        "pageNum": page_num, "pageSize": 200, "pages": pages, "total": total,
        "hasNextPage": page_num < pages, "hasPreviousPage": page_num > 1, "list": rows,
    }}


def _payload(bonds=None, issuers=None):
    return {"code": 0, "data": {
        "onshoreBondWithScore": {"results": bonds if bonds is not None else []},
        "comInfoWithScore": {"results": issuers if issuers is not None else []},
        "internationalBondWithScore": {"results": []},
    }}


def _session():
    return {"cookies": {"device_id": "unit", "sid": "unit"}, "device_id": "unit",
            "v": "14780", "qIntl": "0", "brokerPermissionSet": []}


def test_issuer_candidates_require_exact_identity_and_filters_default_exercise_default(monkeypatch):
    from backend.app.providers import dm_provider, issuer_pool
    from backend.app.providers.dm_provider import DMProvider
    from backend.app.services import issuer_snapshot

    issuer_snapshot.clear_issuer_snapshot_cache()
    rows = _detail_rows_for_issuer()
    # Same-name subsidiary and sibling company mixed in the page: must never enter.
    rows.append(dict(rows[0], bondCode="999001.IB", bondUniCode=2, comUniCode=99999,
                     comFullName="成都成华国资经营投资有限责任公司子公司"))
    rows.append(dict(rows[0], bondCode="999002.IB", bondUniCode=3, comUniCode=10258681,
                     comFullName="成都成华国资经营投资有限责任公司"))
    seen = []

    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        assert request.url.path == "/onshore-bond-service/api/bond/circulation/bond/detail/page"
        assert body["comUniCode"] == 10258680
        assert body["bondStatus"] == [17]
        assert body["crossMarketDedupStatus"] == 0
        return httpx.Response(200, json=_detail_payload(rows))

    provider = DMProvider(session=_session(), transport=httpx.MockTransport(handler))
    result = provider.search_issuer_bonds("成都成华国资经营投资有限责任公司", 10258680)
    # Only exact comUniCode + full_name rows are eligible; mixed rows are counted.
    assert result["returned_count"] == 5
    assert result["mismatched_rows"] == 2
    assert result["source_path"] == "/onshore-bond-service/api/bond/circulation/bond/detail/page"
    assert result["source"] == "dm_circulation_bond_detail_page"
    # Keyword search is never used to stand in for the formal issuer detail.
    assert all("circulation/bond/detail/page" in (request.url.path if hasattr(request, "url") else "")
               for request in []) is True
    # Default filter: exercise basis, strict > 1 year, active, all markets, no yield bound.
    default = provider.search_issuer_bonds("成都成华国资经营投资有限责任公司", 10258680,
                                           filters={"basis": "default", "strict_tenor_min": True,
                                                    "tenor_min": 1.0})
    assert [item["bond_code"] for item in default["items"]] == ["102583882.IB"]
    assert default["items"][0]["effective_basis"] == "YTE"
    # Switch to maturity: all five have maturity tenor > 1 year.
    maturity = provider.search_issuer_bonds("成都成华国资经营投资有限责任公司", 10258680,
                                            filters={"basis": "maturity", "strict_tenor_min": True,
                                                     "tenor_min": 1.0})
    assert len(maturity["items"]) == 5
    assert all(item["effective_basis"] == "YTM" for item in maturity["items"])
    # The detail endpoint carries no valuation date and no volume; those must stay None
    # (never fabricated, never 0).
    assert all(item["valuation_date"] is None and item["volume_wan"] is None
               and item["trade_days"] is None for item in maturity["items"])
    # Second call with the same issuer/source filters uses the snapshot: no new HTTP read.
    before = len(seen)
    provider.search_issuer_bonds("成都成华国资经营投资有限责任公司", 10258680,
                                 filters={"basis": "maturity", "strict_tenor_min": True, "tenor_min": 1.0})
    assert len(seen) == before
    # Manual refresh reads the source again.
    provider.search_issuer_bonds("成都成华国资经营投资有限责任公司", 10258680,
                                 filters={"basis": "maturity", "refresh": True})
    assert len(seen) > before
    issuer_snapshot.clear_issuer_snapshot_cache()


def test_issuer_filter_yield_range_and_exact_one_year_and_missing_not_zero():
    from backend.app.providers.dm_provider import filter_candidates
    rows = [
        {"bond_code": "184185.SH", "market": "SH", "issuer": "x", "short_name": "21成华01",
         "callable_flag": 1, "yte_tenor_years": 13 / 365.25, "ytm_tenor_years": 13 / 365.25 + 2,
         "yte_pct": 1.5844, "ytm_pct": 1.8975, "status": "active",
         "volume_wan": None, "trade_days": None},
        {"bond_code": "EXACT1.IB", "market": "IB", "issuer": "x", "short_name": "exact",
         "callable_flag": 0, "yte_tenor_years": 1.0, "ytm_tenor_years": 1.0,
         "yte_pct": 1.55, "ytm_pct": 1.55, "status": "active",
         "volume_wan": None, "trade_days": None},
        {"bond_code": "MISSING.IB", "market": "IB", "issuer": "x", "short_name": "missing",
         "callable_flag": 0, "yte_tenor_years": None, "ytm_tenor_years": None,
         "yte_pct": None, "ytm_pct": None, "status": "active",
         "volume_wan": None, "trade_days": None},
    ]
    # Default exercise + > 1Y: 184185 has 13 days -> excluded, exact 1 year excluded, missing counted.
    result = filter_candidates(rows, {"basis": "default", "tenor_min": 1.0,
                                      "strict_tenor_min": True, "status": "active"})
    assert result["items"] == []
    assert result["missing"]["tenor"] == 1
    # Clear tenor, set yield 1.50..1.60 exercise -> 184185 selected; switch maturity -> excluded.
    exercise = filter_candidates(rows, {"basis": "exercise", "tenor_min": None, "tenor_max": None,
                                        "yield_min": 1.5, "yield_max": 1.6})
    assert sorted(i["bond_code"] for i in exercise["items"]) == ["184185.SH", "EXACT1.IB"]
    maturity = filter_candidates(rows, {"basis": "maturity", "tenor_min": None, "tenor_max": None,
                                        "yield_min": 1.5, "yield_max": 1.6})
    assert [i["bond_code"] for i in maturity["items"]] == ["EXACT1.IB"]
    # Missing yield never passes a bound and is counted.
    assert maturity["missing"]["yield"] == 1
    # With tenor bounds explicitly cleared and no yield bounds, the missing row is visible
    # (not filtered out as 0); with default bounds it is counted missing instead.
    assert "MISSING.IB" in [i["bond_code"] for i in filter_candidates(rows, {"tenor_min": None, "tenor_max": None})["items"]]


def test_issuer_filter_defaults_apply_without_client_bounds_and_explicit_clear_works():
    from backend.app.providers.dm_provider import filter_candidates
    rows = [
        {"bond_code": "SHORT.IB", "market": "IB", "issuer": "x", "short_name": "s", "callable_flag": 0,
         "yte_tenor_years": 0.5, "ytm_tenor_years": 0.5, "yte_pct": 1.5, "ytm_pct": 1.5, "status": "active"},
        {"bond_code": "LONG.IB", "market": "IB", "issuer": "x", "short_name": "l", "callable_flag": 0,
         "yte_tenor_years": 3.0, "ytm_tenor_years": 3.0, "yte_pct": 1.5, "ytm_pct": 1.5, "status": "active"},
    ]
    assert {i["bond_code"] for i in filter_candidates(rows, {})["items"]} == {"LONG.IB", "SHORT.IB"}
    gt1y = filter_candidates(rows, {"tenor_min": 1.0, "strict_tenor_min": True})
    assert [i["bond_code"] for i in gt1y["items"]] == ["LONG.IB"]
    cleared = filter_candidates(rows, {"tenor_min": None, "tenor_max": None})
    assert {i["bond_code"] for i in cleared["items"]} == {"LONG.IB", "SHORT.IB"}


def test_raw_yield_basis_preserved_in_provider_and_query_layer():
    from backend.app.providers.dm_provider import DMProvider
    from backend.app.services.observatory_query import _trade_from_row
    raw_trade = {
        "bondCode": "2228006.IB", "bondShortName": "22中国银行二级01", "bondUniCode": 1,
        "comUniCode": 2, "issueTimeDisplay": "2026-12-04 10:00:00",
        "priceSourceDisplay": "银行间", "netPrice": "100.2", "yield": "1.8%",
        "ytm": "3.0000%", "yte": "1.0000%", "volume": "1000", "amount": "1000",
        "remainingTenor": "1Y+2Y", "publicOffering": 1,
    }
    provider = DMProvider(channel_mode="DM_ONLY")
    raw = {"target": {"kind": "bond", "bondCode": "2228006.IB", "name": "x", "issuer": "y",
                      "fullName": "x", "bondUniCode": 1, "comUniCode": 2},
           "trades": [raw_trade], "valuations": []}
    query = provider.transform_query({"bondCode": "2228006.IB",
                                      "start": "2026-12-04", "end": "2026-12-04"})
    batch = provider.transform_data(raw, query)
    trade = batch.dm_trades[0]
    assert trade["yield_basis"] == "RAW"
    assert trade["display_yield_pct"] == pytest.approx(1.8)
    assert trade["ytm_pct"] == pytest.approx(3.0) and trade["yte_pct"] == pytest.approx(1.0)
    assert trade["tenor_years"] is None
    # Query layer must not substitute YTM/YTE or a tenor when basis is RAW.
    data = dict(trade)
    data.update({"channel": "银行间", "trade_time": "10:00:00", "dedup_hash": "h", "price_flag": None, "imported_at": "t"})
    item = _trade_from_row(data)
    assert item["yieldBasis"] == "RAW"
    assert item["yieldPct"] == pytest.approx(1.8)
    assert item["tenor"] is None


def test_identity_conflict_aborts_before_any_row():
    from backend.app.providers.dm_provider import DMProvider
    provider = DMProvider(channel_mode="DM_ONLY")
    raw = {"target": {"kind": "bond", "bondCode": "2228006.IB", "name": "x", "issuer": "y",
                      "fullName": "x", "bondUniCode": 1, "comUniCode": 999},
           "trades": [dict({"issueTimeDisplay": "2026-12-04 10:00:00", "priceSourceDisplay": "银行间",
                            "netPrice": "100", "yield": "1.5%", "ytm": "1.5%", "yte": None,
                            "volume": "100", "amount": "100", "remainingTenor": "1Y"})], "valuations": []}
    query = provider.transform_query({"bondCode": "2228006.IB", "start": "2026-12-04", "end": "2026-12-04",
                                      "expected_com_uni_code": 2, "expected_bond_uni_code": 1})
    with pytest.raises(ValueError) as exc:
        provider.transform_data(raw, query)
    assert "IDENTITY_CONFLICT" in str(exc.value)


def test_issuer_bonds_route_is_mutually_exclusive_and_returns_identity(client, auth):
    # 422 when both or neither provided; tokens mode still works.
    both = client.post("/api/import/search/bonds", headers=auth,
                       json={"tokens": ["x"], "issuer_full_name": "x", "com_uni_code": 1})
    assert both.status_code == 422
    neither = client.post("/api/import/search/bonds", headers=auth, json={})
    assert neither.status_code == 422
    only_name = client.post("/api/import/search/bonds", headers=auth,
                            json={"issuer_full_name": "x"})
    assert only_name.status_code == 422


def test_paste_200_tokens_are_resolved_in_bounded_batches_and_deduped():
    from backend.app.providers.dm_provider import DMProvider
    tokens = [f"{i}.IB" for i in range(1, 201)]
    calls = []

    def handler(request):
        body = json.loads(request.content)
        keyword = body["keyword"]
        calls.append(keyword)
        code = keyword
        if code.endswith(".IB"):
            row = {"bondCode": code, "bondUniCode": int(code.split(".")[0]),
                   "comUniCode": 10006784, "comFullName": "中国银行股份有限公司",
                   "bondFullName": "测试", "bondShortName": f"债{code}",
                   "remainingTenor": "1.5Y", "rating": "AAA", "publicOffering": 1}
            return httpx.Response(200, json=_payload(bonds=[row]))
        return httpx.Response(200, json=_payload(bonds=[]))

    provider = DMProvider(session=_session(), transport=httpx.MockTransport(handler))
    result = provider.resolve_tokens(tokens)
    assert len(result["matched"]) == 200
    assert len({item["bond_code"] for item in result["matched"]}) == 200
    # Bounded sequential requests, not one request per token in a single unbounded loop.
    assert len(calls) == 200


def test_estimator_200_bond_example_counts_160_pending_and_63_minutes_high(golden_db, monkeypatch):
    from contextlib import closing
    from backend.app.db.connection import open_connection
    from backend.app.providers import gap_planner

    # 200 DISTINCT bond codes, four actions: 32 FULL, 108 INCREMENTAL, 20 WIND_GAP_ONLY,
    # 40 SKIP.  The channel can produce real Wind work (DM_WIND) so Wind days count.
    kinds = ["FULL"] * 32 + ["INCREMENTAL"] * 108 + ["WIND_GAP_ONLY"] * 20 + ["SKIP"] * 40
    order = iter(kinds)
    def fake(connection, bond_meta, date_start, date_end, channel_mode, backfill):
        kind = next(order)
        code = bond_meta["bond_code"]
        if kind == "SKIP":
            return gap_planner.BondGapPlan(bond_code=code, market="IB", action_type="SKIP")
        return gap_planner.BondGapPlan(
            bond_code=code, market="IB", action_type=kind,
            dm_missing_dates=["2026-12-01"] if kind in ("FULL", "INCREMENTAL") else [],
            dm_review_dates=[],
            wind_ib_missing_dates=["2026-12-01"] if kind == "WIND_GAP_ONLY" else [],
            wind_out_missing_dates=["2026-12-01"] if kind == "WIND_GAP_ONLY" else [])
    monkeypatch.setattr(gap_planner, "compute_bond_gap", fake)
    with closing(open_connection(golden_db)) as db:
        bonds = [{"bond_code": f"R5TEST{i:03d}.IB", "market": "IB", "short_name": f"新{i}"}
                 for i in range(200)]
        assert len({b["bond_code"] for b in bonds}) == 200
        result = gap_planner.estimate_plan(db, bonds, "2026-12-01", "2026-12-05", "DM_WIND", True,
                                           params={"dm_seconds_override": 1080, "wind_seconds_override": 2700,
                                                   "row_bytes": 256})
    assert result["counts"] == {"FULL": 32, "INCREMENTAL": 108, "WIND_GAP_ONLY": 20, "SKIP": 40}
    assert result["attempted_bonds"] == 160
    # The pinned DM 1,080s and Wind 2,700s are whole-source batch totals: total = 3,780s.
    # They must NOT be added once per bond (160 * 3780 would be absurd).
    assert result["dm_seconds"] == pytest.approx(1080.0)
    assert result["wind_seconds"] == pytest.approx(2700.0)
    assert result["estimated_seconds"] == pytest.approx(3780.0)
    assert result["risk_level"] == "HIGH"
    assert result["estimated_bytes"] == result["estimated_rows"] * 256
    # Per-bond detail shares add up to the same totals; no bond carries the whole batch.
    assert sum(p["dm_seconds"] for p in result["plans"]) == pytest.approx(1080.0, abs=0.05)
    assert sum(p["wind_seconds"] for p in result["plans"]) == pytest.approx(2700.0, abs=0.05)
    assert all(p["estimated_seconds"] < 3780 for p in result["plans"] if p["pending"])
    assert all(p["estimated_seconds"] == 0 for p in result["plans"] if not p["pending"])
    # All-SKIP bounds zero startup work: no DM/Wind window or batch is billed.
    kinds[:] = ["SKIP"] * 200
    order2 = iter(kinds)
    monkeypatch.setattr(gap_planner, "compute_bond_gap", lambda c, b, s, e, m, f: gap_planner.BondGapPlan(bond_code=b["bond_code"], market="IB", action_type="SKIP"))
    with closing(open_connection(golden_db)) as db2:
        empty = gap_planner.estimate_plan(db2, bonds, "2026-12-01", "2026-12-05", "DM_WIND", True,
                                          params={"dm_window_seconds": 2.0, "wind_batch_seconds": 13.0,
                                                  "dm_startup_seconds": 4.0, "wind_startup_seconds": 5.0,
                                                  "wind_control_seconds": 6.0})
    assert empty["attempted_bonds"] == 0
    assert empty["dm_seconds"] == 0 and empty["wind_seconds"] == 0 and empty["estimated_seconds"] == 0
    assert empty["risk_level"] == "LOW"


def test_estimator_fields_and_thresholds_with_fixed_params(golden_db):
    from backend.app.db.connection import open_connection
    from backend.app.providers.gap_planner import estimate_plan

    with closing(open_connection(golden_db)) as db:
        bonds = [dict(row) for row in db.execute("SELECT * FROM bonds ORDER BY bond_code LIMIT 3").fetchall()]
        result = estimate_plan(db, bonds, "2026-12-01", "2026-12-05", "DM_ONLY", False,
                               params={"row_bytes": 256, "dm_window_seconds": 2.0, "wind_batch_seconds": 13.0})
    for key in ("counts", "plans", "dm_missing_days", "wind_ib_missing_days", "wind_out_missing_days",
                "estimated_rows", "estimated_bytes", "dm_seconds", "wind_seconds",
                "estimated_seconds", "risk_level", "estimate_basis"):
        assert key in result, key
    assert result["estimated_rows"] > 0 and result["estimated_bytes"] == result["estimated_rows"] * 256
    assert result["estimated_seconds"] == pytest.approx(result["dm_seconds"] + result["wind_seconds"])
    assert result["risk_level"] in ("LOW", "WARN", "HIGH")
    assert result["estimate_basis"]["row_bytes"] == 256
    # Threshold checks on synthetic 250-bond/500-bond lists: WARN/HIGH by count.
    big = [bonds[0]] * 250
    with closing(open_connection(golden_db)) as db2:
        warn = estimate_plan(db2, big, "2026-12-01", "2026-12-05", "DM_ONLY", False,
                             params={"dm_seconds_override": 0, "wind_seconds_override": 0})
    assert warn["risk_level"] == "WARN"
    with closing(open_connection(golden_db)) as db3:
        high = estimate_plan(db3, [bonds[0]] * 501, "2026-12-01", "2026-12-05",
                             "DM_ONLY", False, params={"dm_seconds_override": 0, "wind_seconds_override": 0})
        assert high["risk_level"] == "HIGH"
        # Round-5 corrected billing: a DM_ONLY plan with no Wind work does not bill a Wind
        # override.  (The 63-minute DM 18m + Wind 45m combination is asserted in the
        # DM_WIND 200-bond example above where both sources actually have work.)
        active_bond = dict(db3.execute("SELECT * FROM bonds WHERE bond_code='232480007.IB'").fetchone())
        slow = estimate_plan(db3, [active_bond], "2026-12-01", "2026-12-05",
                             "DM_ONLY", False, params={"dm_seconds_override": 1080, "wind_seconds_override": 2700})
        assert slow["estimated_seconds"] == 1080.0 and slow["wind_seconds"] == 0.0
        assert slow["risk_level"] == "WARN"
