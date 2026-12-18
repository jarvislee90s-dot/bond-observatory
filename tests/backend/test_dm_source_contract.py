"""DM source contract tests, built from a live-account recording (2026-12-15).

The fixtures below are *field-for-field copies of real DM responses* with the business
values kept (they are public instrument data: code, short name, issuer, price) and every
session artefact removed. This is the "脱敏原始字段" fixture the plan asks for: the fake
transport replaces only the network, while the real provider, paging, mapping, dedup and
SQLite writes all run.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]

# ---------------------------------------------------------------- recorded payloads
# One search page exactly as DM returns it (trimmed to the buckets the provider reads).
SEARCH_BOND = {
    "bondCode": "2228006.IB",
    "bondUniCode": 1000395297,
    "issueNum": 0,
    "comUniCode": 10006784,
    "comFullName": "中国银行股份有限公司",
    "bondFullName": "中国银行股份有限公司2022年二级资本债券(第一期)",
    "bondShortName": "22中国银行二级01",
    "bondEnglishShortName": None,
    "urbanInvest": 0,
    "publicOffering": 1,
    "remainingTenor": "40D+5.00Y",
    "bondType": 14,
    "rating": "AAA",
    "bondCodeHit": None,
    "bondShortNameHit": "22<em>中国银行</em>二级01",
    "onshoreBondFilterV3DTO": None,
    "flagMap": {},
    "dataSourceType": None,
}
SEARCH_ISSUER = {
    "comUniCode": 10006784,
    "comFullName": "中国银行股份有限公司",
    "comShortName": "中国银行",
    "urbanInvest": 0,
    "businessNature": 1,
    "comFullNameHit": "<em>中国银行</em>股份有限公司",
    "comShortNameHit": "<em>中国银行</em>",
    "dmIndustrySecondCode": 104101,
    "dmIndustrySecondName": "商业银行",
    "dataSourceType": None,
    "companyOperatingStatus": 0,
    "bondIssueStatus": 1,
    "stockAreaType": [1, 4],
    "plateTag": 1,
    "comAttribute": 15,
    "delisted": 0,
}
# A convertible and an offshore bond are out of scope and must be reported, not collected.
SEARCH_CONVERTIBLE = dict(SEARCH_BOND, bondCode="113050.SH", bondUniCode=1000999001,
                          bondShortName="中银转债", bondFullName="中国银行股份有限公司可转换公司债券",
                          comUniCode=10006784)
SEARCH_OFFSHORE = dict(SEARCH_BOND, bondCode="HK0001232443", bondUniCode=2000024582,
                       bondShortName="工商银行迪拜分行 0 12/16/26",
                       bondFullName="工商银行迪拜分行 0 12/16/26", comUniCode=10015994)

TRADE_ROW = {
    "bondCode": "2228006.IB",
    "bondShortName": "22中国银行二级01",
    "bondUniCode": 1000395297,
    "comShortName": "中国银行",
    "comUniCode": 10006784,
    "issueTime": 1770100000000,
    "issueTimeDisplay": "2026-12-04 16:45:46",
    "priceSource": 1,
    "priceSourceDisplay": "银行间",
    "netPrice": "100.2482",
    "yield": "1.4301%",
    "yte": "1.4010%",
    "ytm": "1.4301%",
    "volume": "350000",
    "amount": "35086.87",
    "remainingTenor": "51D+5.00Y",
    "publicOffering": 1,
    "cbNetPrice": None,
    "cbYte": None,
    "cbYtm": None,
    "csNetPrice": None,
    "csYte": None,
    "csYtm": None,
}

VALUATION_ROW = {
    "id": 991122,
    "bondUniCode": 1000395297,
    "valuationDate": "2026-12-04",
    "valuationType": 2,
    "reliabilityType": 1,
    "valuationDataSourceType": 1,
    "valuationYield": "1.4411",
    "valuationNetPrice": "100.2426",
    "remainingTenorYear": "0.1397",
    "fullPrice": "100.2526",
    "accruedInterest": "0.01",
}


def _search_payload(bonds=None, issuers=None):
    return {
        "code": 0,
        "data": {
            "onshoreBondWithScore": {"relevanceScore": {}, "results": bonds if bonds is not None else [SEARCH_BOND]},
            "comInfoWithScore": {"relevanceScore": {}, "results": issuers if issuers is not None else [SEARCH_ISSUER]},
            "internationalBondWithScore": {"relevanceScore": {}, "results": []},
            "moduleInfoWithScore": {"relevanceScore": {}, "results": []},
        },
    }


def _valuation_payload(rows):
    return {
        "code": 0,
        "data": {
            "list": rows, "pageNum": 1, "pageSize": 30, "pages": 1, "total": len(rows),
            "hasNextPage": False,
        },
    }


def _trade_payload(rows):
    return {
        "code": 0,
        "data": {
            "list": rows, "hasNextPage": False, "hasPreviousPage": False,
            "resetPaging": False, "pageSize": 200, "startPageId": "1", "endPageId": "1",
        },
    }


def _transport(handler):
    return httpx.MockTransport(handler)


def _session(**overrides):
    base = {
        "cookies": {"device_id": "unit-device", "sid": "unit-sid"},
        "device_id": "unit-device", "v": "14780", "qIntl": "0",
        "brokerPermissionSet": [1, 2],
    }
    base.update(overrides)
    return base


# ------------------------------------------------------------------- mapping tests


def test_search_keeps_identities_and_reports_out_of_scope_hits():
    from backend.app.providers.dm_provider import DMProvider

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/onshore-search-service/api/search/gathering/with-scored"
        body = json.loads(request.content)
        assert body["pageSize"] == 50
        return httpx.Response(200, json=_search_payload(
            bonds=[SEARCH_BOND, SEARCH_CONVERTIBLE, SEARCH_OFFSHORE],
            issuers=[SEARCH_ISSUER, dict(SEARCH_ISSUER, comUniCode=10001528, comShortName="中国银行(香港)")],
        ))

    provider = DMProvider(session=_session(), transport=_transport(handler))
    result = provider.search("中国银行", limit=50)
    assert [b["bond_code"] for b in result["bonds"]] == ["2228006.IB"]
    assert result["bonds"][0]["issuer"] == "中国银行股份有限公司"
    assert result["bonds"][0]["com_uni_code"] == 10006784
    # <em> highlights never leak into the identity.
    assert "<em>" not in result["bonds"][0]["short_name"]
    reasons = {item["code"] for item in result["unrecognized"]}
    assert reasons == {"113050.SH", "HK0001232443"}
    assert [issuer["short_name"] for issuer in result["issuers"]] == ["中国银行", "中国银行(香港)"]


def test_ambiguous_short_name_needs_a_human_choice():
    from backend.app.providers.dm_provider import DMProvider

    twin = dict(SEARCH_BOND, bondCode="2228007.IB", bondUniCode=1000395298)

    def handler(request):
        return httpx.Response(200, json=_search_payload(bonds=[SEARCH_BOND, twin]))

    provider = DMProvider(session=_session(), transport=_transport(handler))
    result = provider.search("22中国银行二级01")
    assert len(result["bonds"]) == 2
    assert len(result["ambiguous"]) == 1
    assert result["ambiguous"][0]["codes"] == ["2228006.IB", "2228007.IB"]


def test_pasted_tokens_split_into_matched_ambiguous_unrecognized():
    from backend.app.providers.dm_provider import DMProvider

    def handler(request):
        body = json.loads(request.content)
        keyword = body["keyword"]
        if keyword == "2228006.IB":
            return httpx.Response(200, json=_search_payload())
        if keyword == "22中国银行二级01":
            twin = dict(SEARCH_BOND, bondCode="2228007.IB", bondUniCode=1000395298)
            return httpx.Response(200, json=_search_payload(bonds=[SEARCH_BOND, twin]))
        return httpx.Response(200, json=_search_payload(bonds=[], issuers=[]))

    provider = DMProvider(session=_session(), transport=_transport(handler))
    result = provider.resolve_tokens(["2228006.IB", "22中国银行二级01", "999999.IB"])
    assert [b["bond_code"] for b in result["matched"]] == ["2228006.IB"]
    assert result["ambiguous"][0]["input"] == "22中国银行二级01"
    assert result["unrecognized"][0]["input"] == "999999.IB"


def test_transform_maps_live_field_names_units_and_dedup():
    """The mapping is checked against the recorded shapes, not a contrived one."""
    from backend.app.providers.dm_provider import DMProvider

    provider = DMProvider(channel_mode="DM_ONLY")
    raw = {
        "target": {"kind": "bond", "bondCode": "2228006.IB", "name": "22中国银行二级01",
                   "issuer": "中国银行股份有限公司", "fullName": "中国银行股份有限公司2022年二级资本债券(第一期)",
                   "bondUniCode": 1000395297, "comUniCode": 10006784},
        "trades": [dict(TRADE_ROW), dict(TRADE_ROW)],  # same second, same quote -> 2 rows
        "valuations": [dict(VALUATION_ROW), dict(VALUATION_ROW, valuationType=1, reliabilityType=0,
                                                 valuationYield="1.5000", remainingTenorYear="5.1397")],
    }
    query = provider.transform_query({"bondCode": "2228006.IB", "start": "2026-12-04", "end": "2026-12-04",
                                      "issue_size_wan": 300000.0})
    batch = provider.transform_data(raw, query)
    assert batch.bonds[0]["bond_code"] == "2228006.IB"
    # Two identical trades in the same second keep both rows with distinct dedup hashes.
    assert len(batch.dm_trades) == 2
    assert len({row["dedup_hash"] for row in batch.dm_trades}) == 2
    trade = batch.dm_trades[0]
    assert trade["trade_date"] == "2026-12-04" and trade["trade_time"] == "16:45:46"
    assert trade["channel"] == "银行间"
    assert trade["clean_price"] == pytest.approx(100.2482)
    assert trade["ytm_pct"] == pytest.approx(1.4301)          # "1.4301%" -> float
    assert trade["yte_pct"] == pytest.approx(1.4010)
    # volume is face lots x10 encoded; the schema's volume_wan is face amount in 万元.
    assert trade["volume_wan"] == pytest.approx(35000.0)
    # amount (万元 turnover) and the raw volume are retained in source_json, not substituted.
    source = json.loads(trade["source_json"])
    assert source["amount"] == pytest.approx(35086.87)
    assert source["volume"] == "350000"
    # The display basis follows the matching source yield (YTM=1.4301 here).
    assert trade["yield_basis"] == "YTM"
    assert trade["display_yield_pct"] == pytest.approx(1.4301)
    # Two-part tenor: first segment is the exercise/YTE tenor; the sum is the YTM tenor.
    assert trade["tenor_years"] == pytest.approx(5.0 + 51 / 365.25, abs=1e-6)
    assert source["ytm_years"] == pytest.approx(5.0 + 51 / 365.25, abs=1e-6)
    assert source["yte_years"] == pytest.approx(51 / 365.25, abs=1e-6)
    # One valuation row per date; the recommended row supplies price, the option rows merge.
    assert len(batch.dm_valuations) == 1
    valuation = batch.dm_valuations[0]
    assert valuation["trade_date"] == "2026-12-04"
    assert valuation["clean_price"] == pytest.approx(100.2426)
    assert valuation["yte_pct"] == pytest.approx(1.4411)
    assert valuation["ytm_pct"] == pytest.approx(1.5000)
    # Each basis keeps its own remainingTenorYear; the recommended row is the display
    # anchor, so its tenor is 0.1397 and the other basis keeps 5.1397 in source_json.
    assert valuation["tenor_years"] == pytest.approx(0.1397)
    stored = json.loads(valuation["source_json"])
    assert stored["ytm_years"] == pytest.approx(5.1397)
    assert stored["yte_years"] == pytest.approx(0.1397)
    # No private carriers leak into the stored rows.
    assert not any(key.startswith("_") for key in trade)
    # DM_ONLY writes an approximate balance for the observed day.
    assert batch.historical_outstanding
    assert {row["is_approx"] for row in batch.historical_outstanding} == {1}


def test_unfilled_trade_quote_keeps_volume_null():
    """Live DM sends "--" for an unfilled quote; storing 0 would fake a zero-size trade."""
    from backend.app.providers.dm_provider import DMProvider

    unfilled = {**TRADE_ROW, "netPrice": "100.2803", "volume": "--", "amount": "--", "yield": "1.4999%"}
    provider = DMProvider(channel_mode="DM_ONLY")
    raw = {
        "target": {"kind": "bond", "bondCode": "2228006.IB", "name": "22中国银行二级01",
                   "issuer": "中国银行股份有限公司", "fullName": "x",
                   "bondUniCode": 1, "comUniCode": 2},
        "trades": [unfilled],
        "valuations": [],
    }
    query = provider.transform_query({"bondCode": "2228006.IB", "start": "2026-12-04", "end": "2026-12-04"})
    batch = provider.transform_data(raw, query)
    assert batch.dm_trades[0]["volume_wan"] is None
    assert batch.dm_trades[0]["clean_price"] == pytest.approx(100.2803)


def test_exchange_rollup_matches_the_kernel_reconciliation():
    from backend.app.providers.dm_provider import exchange_daily_rows

    def trade(volume, amount, price, channel="上交所"):
        return {"trade_date": "2026-12-04", "clean_price": price, "_channel": channel,
                "_volume": volume, "_amount": amount}

    rows = exchange_daily_rows("240531.SH", [trade("100", "9.8", 98.0), trade("300", "30.6", 102.0)])
    assert len(rows) == 1
    assert rows[0]["face_volume_wan"] == pytest.approx(40.0)
    assert rows[0]["amount_wan"] == pytest.approx(40.4)
    assert rows[0]["avg_clean_price"] == pytest.approx(101.0)
    assert rows[0]["trade_count"] == 2
    # A group whose amount does not reconcile is dropped, never averaged.
    assert exchange_daily_rows("240531.SH", [trade("100", "900", 98.0)]) == []
    # Interbank codes have no exchange aggregate at all.
    assert exchange_daily_rows("2228006.IB", [trade("100", "9.8", 98.0)]) == []


def test_business_probe_reads_real_endpoints(monkeypatch):
    """Settings success must mean a business read worked, not just that cookies exist."""
    from backend.app.providers.dm_provider import DMProvider

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("with-scored"):
            return httpx.Response(200, json=_search_payload())
        if "valuation" in request.url.path:
            return httpx.Response(200, json=_valuation_payload([VALUATION_ROW]))
        return httpx.Response(200, json=_trade_payload([TRADE_ROW]))

    provider = DMProvider(session=_session(), transport=_transport(handler))
    result = provider.business_probe("2228006.IB")
    assert result["ok"] is True
    assert result["target"] == "2228006.IB"
    assert result["valuation_rows"] == 1
    assert any("with-scored" in path for path in calls)
    assert any("valuation" in path for path in calls)


# --------------------------------------------------------------- storage contract


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    monkeypatch.setenv("BOND_OBS_DATA_DIR", str(tmp_path))


def test_session_requires_signature_metadata_not_just_cookies(tmp_path):
    """The prototype stored cookie-only sessions; those must be rejected outright."""
    from backend.app.providers import dm_credentials

    with pytest.raises(ValueError):
        dm_credentials.save_dm_session({"cookies": {"sid": "x"}})
    dm_credentials.save_dm_session(_session())
    loaded = dm_credentials.load_dm_session()
    assert loaded["device_id"] == "unit-device" and loaded["qIntl"] == "0"
    assert loaded["brokerPermissionSet"] == [1, 2]
    # Cookies are never returned by the status summary.
    summary = json.dumps(dm_credentials.get_dm_credential_summary())
    assert "unit-sid" not in summary and "unit-device" not in summary
    dm_credentials.clear_dm_session()
    assert dm_credentials.load_dm_session() is None


def test_credential_file_is_authenticated_and_permission_is_enforced(tmp_path):
    import os

    from backend.app.providers import dm_credentials

    secret = "batch-b-secret-77aa"
    dm_credentials.save_dm_credentials("unit@example.invalid", secret)
    path = tmp_path / "dm_credentials.enc"
    assert secret.encode() not in path.read_bytes()
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600
        assert (tmp_path / "dm.key").stat().st_mode & 0o777 == 0o600
    # Tampering is detected, not decrypted into nonsense.
    sealed = bytearray(path.read_bytes())
    sealed[-6] ^= 0x01
    path.write_bytes(bytes(sealed))
    with pytest.raises(dm_credentials.CredentialError):
        dm_credentials.load_dm_credentials()
    # The summary reports the failure instead of pretending "not configured".
    assert dm_credentials.get_dm_credential_summary()["storage_error"]


def test_legacy_xor_file_is_refused_and_key_removed_when_empty(tmp_path):
    from backend.app.providers import dm_credentials

    dm_credentials.save_dm_credentials("unit@example.invalid", "x")
    (tmp_path / "dm_credentials.enc").write_bytes(b"BOBSEC1" + b"\x00" * 40)
    with pytest.raises(dm_credentials.CredentialError) as info:
        dm_credentials.load_dm_credentials()
    assert "LEGACY" in str(info.value)
    dm_credentials.clear_dm_credentials()
    dm_credentials.clear_dm_session()
    assert not (tmp_path / "dm.key").exists()


# ------------------------------------------------------------- new bond -> SQLite


def _work_db(tmp_path):
    target = tmp_path / "work.sqlite"
    shutil.copy2(ROOT / "backend" / "resources" / "golden_observatory.sqlite", target)
    return target


def test_first_new_bond_from_empty_library_is_committed_with_its_data(tmp_path):
    """Batch B's headline: a bond that is not in the library yet gets master row + data."""
    from backend.app.db.connection import open_connection
    from backend.app.providers.dm_provider import DMProvider
    from backend.app.services import import_engine

    db_path = _work_db(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("with-scored"):
            return httpx.Response(200, json=_search_payload())
        if "valuation" in request.url.path:
            return httpx.Response(200, json=_valuation_payload([VALUATION_ROW]))
        return httpx.Response(200, json=_trade_payload([TRADE_ROW]))

    provider = DMProvider(channel_mode="DM_ONLY", session=_session(), transport=_transport(handler))
    code = "2228006.IB"
    with closing(open_connection(db_path)) as db:
        assert db.execute("SELECT count(*) FROM bonds WHERE bond_code=?", (code,)).fetchone()[0] == 0
        identity = {"bond_code": code, "short_name": "22中国银行二级01",
                    "issuer": "中国银行股份有限公司", "market": "IB", "source": "dm_selection",
                    "com_uni_code": 10006784, "bond_uni_code": 1000395297}
        # The plan is created for a bond that has no bond row: the identity travels in the item.
        plan = import_engine.create_plan(
            db, channel_mode="DM_ONLY", backfill_wind_gaps=False,
            date_start="2026-12-04", date_end="2026-12-04", bonds=[identity],
        )
        item = plan["items"][0]
        assert import_engine.pending_identity(item)["com_uni_code"] == 10006784
        import_engine.start_plan(db, plan["plan_id"])
        batch = provider.fetch({"bondCode": code, "start": "2026-12-04", "end": "2026-12-04"})
        written = import_engine.commit_bond(db, plan["plan_id"], code, batch,
                                            {"source": "dm"},
                                            seed_bonds=[import_engine.pending_identity(item)])
        assert written["bonds"] == 1
        assert written["dm_valuations"] == 1
        assert written["dm_trades"] == 1
        bond = db.execute("SELECT short_name,issuer,market,extra_json FROM bonds WHERE bond_code=?", (code,)).fetchone()
        assert tuple(bond)[:3] == ("22中国银行二级01", "中国银行股份有限公司", "IB")
        assert json.loads(bond["extra_json"])["com_uni_code"] == 10006784
        assert import_engine.finish_plan(db, plan["plan_id"])["status"] == "COMPLETED"
        # Second identical run: nothing new, so the plan's bond is SKIP, not re-collected.
        from backend.app.providers.gap_planner import compute_bond_gap
        row = dict(db.execute("SELECT * FROM bonds WHERE bond_code=?", (code,)).fetchone())
        gap = compute_bond_gap(db, row, "2026-12-04", "2026-12-04", "DM_ONLY", False)
        assert gap.action_type == "SKIP"


def test_failed_first_import_leaves_no_shell_bond(tmp_path):
    """If the transaction aborts, the master row must not survive."""
    from backend.app.db.connection import open_connection
    from backend.app.providers.base import NormalizedBatch
    from backend.app.services import import_engine

    db_path = _work_db(tmp_path)
    code = "2228006.IB"
    with closing(open_connection(db_path)) as db:
        identity = {"bond_code": code, "short_name": "22中国银行二级01", "issuer": "中国银行股份有限公司",
                    "market": "IB", "source": "dm_selection"}
        plan = import_engine.create_plan(db, channel_mode="DM_ONLY", backfill_wind_gaps=False,
                                        date_start="2026-12-04", date_end="2026-12-04", bonds=[identity])
        import_engine.start_plan(db, plan["plan_id"])
        broken = NormalizedBatch(dm_trades=[{"dedup_hash": "x", "bond_code": code}])  # NOT NULL violation
        with pytest.raises(sqlite3.Error):
            import_engine.commit_bond(db, plan["plan_id"], code, broken, {}, seed_bonds=[identity])
        assert db.execute("SELECT count(*) FROM bonds WHERE bond_code=?", (code,)).fetchone()[0] == 0
        item = db.execute("SELECT status FROM import_plan_items WHERE plan_id=?", (plan["plan_id"],)).fetchone()
        assert item[0] == "PENDING"


def test_selection_token_is_signed_expiring_and_rejects_tampering():
    from backend.app.services.selection_token import (
        SelectionTokenError, issue_selection_token, read_selection_token,
    )

    secret = b"unit-secret-0123456789abcdef"
    bonds = [{"bond_code": "2228006.IB", "short_name": "22中国银行二级01",
              "issuer": "中国银行股份有限公司", "market": "IB",
              "com_uni_code": 10006784, "bond_uni_code": 1000395297}]
    token = issue_selection_token(secret, bonds)
    verified = read_selection_token(secret, token)
    assert verified["2228006.IB"]["issuer"] == "中国银行股份有限公司"
    with pytest.raises(SelectionTokenError):
        read_selection_token(b"other-secret-0123456789abcdef", token)
    # Expired tokens are refused even though the signature is valid.
    stale = issue_selection_token(secret, bonds, now=1_000_000)
    with pytest.raises(SelectionTokenError) as info:
        read_selection_token(secret, stale, now=1_000_000 + 3600)
    assert "EXPIRED" in str(info.value)
    with pytest.raises(SelectionTokenError):
        read_selection_token(secret, token[:-4] + "AAAA")
    assert read_selection_token(secret, None) == {}


def test_exchange_multi_channel_priority_and_unique_primary_key():
    """SH publishes at most one reconciled bar per day: 上交所 preferred, else 上固收.

    Both channels reconcile, but dm_exchange_daily PK is (bond_code, trade_date); relying
    on duplicate-key swallowing would make input order decide the bar.
    """
    from backend.app.providers.dm_provider import exchange_daily_rows

    def trade(volume, amount, price, channel):
        return {"trade_date": "2026-11-10", "clean_price": price, "channel": channel,
                "_channel": channel, "_volume": volume, "_amount": amount}

    rows = exchange_daily_rows("254697.SH", [
        trade("100", "10", 100.0, "上固收"),
        trade("100", "9.8", 98.0, "上交所"),
    ])
    assert len(rows) == 1
    assert rows[0]["source_json"] == '{"channel": "上交所"}'
    assert rows[0]["face_volume_wan"] == pytest.approx(10.0)
    assert rows[0]["amount_wan"] == pytest.approx(9.8)
    # If 上交所 fails reconciliation, 上固收 publishes that day instead.
    rows = exchange_daily_rows("254697.SH", [
        trade("100", "900", 100.0, "上交所"),
        trade("100", "10", 100.0, "上固收"),
    ])
    assert len(rows) == 1
    assert rows[0]["source_json"] == '{"channel": "上固收"}'


def test_explicit_suffix_paste_never_matches_other_market():
    from backend.app.providers.dm_provider import DMProvider

    twin_sz = dict(SEARCH_BOND, bondCode="240531.SZ", bondUniCode=1000000001,
                   bondShortName="24建集Y1")
    def handler(request):
        return httpx.Response(200, json=_search_payload(bonds=[twin_sz], issuers=[]))

    provider = DMProvider(session=_session(), transport=_transport(handler))
    result = provider.resolve_tokens(["240531.SH"])
    assert result["matched"] == []
    assert result["ambiguous"] == []
    assert result["unrecognized"][0]["input"] == "240531.SH"


def test_dm_only_does_not_invent_issue_size_when_source_has_none(monkeypatch):
    """The live search payload has no issue size; DM_ONLY must leave balance unknown."""
    from backend.app.providers.dm_provider import DMProvider

    provider = DMProvider(channel_mode="DM_ONLY")
    raw = {
        "target": {"kind": "bond", "bondCode": "2228006.IB", "name": "22中国银行二级01",
                   "issuer": "中国银行股份有限公司", "fullName": "x",
                   "bondUniCode": 1, "comUniCode": 2},
        "trades": [dict(TRADE_ROW)],
        "valuations": [dict(VALUATION_ROW, valuationType=1, reliabilityType=1)],
    }
    query = provider.transform_query({"bondCode": "2228006.IB", "start": "2026-12-04", "end": "2026-12-04"})
    batch = provider.transform_data(raw, query)
    assert batch.historical_outstanding == []
    # A trusted local issuance size is accepted explicitly when supplied by the caller.
    query = provider.transform_query({"bondCode": "2228006.IB", "start": "2026-12-04",
                                      "end": "2026-12-04", "issue_size_wan": 250000.0})
    batch = provider.transform_data(raw, query)
    assert {r["outstanding_wan"] for r in batch.historical_outstanding} == {250000.0}
    assert {r["is_approx"] for r in batch.historical_outstanding} == {1}


def test_dm_yield_basis_follows_display_yield_and_supports_yte():
    from backend.app.providers.dm_provider import DMProvider

    provider = DMProvider(channel_mode="DM_ONLY")
    yte_row = {**TRADE_ROW, "yield": "1.4010%", "ytm": "1.4301%", "yte": "1.4010%"}
    raw = {
        "target": {"kind": "bond", "bondCode": "2228006.IB", "name": "22中国银行二级01",
                   "issuer": "中国银行股份有限公司", "fullName": "x",
                   "bondUniCode": 1, "comUniCode": 2},
        "trades": [yte_row],
        "valuations": [],
    }
    query = provider.transform_query({"bondCode": "2228006.IB",
                                      "start": "2026-12-04", "end": "2026-12-04"})
    batch = provider.transform_data(raw, query)
    trade = batch.dm_trades[0]
    assert trade["yield_basis"] == "YTE"
    assert trade["display_yield_pct"] == pytest.approx(1.4010)
    assert trade["ytm_pct"] == pytest.approx(1.4301)
    assert trade["yte_pct"] == pytest.approx(1.4010)
    assert trade["tenor_years"] == pytest.approx(51 / 365.25, abs=1e-6)


def test_observatory_uses_basis_specific_tenors_for_spread():
    """dm_valuations with separate YTM/YTE tenors must yield both yields with their own tenor."""
    import shutil, tempfile
    from backend.app.db.connection import open_connection
    from backend.app.services.observatory_query import _trade_from_row

    row = {"bond_code": "2228006.IB", "trade_date": "2026-12-04", "trade_time": "16:45:46",
           "channel": "银行间", "clean_price": 100.2, "ytm_pct": 1.43, "yte_pct": 1.40,
           "display_yield_pct": 1.40, "yield_basis": "YTE", "tenor_years": 0.1397,
           "source_json": json.dumps({"ytm_years": 5.1397, "yte_years": 0.1397}),
           "dedup_hash": "h", "price_flag": None, "imported_at": "t"}
    item = _trade_from_row(row)
    bases = {y["yieldBasis"]: y["tenor"] for y in item["yields"]}
    assert bases == {"YTM": 5.1397, "YTE": 0.1397}
    assert item["yieldBasis"] == "YTE"
    assert item["tenor"] == 0.1397
