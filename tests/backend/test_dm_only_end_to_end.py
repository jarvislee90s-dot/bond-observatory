"""End-to-end DM_ONLY loop on an isolated copy of the golden database.

The DM network boundary is replaced by a fake source that emits the same shapes the real
kernel produces; everything below it — provider transform, dedup hashing, engine
transactions, plan state machine, HTTP routes — is the real implementation. This is the
"runs without a real account" evidence the plan asks for, and it is explicitly NOT claimed
as a real-DM verification.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
TOKEN = "phase2-test-token-0123456789abcdef"


@pytest.fixture
def work_db(tmp_path):
    """A writable copy; the bundled fixture is never modified."""
    import shutil
    target = tmp_path / "work.sqlite"
    shutil.copy2(ROOT / "backend" / "resources" / "golden_observatory.sqlite", target)
    return target


@pytest.fixture
def api(work_db):
    from backend.app.main import create_app
    app = create_app(db_path=work_db, local_token=TOKEN)
    with TestClient(app) as client:
        yield client


@pytest.fixture
def auth():
    return {"X-Local-Token": TOKEN, "Origin": "http://localhost:5173"}


# --------------------------------------------------------------------- fake DM


def _raw_for(code: str, days: list[str]) -> dict:
    """Shape-compatible stand-in for DMProvider.extract_raw output.

    Field names mirror the live DM contract verified on 2026-12-15:
    trades carry ``issueTimeDisplay``/``priceSourceDisplay``/``netPrice``/``yield``/
    ``volume``/``amount``/``remainingTenor``; valuations carry ``valuationDate``/
    ``valuationType``/``reliabilityType``/``valuationYield``/``valuationNetPrice``/
    ``remainingTenorYear``.
    """
    return {
        "target": {
            "kind": "bond",
            "bondCode": code,
            "name": "26中行二级资本债03BC",
            "issuer": "中国银行股份有限公司",
            "fullName": "测试券",
            "bondUniCode": 1,
            "comUniCode": 2,
        },
        "trades": [
            {
                "id": f"{code}-{day}-1",
                "bondCode": code,
                "bondShortName": "26中行二级资本债03BC",
                "comUniCode": 2,
                "bondUniCode": 1,
                "issueTimeDisplay": f"{day} 10:00:00",
                "priceSourceDisplay": "银行间",
                "netPrice": "100.5",
                "yield": "1.90%",
                "yte": None,
                "remainingTenor": "1.00Y",
                "volume": "50000",
                "amount": "500",
                "publicOffering": 1,
            }
            for day in days
        ],
        "valuations": [
            {
                "id": f"v-{code}-{day}",
                "bondUniCode": 1,
                "valuationDate": day,
                "valuationType": 1,
                "reliabilityType": 1,
                "valuationYield": "1.95",
                "valuationNetPrice": "100.4",
                "remainingTenorYear": "1.0",
            }
            for day in days
        ],
    }


class FakeDMProvider:
    """Mirrors DMProvider's public surface but never touches the network."""

    channel_mode = "DM_ONLY"

    def __init__(self):
        self.calls: list[str] = []

    def fetch(self, params: dict):
        from backend.app.providers.base import NormalizedBatch
        from backend.app.providers.dm_provider import DMProvider

        code = params["bondCode"]
        self.calls.append(code)
        # Reuse the real transform_data so field mapping/dedup/DM_ONLY balance logic is real.
        provider = DMProvider(channel_mode="DM_ONLY")
        query = provider.transform_query({"bondCode": code, "start": params["start"], "end": params["end"],
                                          "issue_size_wan": params.get("issue_size_wan")})
        from datetime import date, timedelta
        days: list[str] = []
        cursor = date.fromisoformat(params["start"])
        while cursor <= date.fromisoformat(params["end"]):
            if cursor.weekday() < 5:
                days.append(cursor.isoformat())
            cursor += timedelta(days=1)
        return provider.transform_data(_raw_for(code, days), query)

    def close(self):
        pass


def _table_counts(db_path: Path) -> dict[str, int]:
    with sqlite3.connect(db_path) as db:
        return {table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                for table in ("bonds", "dm_valuations", "dm_trades", "dm_exchange_daily",
                              "wind_interbank_daily", "historical_outstanding")}


def _runner(api, work_db, provider):
    """Install a runner whose provider factory returns the given stand-in.

    The production loop is unchanged; this is the injection seam the plan specifies
    ("测试把提交函数换成队列"), so the background thread, gap slices, pause boundaries and
    transaction semantics all run for real.
    """
    from backend.app.services.import_runner import ImportRunner

    runner = ImportRunner(work_db, provider_factory=lambda plan, offline: provider,
                          wind_factory=lambda: (_ for _ in ()).throw(AssertionError("DM_ONLY must not build Wind")))
    api.app.state.import_runner = runner
    return runner


def _wait(api, auth, plan_id, expected, timeout=30.0):
    """Poll the plan snapshot until it reaches one of the expected states."""
    import time

    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = api.get(f"/api/import/plans/{plan_id}", headers=auth).json()
        if last["status"] in expected:
            return last
        time.sleep(0.05)
    raise AssertionError(f"plan {plan_id} stayed {last and last['status']} (wanted {expected})")


def test_dm_only_end_to_end_writes_expected_delta(api, auth, work_db):
    """Confirm -> background execution -> verify counts; re-run writes nothing new."""
    fake = FakeDMProvider()
    _runner(api, work_db, fake)

    before = _table_counts(work_db)
    codes = ["232680045.IB"]
    payload = {"bond_codes": codes, "date_start": "2026-12-01", "date_end": "2026-12-05", "channel_mode": "DM_ONLY"}

    estimate = api.post("/api/import/estimate", headers=auth, json=payload).json()
    assert estimate["counts"]["INCREMENTAL"] == 1
    assert estimate["dm_missing_days"] > 0
    # Estimate is pure: it created no plan and wrote nothing.
    assert api.get("/api/import/plans/active", headers=auth).json() is None
    assert _table_counts(work_db) == before

    plan = api.post("/api/import/plans", headers=auth, json=payload).json()
    assert plan["status"] == "DRAFT"
    started = api.post(f"/api/import/plans/{plan['plan_id']}/start", headers=auth).json()
    # Confirming is enough: the executor is dispatched by /start.
    assert started["dispatch"]["accepted"] is True
    finished = _wait(api, auth, plan["plan_id"], {"COMPLETED", "PAUSED_USER"})
    assert finished["status"] == "COMPLETED", finished
    assert finished["items"][0]["status"] == "DONE"

    after = _table_counts(work_db)
    # 2026-12-01..04 are the open IB days in the window; the fake answers each weekday it
    # is asked for, so exactly those four valuations/trades are new.
    assert after["dm_valuations"] == before["dm_valuations"] + 4
    assert after["dm_trades"] == before["dm_trades"] + 4
    # The DM feed carries no trusted issue size for this bond: unknown balance stays unknown.
    assert after["historical_outstanding"] == before["historical_outstanding"]
    with sqlite3.connect(work_db) as db:
        approx = db.execute(
            "SELECT count(*) FROM historical_outstanding WHERE bond_code=? AND is_approx=1 AND source_label='DM发行规模近似'",
            ("232680045.IB",),
        ).fetchone()[0]
    assert approx == 0

    # Idempotence: a second plan over the same window has no DM gap left, so it is SKIP.
    second = api.post("/api/import/plans", headers=auth, json=payload).json()
    assert second["items"][0]["action_type"] == "SKIP"
    api.post(f"/api/import/plans/{second['plan_id']}/start", headers=auth)
    settled_plan = _wait(api, auth, second["plan_id"], {"COMPLETED", "PAUSED_USER"})
    assert settled_plan["status"] == "COMPLETED"
    settled = _table_counts(work_db)
    assert settled == after, "re-import must not add rows"
    # The already-complete bond was never even requested from the provider.
    assert fake.calls == codes[:1]


def test_executor_pauses_on_auth_required_and_resumes_without_losing_bonds(api, auth, work_db):
    from backend.app.providers.dm_cdp import DMAuthRequiredError

    codes = ["232680045.IB", "232480007.IB"]
    payload = {"bond_codes": codes, "date_start": "2026-12-01", "date_end": "2026-12-05", "channel_mode": "DM_ONLY"}
    plan = api.post("/api/import/plans", headers=auth, json=payload).json()

    calls: list[str] = []

    class Pausing(FakeDMProvider):
        def fetch(self, params):
            calls.append(params["bondCode"])
            if len(calls) == 2:
                raise DMAuthRequiredError("CAPTCHA_CHALLENGE", url="https://web.innodealing.com/auth-service/signin")
            return super().fetch(params)

    runner = _runner(api, work_db, Pausing())
    api.post(f"/api/import/plans/{plan['plan_id']}/start", headers=auth)
    paused = _wait(api, auth, plan["plan_id"], {"PAUSED_CAPTCHA", "PAUSED_USER"})
    assert paused["status"] == "PAUSED_CAPTCHA"
    ordered = sorted(codes)
    items = {item["bond_code"]: item["status"] for item in paused["items"]}
    # The first bond committed; the second stayed pending (never half-written).
    assert calls == ordered[:2] or calls == [ordered[0]]
    assert items[ordered[0]] == "DONE"
    assert items[ordered[1]] == "PENDING"

    # A new session: resume dispatches the same executor, which only runs pending items.
    runner._provider_factory = lambda plan, offline: FakeDMProvider()
    api.post(f"/api/import/plans/{plan['plan_id']}/resume", headers=auth).raise_for_status()
    resumed = _wait(api, auth, plan["plan_id"], {"COMPLETED", "PAUSED_USER"})
    assert resumed["status"] == "COMPLETED"
    assert {item["bond_code"]: item["status"] for item in resumed["items"]} == {
        ordered[0]: "DONE", ordered[1]: "DONE"}


def test_failed_bond_can_be_retried_alone(api, auth, work_db):
    codes = ["232680045.IB", "232480007.IB"]
    payload = {"bond_codes": codes, "date_start": "2026-12-01", "date_end": "2026-12-05", "channel_mode": "DM_ONLY"}
    plan = api.post("/api/import/plans", headers=auth, json=payload).json()

    state = {"fail_first": True}

    class Flaky(FakeDMProvider):
        def fetch(self, params):
            if params["bondCode"] == codes[1] and state["fail_first"]:
                state["fail_first"] = False
                raise RuntimeError("temporary API error")
            return super().fetch(params)

    _runner(api, work_db, Flaky())
    api.post(f"/api/import/plans/{plan['plan_id']}/start", headers=auth)
    first = _wait(api, auth, plan["plan_id"], {"COMPLETED", "PAUSED_USER"})
    # One failure keeps the plan in PAUSED_USER (lock held), not COMPLETED.
    assert first["status"] == "PAUSED_USER"
    assert first["failed_bonds"] == 1

    retried = api.post(f"/api/import/plans/{plan['plan_id']}/retry-failed", headers=auth).json()
    assert retried["retried"] == 1
    assert retried["dispatch"]["accepted"] is True
    second = _wait(api, auth, plan["plan_id"], {"COMPLETED", "PAUSED_USER"})
    assert second["status"] == "COMPLETED"
    # Only the failed bond ran again; the DONE one was not touched.
    assert {item["bond_code"]: item["status"] for item in second["items"]} == {
        codes[0]: "DONE", codes[1]: "DONE"}


def test_dm_only_uses_trusted_local_issue_size_for_approximate_balance(api, auth, work_db):
    """When the local master carries a trusted issuance size, DM_ONLY produces an approx row."""
    import sqlite3
    fake = FakeDMProvider()
    _runner(api, work_db, fake)
    with sqlite3.connect(work_db) as db:
        db.execute("UPDATE bonds SET issue_size_wan=12345.0 WHERE bond_code='232680045.IB'")
        db.commit()
    payload = {"bond_codes": ["232680045.IB"], "date_start": "2026-12-01", "date_end": "2026-12-05",
               "channel_mode": "DM_ONLY"}
    plan = api.post("/api/import/plans", headers=auth, json=payload).json()
    api.post(f"/api/import/plans/{plan['plan_id']}/start", headers=auth)
    finished = _wait(api, auth, plan["plan_id"], {"COMPLETED", "PAUSED_USER"})
    assert finished["status"] == "COMPLETED"
    with sqlite3.connect(work_db) as db:
        rows = db.execute(
            "SELECT trade_date,outstanding_wan,is_approx,source_label FROM historical_outstanding "
            "WHERE bond_code='232680045.IB' AND trade_date BETWEEN '2026-12-01' AND '2026-12-05' "
            "ORDER BY trade_date").fetchall()
    assert rows == [("2026-12-01", 12345.0, 1, "DM发行规模近似"),
                    ("2026-12-02", 12345.0, 1, "DM发行规模近似"),
                    ("2026-12-03", 12345.0, 1, "DM发行规模近似"),
                    ("2026-12-04", 12345.0, 1, "DM发行规模近似")]
