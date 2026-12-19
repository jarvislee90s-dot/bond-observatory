"""Round 9 selection traceability, enrichment, lifecycle, and result reporting tests (R05-R09)."""
from __future__ import annotations

from contextlib import closing
from pathlib import Path
import shutil
import time

from fastapi.testclient import TestClient

from backend.app.db.connection import open_connection
from backend.app.main import create_app
from backend.app.paths import resolve_resource_path
from backend.app.providers.base import NormalizedBatch
from backend.app.routers import import_routes
from backend.app.services.selection_token import issue_selection_token


def _prep_db(tmp_path: Path, name: str = "r9_sel.sqlite") -> Path:
    dst = tmp_path / name
    shutil.copyfile(resolve_resource_path("golden_observatory.sqlite"), dst)
    return dst


def test_r05_skipped_items_are_not_counted_as_written_bonds(tmp_path):
    """R05: 1 DONE (written) + 3 SKIPPED (not_listed) must report written_bonds=1, skipped_bonds=3, not 4 written."""
    work_db = _prep_db(tmp_path)
    bonds = [
        {"bond_code": "246472.SH", "short_name": "24建发01", "issuer": "建发", "market": "SH",
         "com_uni_code": 1, "bond_uni_code": 11, "issue_date": "2026-12-19", "list_date": "2026-12-21",
         "maturity_date": "2029-12-21", "fundamentals_status": "verified"},
        {"bond_code": "246518.SH", "short_name": "24建发02", "issuer": "建发", "market": "SH",
         "com_uni_code": 1, "bond_uni_code": 12, "issue_date": "2026-12-19", "list_date": "2026-12-21",
         "maturity_date": "2029-12-21", "fundamentals_status": "verified"},
        {"bond_code": "246519.SH", "short_name": "24建发03", "issuer": "建发", "market": "SH",
         "com_uni_code": 1, "bond_uni_code": 13, "issue_date": "2026-12-19", "list_date": "2026-12-21",
         "maturity_date": "2029-12-21", "fundamentals_status": "verified"},
        {"bond_code": "2680027.IB", "short_name": "26首发债02", "issuer": "首开", "market": "IB",
         "com_uni_code": 2, "bond_uni_code": 14, "issue_date": "2026-11-24", "interest_start": "2026-11-25",
         "list_date": "2026-11-25", "maturity_date": "2029-11-25", "fundamentals_status": "verified"},
    ]
    tok = issue_selection_token(import_routes._SELECTION_SECRET, bonds)

    class _FakeDM:
        def fetch(self, query):
            b = NormalizedBatch()
            b.dm_valuations.append({
                "bond_code": query["bondCode"], "trade_date": "2026-11-25", "clean_price": 100.0,
                "ytm_pct": 2.1, "yte_pct": 2.0, "tenor_years": 3.0,
                "tenor_source": "DM", "valuation_source": "DM", "source_json": "{}", "imported_at": "t",
            })
            b.valuation_evidence = {"trades_complete": True, "windows": [{"start": query["start"], "end": query["end"], "complete": True}]}
            return b

        def close(self):
            pass

    app = create_app(db_path=work_db, local_token="tok")
    app.state.import_runner._provider_factory = lambda *_: _FakeDM()
    headers = {"X-Local-Token": "tok"}

    with TestClient(app) as client:
        created = client.post("/api/import/plans", json={
            "bond_codes": [b["bond_code"] for b in bonds],
            "date_start": "2026-11-25", "date_end": "2026-11-25",
            "channel_mode": "DM_ONLY", "selection_tokens": [tok],
        }, headers=headers).json()
        pid = created["plan_id"]
        client.post(f"/api/import/plans/{pid}/start", headers=headers)
        for _ in range(60):
            cur = client.get(f"/api/import/plans/{pid}", headers=headers).json()
            if cur["status"] == "COMPLETED":
                break
            time.sleep(0.05)
        assert cur["status"] == "COMPLETED"
        summary = cur.get("summary") or {}
        assert summary.get("written_bonds") == 1
        assert summary.get("skipped_bonds") == 3
        assert summary.get("failed_bonds") == 0
        result = client.get("/api/import/plans/latest-result", headers=headers)
        assert result.status_code == 200 and result.json()["plan_id"] == pid
        assert [i["skip_reason"] for i in cur["items"] if i["status"] == "SKIPPED"] == ["区间在发行前"] * 3


def test_r07_manual_disambiguation_choice_enriches_selected_bond_only(tmp_path):
    """R07: After manual disambiguation choice, /api/import/enrich enriches only the chosen bond."""
    work_db = _prep_db(tmp_path)
    enriched_calls: list[int] = []

    class _FakeClient:
        def post(self, path, body):
            com_uni = body["comUniCode"]
            enriched_calls.append(com_uni)
            return {
                "total": 1, "pages": 1, "pageNum": 1,
                "list": [{
                    "bondCode": "2680027.IB", "bondShortName": "26首发债02",
                    "comFullName": "北京首都开发股份有限公司", "comUniCode": 1001, "bondUniCode": 2680027,
                    "issueStartDate": "2026-08-14", "interestStartDate": "2026-08-17",
                    "listDate": "2026-08-19", "maturityDate": "2029-08-17",
                    "issueScale": 10.0, "remainingTenor": "3.00Y",
                }],
            }

        def close(self):
            pass

    app = create_app(db_path=work_db, local_token="tok")
    headers = {"X-Local-Token": "tok"}
    from backend.app.providers import dm_provider
    orig_client = dm_provider.DMProvider._client
    dm_provider.DMProvider._client = lambda self, force=False: _FakeClient()
    try:
        chosen = {
            "bond_code": "2680027.IB", "short_name": "26首发债02",
            "issuer": "北京首都开发股份有限公司", "market": "IB",
            "com_uni_code": 1001, "bond_uni_code": 2680027,
        }
        tok = issue_selection_token(import_routes._SELECTION_SECRET, [chosen])
        with TestClient(app) as client:
            res = client.post("/api/import/enrich", json={
                "bonds": [chosen], "selection_tokens": [tok],
            }, headers=headers)
            assert res.status_code == 200
            body = res.json()
            assert body["bonds"][0]["issue_date"] == "2026-08-14"
            assert body["bonds"][0]["interest_start"] == "2026-08-17"
            assert body["bonds"][0]["list_date"] == "2026-08-19"
            assert enriched_calls == [1001]
    finally:
        dm_provider.DMProvider._client = orig_client


def test_r06_five_input_traceability_and_legacy_fallback(tmp_path):
    """R06: input_outcomes persists all 5 inputs; legacy plans without it return input_outcomes_note."""
    work_db = _prep_db(tmp_path)
    bonds = [
        {"bond_code": "246472.SH", "short_name": "24建发01", "issuer": "建发", "market": "SH",
         "com_uni_code": 1, "bond_uni_code": 11, "issue_date": "2026-11-01", "list_date": "2026-11-05",
         "maturity_date": "2029-11-05", "fundamentals_status": "verified"},
        {"bond_code": "2680027.IB", "short_name": "26首发债02", "issuer": "首开", "market": "IB",
         "com_uni_code": 2, "bond_uni_code": 14, "issue_date": "2026-11-24", "interest_start": "2026-11-25",
         "list_date": "2026-11-25", "maturity_date": "2029-11-25", "fundamentals_status": "verified"},
    ]
    tok = issue_selection_token(import_routes._SELECTION_SECRET, bonds)
    outcomes = [
        {"raw_input": "24建发01", "decision": "confirmed", "final_code": "246472.SH", "reason": "精确匹配", "entered_plan": True},
        {"raw_input": "24建发02", "decision": "excluded", "final_code": None, "reason": "人工排除", "entered_plan": False},
        {"raw_input": "24建发01(dup)", "decision": "duplicate", "final_code": "246472.SH", "reason": "与已选券重复去重", "entered_plan": False},
        {"raw_input": "2680027", "decision": "confirmed", "final_code": "2680027.IB", "reason": "歧义人工选定", "entered_plan": True},
        {"raw_input": "BAD_INPUT", "decision": "excluded", "final_code": None, "reason": "未识别已排除", "entered_plan": False},
    ]
    app = create_app(db_path=work_db, local_token="tok")
    headers = {"X-Local-Token": "tok"}
    with TestClient(app) as client:
        invalid = client.post("/api/import/plans", json={
            "bond_codes": ["246472.SH"], "selection_tokens": [tok], "input_outcomes": outcomes,
            "date_start": "2026-11-25", "date_end": "2026-11-25",
        }, headers=headers)
        assert invalid.status_code == 422
        created = client.post("/api/import/plans", json={
            "bond_codes": ["246472.SH", "2680027.IB"],
            "date_start": "2026-11-25", "date_end": "2026-11-25",
            "channel_mode": "DM_ONLY", "selection_tokens": [tok],
            "input_outcomes": outcomes,
        }, headers=headers).json()
        pid = created["plan_id"]
        assert len(created["input_outcomes"]) == 5
        assert created["summary"]["raw_inputs"] == 5
        assert created["summary"]["confirmed_bonds"] == 2
        assert created["summary"]["excluded_inputs"] == 2
        assert created["summary"]["duplicate_inputs"] == 1

        # Legacy plan without input_outcomes_json
        with closing(open_connection(work_db)) as db:
            db.execute("UPDATE import_plans SET input_outcomes_json = NULL WHERE plan_id = ?", (pid,))
            db.commit()
        legacy = client.get(f"/api/import/plans/{pid}", headers=headers).json()
        assert legacy["input_outcomes"] is None
        assert legacy.get("input_outcomes_note") == "旧方案未记录输入去向"


def test_r08_lifecycle_dates_survive_estimate_create_pause_restart(tmp_path):
    """R08: list_date/interest_start persist in checkpoint bond_meta across create and restart."""
    work_db = _prep_db(tmp_path)
    bond = {
        "bond_code": "2680027.IB", "short_name": "26首发债02", "issuer": "首开", "market": "IB",
        "com_uni_code": 2, "bond_uni_code": 14, "issue_date": "2026-11-24",
        "interest_start": "2026-11-25", "list_date": "2026-11-25", "maturity_date": "2029-11-25",
        "fundamentals_status": "verified", "fundamentals_source": "DM",
    }
    tok = issue_selection_token(import_routes._SELECTION_SECRET, [bond])
    with closing(open_connection(work_db)) as db:
        db.execute("INSERT INTO bonds(bond_code, short_name, issuer, market, updated_at) VALUES ('2680027.IB','26首发债02','首开','IB','t')")
        db.commit()
    dm_queries: list[tuple[str, str]] = []

    class _FakeDM:
        def fetch(self, q):
            dm_queries.append((q["start"], q["end"]))
            b = NormalizedBatch()
            b.dm_valuations.append({
                "bond_code": q["bondCode"], "trade_date": "2026-11-25", "clean_price": 100.0,
                "ytm_pct": 2.1, "yte_pct": 2.0, "tenor_years": 3.0,
                "tenor_source": "DM", "valuation_source": "DM", "source_json": "{}", "imported_at": "t",
            })
            b.valuation_evidence = {"trades_complete": True, "windows": [{"start": q["start"], "end": q["end"], "complete": True}]}
            return b
        def close(self): pass

    app1 = create_app(db_path=work_db, local_token="tok")
    headers = {"X-Local-Token": "tok"}
    with TestClient(app1) as c1:
        est = c1.post("/api/import/estimate", json={
            "bond_codes": ["2680027.IB"], "date_start": "2025-12-18", "date_end": "2026-11-25",
            "channel_mode": "DM_ONLY", "selection_tokens": [tok],
        }, headers=headers).json()
        assert est["plans"][0]["target_start"] == "2026-11-24"
        pid = c1.post("/api/import/plans", json={
            "bond_codes": ["2680027.IB"], "date_start": "2025-12-18", "date_end": "2026-11-25",
            "channel_mode": "DM_ONLY", "selection_tokens": [tok],
            "estimate_fingerprint": est["estimate_fingerprint"],
        }, headers=headers).json()["plan_id"]

    # Simulate app restart before execution: bond_meta in checkpoint_json must preserve list_date="2026-11-25"
    app2 = create_app(db_path=work_db, local_token="tok")
    app2.state.import_runner._provider_factory = lambda *_: _FakeDM()
    with TestClient(app2) as c2:
        c2.post(f"/api/import/plans/{pid}/start", headers=headers)
        for _ in range(60):
            cur = c2.get(f"/api/import/plans/{pid}", headers=headers).json()
            if cur["status"] == "COMPLETED":
                break
            time.sleep(0.05)
        assert cur["status"] == "COMPLETED"
        assert dm_queries == [("2026-11-25", "2026-11-25")]


def test_r09_one_succeed_one_fail_isolates_failure_and_preserves_success(tmp_path):
    """R09: Bond A succeeds while Bond B fails; Bond A rows persist, summary reports written=1, failed=1."""
    work_db = _prep_db(tmp_path)
    bonds = [
        {"bond_code": "2680027.IB", "short_name": "26首发债02", "issuer": "首开", "market": "IB",
         "com_uni_code": 2, "bond_uni_code": 14, "issue_date": "2026-11-24", "interest_start": "2026-11-25",
         "list_date": "2026-11-25", "maturity_date": "2029-11-25", "fundamentals_status": "verified"},
        {"bond_code": "2680028.IB", "short_name": "26首发债03", "issuer": "首开", "market": "IB",
         "com_uni_code": 2, "bond_uni_code": 15, "issue_date": "2026-11-24", "interest_start": "2026-11-25",
         "list_date": "2026-11-25", "maturity_date": "2029-11-25", "fundamentals_status": "verified"},
    ]
    tok = issue_selection_token(import_routes._SELECTION_SECRET, bonds)

    class _PartialDM:
        def fetch(self, q):
            if q["bondCode"] == "2680028.IB":
                raise RuntimeError("DM_TIMEOUT_SIMULATED")
            b = NormalizedBatch()
            b.dm_valuations.append({
                "bond_code": q["bondCode"], "trade_date": "2026-11-25", "clean_price": 100.0,
                "ytm_pct": 2.1, "yte_pct": 2.0, "tenor_years": 3.0,
                "tenor_source": "DM", "valuation_source": "DM", "source_json": "{}", "imported_at": "t",
            })
            b.valuation_evidence = {"trades_complete": True, "windows": [{"start": q["start"], "end": q["end"], "complete": True}]}
            return b
        def close(self): pass

    app = create_app(db_path=work_db, local_token="tok")
    app.state.import_runner._provider_factory = lambda *_: _PartialDM()
    headers = {"X-Local-Token": "tok"}
    with TestClient(app) as client:
        pid = client.post("/api/import/plans", json={
            "bond_codes": ["2680027.IB", "2680028.IB"],
            "date_start": "2026-11-25", "date_end": "2026-11-25",
            "channel_mode": "DM_ONLY", "selection_tokens": [tok],
        }, headers=headers).json()["plan_id"]
        client.post(f"/api/import/plans/{pid}/start", headers=headers)
        for _ in range(60):
            cur = client.get(f"/api/import/plans/{pid}", headers=headers).json()
            if cur["status"] in ("COMPLETED", "PAUSED_USER"):
                break
            time.sleep(0.05)
        assert cur["summary"]["written_bonds"] == 1
        assert cur["summary"]["failed_bonds"] == 1
        items = {i["bond_code"]: i for i in cur["items"]}
        assert items["2680027.IB"]["status"] == "DONE"
        assert items["2680028.IB"]["status"] == "FAILED"
        assert items["2680028.IB"]["error_message"]
        with closing(open_connection(work_db)) as db:
            assert db.execute("SELECT 1 FROM bonds WHERE bond_code='2680027.IB'").fetchone() is not None
            assert db.execute("SELECT 1 FROM bonds WHERE bond_code='2680028.IB'").fetchone() is None
