"""Phase-2 import and settings routes.

Scope: preflight estimate, plan lifecycle (single-active), per-bond execution driven by a
provider, pause/resume/retry/abandon, and DM/Wind connection status. Nothing here starts a
collection unless the user explicitly confirms a plan.

No credential value is ever returned or logged; the settings endpoints expose status only.

New in the 2026-12-15 revision (batch B):
  * ``POST /api/import/search/issuers`` and ``/search/bonds`` resolve real DM identities;
  * a confirmed new bond carries a server-signed ``selection_token`` that estimate/create
    accept, so an unverified code can never be collected and no second DM round-trip is
    needed to persist its identity;
  * ``POST /api/settings/dm/test`` proves authorization with a real business read;
  * ``POST /api/settings/dm/auth-browser`` + ``/auth-browser/complete`` own the visible
    hand-off lifecycle (start, poll, collect, timeout) instead of leaving an orphan window.
"""
from __future__ import annotations

import json
import secrets
import threading
from pathlib import Path
import time
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlite3 import Connection

from backend.app.dependencies import database
from backend.app.providers import dm_credentials
from backend.app.providers.gap_planner import estimate_plan
from backend.app.providers.base import ProviderRegistry
from backend.app.providers.chinabond_provider import ChinaBondProvider
from backend.app.providers.dm_cdp import DMAuthRequiredError, DMCDPSessionManager
from backend.app.providers.dm_provider import DMProvider
from backend.app.providers.wind_provider import WindProvider, WindUnavailableError
from backend.app.services import import_engine
from backend.app.services import curve_sync, wind_template_importer
from backend.app.services.error_text import safe_error
from backend.app.services.selection_token import (
    SelectionTokenError, issue_selection_token, read_selection_token,
)


router = APIRouter(prefix="/api/import")
settings_router = APIRouter(prefix="/api/settings")


def _offline_provider_enabled() -> bool:
    """True only for the non-packaged test fake source.

    Used by automated E2E runs that must not touch a real DM account.  A frozen/packaged
    build refuses the switch outright instead of honouring it.
    """
    from backend.app.services import runtime_guard
    if runtime_guard.offline_source_forbidden():
        raise HTTPException(403, {"code": "OFFLINE_SOURCE_FORBIDDEN_IN_RELEASE",
                                  "message": "正式安装包禁止启用测试假源"})
    return runtime_guard.offline_source_enabled()



def _require_execution_owner(request: Request) -> None:
    """Only the instance that owns execution may mutate plan state.

    A second desktop instance opening the same work database must not pause, resume,
    retry or abandon a plan owned by the live first instance; it reports a conflict so
    the owner's run continues untouched.  An owner in the middle of a shutdown handoff
    is also refused: no mutation may assume execution will continue in this process.
    """
    if getattr(request.app.state, "executor_owner", True) is False:
        raise HTTPException(409, {
            "code": "ANOTHER_INSTANCE_ACTIVE",
            "message": "另一应用实例正在执行任务，本实例无权修改其方案状态",
        })
    db_path = getattr(request.app.state, "db_path", None)
    if db_path is not None:
        from backend.app.services import executor_guard
        if executor_guard.is_exiting(db_path):
            raise HTTPException(409, {
                "code": "EXITING",
                "message": "当前实例正在退出，不能修改执行中的方案",
            })


def _dispatch_plan(request: Request, connection: Connection, plan_id: str, previous_status: str) -> dict:
    """Dispatch through the single runner and compensate any refusal.

    If dispatch is not accepted the plan must remain findable and resumable: a plan that
    was just moved to RUNNING (from DRAFT or PAUSED) is returned to PAUSED_USER so the UI
    can retry; an ABANDONED/COMPLETED state is never touched.
    """
    runner = getattr(request.app.state, "import_runner", None)
    if runner is None:
        try:
            import_engine.pause_plan(connection, plan_id, "PAUSED_USER")
        except import_engine.PlanStateError:
            pass
        raise HTTPException(503, "后台执行器未初始化，请重启应用后继续")
    dispatch = runner.dispatch(plan_id)
    if dispatch.get("accepted"):
        return dispatch
    reason = dispatch.get("reason")
    if reason in ("ALWAYS_RUNNING", "ALREADY_RUNNING"):
        # Same plan already running in this process: it is genuinely running.
        return dispatch
    try:
        if reason == "DISPATCH_FAILED":
            import_engine.pause_plan(connection, plan_id, "PAUSED_USER")
            raise HTTPException(503, "后台执行器启动失败，请重试")
        if reason == "EXITING":
            # The previous worker is winding down and will run no further bond: park the
            # plan so the user can resume once the handoff completes; never leave RUNNING
            # without an executor.
            import_engine.pause_plan(connection, plan_id, "PAUSED_USER")
            return {"accepted": False, "reason": "EXITING", "plan_id": plan_id,
                    "message": "上一次执行正在退出，请稍后重试续跑"}
        if reason == "ANOTHER_PLAN_RUNNING":
            import_engine.pause_plan(connection, plan_id, "PAUSED_USER")
            raise HTTPException(409, {
                "code": dispatch.get("detail") or "ANOTHER_PLAN_RUNNING",
                "message": "另一实例或方案仍在执行",
                "plan_id": dispatch.get("running_plan_id"),
            })
    except import_engine.PlanStateError:
        # Terminal plan: do not rewrite it; report the conflict as-is.
        raise HTTPException(409, {"code": "PLAN_NOT_RUNNABLE", "message": "方案状态已变化"})
    return dispatch


class OfflineDMProvider:
    """Deterministic stand-in: real provider transform, fabricated network payload."""

    channel_mode = "DM_ONLY"

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def enrich_bonds(self, bonds: list[dict]) -> list[dict]:
        # Two frozen local examples lack lifecycle fields. Supply synthetic dates
        # only in the explicit offline provider, without contacting the network.
        return [{**bond, "issue_date": bond.get("issue_date") or "2026-01-01",
                 "fundamentals_status": "verified", "fundamentals_source": "offline"}
                for bond in bonds]

    def fetch(self, params: dict):
        from datetime import date, timedelta

        from backend.app.providers.dm_provider import DMProvider

        code = params["bondCode"]
        # Every weekday in the requested window: the runner asks for contiguous gap
        # ranges, and a fake that answered only the endpoints would leave the middle days
        # permanently missing (and the next plan would never be SKIP).
        days: list[str] = []
        cursor = date.fromisoformat(params["start"])
        while cursor <= date.fromisoformat(params["end"]):
            if cursor.weekday() < 5:
                days.append(cursor.isoformat())
            cursor += timedelta(days=1)
        raw = {
            "target": {"kind": "bond", "bondCode": code, "name": f"离线样本 {code}",
                       "issuer": "离线测试发行人", "fullName": "离线测试券",
                       "bondUniCode": 1, "comUniCode": 2,
                       "issueSizeWan": params.get("issue_size_wan")},
            "trades": [{"id": f"{code}-{day}-1", "issueTimeDisplay": f"{day} 10:00:00",
                        "priceSourceDisplay": "银行间", "netPrice": "100.5", "yield": "1.9%",
                        "yte": None, "remainingTenor": "1.0Y", "volume": "500",
                        "amount": "500"} for day in days],
            "valuations": [
                entry
                for day in days
                for entry in (
                    {"id": f"v-{code}-{day}-1", "valuationDate": day,
                     "valuationType": 1, "reliabilityType": 1,
                     "valuationYield": "1.95", "valuationNetPrice": "100.4",
                     "remainingTenorYear": "1.0"},
                    {"id": f"v-{code}-{day}-2", "valuationDate": day,
                     "valuationType": 2, "reliabilityType": 1,
                     "valuationYield": "1.85", "valuationNetPrice": "100.4",
                     "remainingTenorYear": "0.8"},
                )
            ],
        }
        provider = DMProvider(channel_mode="DM_ONLY")
        query = provider.transform_query({"bondCode": code, "start": params["start"], "end": params["end"]})
        return provider.transform_data(raw, query)

    def close(self):
        pass


class BondsPayload(BaseModel):
    bond_codes: list[str] = Field(min_length=1, max_length=5000)


class EstimatePayload(BaseModel):
    bond_codes: list[str] = Field(min_length=1, max_length=5000)
    date_start: str
    date_end: str
    channel_mode: Literal["DM_WIND", "DM_ONLY"] = "DM_ONLY"
    backfill_wind_gaps: bool = False
    selection_token: str | None = Field(default=None, max_length=500000)
    selection_tokens: list[str] = Field(default_factory=list, max_length=200)
    estimate_fingerprint: str | None = Field(default=None, max_length=128)


class CreatePayload(EstimatePayload):
    input_outcomes: list[dict] | None = Field(default=None, max_length=5000)


class SearchPayload(BaseModel):
    keyword: str = Field(min_length=1, max_length=200)
    limit: int = Field(default=50, ge=1, le=200)


class PastePayload(BaseModel):
    tokens: list[str] = Field(default_factory=list, max_length=200)
    issuer_full_name: str | None = Field(default=None, max_length=200)
    com_uni_code: int | None = None
    filters: dict | None = None
    node_date: str | None = None
    stats_days: int | None = Field(default=None, ge=1, le=250)
    refresh: bool = False


class CredentialsPayload(BaseModel):
    username: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=400)


def _session_fingerprint() -> str | None:
    """Stable digest of the current saved session; any credential/session change clears it."""
    import hashlib, json as _json
    from backend.app.providers import dm_credentials
    try:
        session = dm_credentials.load_dm_session()
    except Exception:
        session = None
    if not session:
        return None
    raw = _json.dumps(session, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


# The selection token's signing secret is per-process: a restart invalidates outstanding
# confirmations, which is the intended lifetime (a human is looking at the screen).
_SELECTION_SECRET = secrets.token_bytes(32)


def _bonds(connection: Connection, codes: list[str]) -> list[dict]:
    rows = []
    for code in dict.fromkeys(codes):
        found = connection.execute("SELECT * FROM bonds WHERE bond_code=?", (code,)).fetchone()
        if found is None:
            raise HTTPException(400, f"unknown bond: {code}")
        rows.append(dict(found))
    return rows


def _resolve_bonds(connection: Connection, payload: EstimatePayload) -> list[dict]:
    """Local rows plus human-confirmed new identities from the selection token.

    Rules (revision §0.3):
      * a code already in ``bonds`` needs no token;
      * a code not in ``bonds`` must appear in a valid token, otherwise the request is
        rejected as unverified — this is what stops a typo from creating an empty bond;
      * the token's identity is authoritative for the first insert, so create does not
        query DM again.
    """
    verified: dict[str, dict] = {}
    try:
        for token in [payload.selection_token, *payload.selection_tokens]:
            if not token:
                continue
            for code, identity in read_selection_token(_SELECTION_SECRET, token).items():
                existing_id = verified.get(code)
                if existing_id is not None:
                    for id_key, conflict_code, msg in (
                        ("com_uni_code", "IDENTITY_CONFLICT_COM_UNI_CODE", f"{code} 多批选券的发行人唯一编号冲突"),
                        ("bond_uni_code", "IDENTITY_CONFLICT_BOND_UNI_CODE", f"{code} 多批选券的债券唯一编号冲突"),
                    ):
                        if (existing_id.get(id_key) is not None and identity.get(id_key) is not None
                                and str(existing_id[id_key]) != str(identity[id_key])):
                            raise HTTPException(409, {"code": conflict_code, "message": msg})
                    continue
                verified[code] = identity
    except SelectionTokenError as exc:
        raise HTTPException(400, str(exc)) from exc
    rows: list[dict] = []
    unverified: list[str] = []
    for code in dict.fromkeys(payload.bond_codes):
        found = connection.execute("SELECT * FROM bonds WHERE bond_code=?", (code,)).fetchone()
        identity = verified.get(code)
        if found is not None:
            record = dict(found)
            extra = {}
            if record.get("extra_json"):
                try:
                    extra = json.loads(record["extra_json"]) or {}
                except (TypeError, ValueError):
                    extra = {}
            if identity is not None:
                local_com = record.get("com_uni_code") or extra.get("com_uni_code")
                local_bond = record.get("bond_uni_code") or extra.get("bond_uni_code")
                if local_com is not None and identity.get("com_uni_code") is not None and str(local_com) != str(identity["com_uni_code"]):
                    raise HTTPException(409, {"code": "IDENTITY_CONFLICT_COM_UNI_CODE",
                                              "message": f"{code} 发行人唯一编号与本地记录冲突"})
                if local_bond is not None and identity.get("bond_uni_code") is not None and str(local_bond) != str(identity["bond_uni_code"]):
                    raise HTTPException(409, {"code": "IDENTITY_CONFLICT_BOND_UNI_CODE",
                                              "message": f"{code} 债券唯一编号与本地记录冲突"})
                record["expected_com_uni_code"] = identity.get("com_uni_code")
                record["expected_bond_uni_code"] = identity.get("bond_uni_code")
                for key in ("issue_date", "interest_start", "list_date", "maturity_date",
                            "first_exercise_date", "issue_size_wan", "issue_tenor",
                            "fundamentals_status", "fundamentals_source"):
                    if not record.get(key) and identity.get(key) is not None:
                        record[key] = identity[key]
            else:
                if extra.get("com_uni_code") is not None:
                    record["expected_com_uni_code"] = extra["com_uni_code"]
                if extra.get("bond_uni_code") is not None:
                    record["expected_bond_uni_code"] = extra["bond_uni_code"]
            if not any(record.get(k) for k in ("issue_date", "interest_start", "list_date")) and not extra.get("list_date"):
                has_local_rows = connection.execute(
                    "SELECT 1 FROM dm_valuations WHERE bond_code=? LIMIT 1", (code,)
                ).fetchone() is not None
                if not has_local_rows and identity is not None and identity.get("fundamentals_status") == "pending":
                    record["fundamentals_status"] = "pending"
            rows.append(record)
            continue
        if identity is None:
            unverified.append(code)
            continue
        has_life_start = any(identity.get(k) for k in ("issue_date", "interest_start", "list_date"))
        fundamentals_status = identity.get("fundamentals_status") or ("verified" if has_life_start else "pending")
        rows.append({
            "bond_code": code,
            "short_name": identity.get("short_name") or code,
            "issuer": identity.get("issuer") or "",
            "market": identity.get("market") or code.rsplit(".", 1)[-1],
            "issue_date": identity.get("issue_date"),
            "interest_start": identity.get("interest_start"),
            "maturity_date": identity.get("maturity_date"),
            "first_exercise_date": identity.get("first_exercise_date"),
            "issue_size_wan": identity.get("issue_size_wan"),
            "remaining_tenor": identity.get("remaining_tenor"),
            "callable_flag": identity.get("callable_flag"),
            "perpetual_flag": identity.get("perpetual_flag"),
            "list_date": identity.get("list_date"),
            "issue_tenor": identity.get("issue_tenor"),
            "fundamentals_status": fundamentals_status,
            "fundamentals_source": identity.get("fundamentals_source"),
            "source": "dm_selection",
            "com_uni_code": identity.get("com_uni_code"),
            "bond_uni_code": identity.get("bond_uni_code"),
        })
    if unverified:
        raise HTTPException(
            400,
            {"code": "UNVERIFIED_NEW_BONDS",
             "message": "以下债券尚未在本地库中，也未经过搜索确认",
             "bond_codes": unverified},
        )
    return rows




class PruneTokenPayload(BaseModel):
    selection_tokens: list[str] = Field(default_factory=list, max_length=200)
    selection_token: str | None = Field(default=None, max_length=500000)
    bond_codes: list[str] = Field(min_length=1, max_length=5000)


@router.post("/selection-token/prune")
def prune_selection_token(payload: PruneTokenPayload):
    """Re-issue confirmation proofs containing only the still-selected new bonds."""
    verified: dict[str, dict] = {}
    try:
        for token in [payload.selection_token, *payload.selection_tokens]:
            if not token:
                continue
            for code, identity in read_selection_token(_SELECTION_SECRET, token).items():
                existing_id = verified.get(code)
                if existing_id is not None:
                    for id_key, conflict_code, msg in (
                        ("com_uni_code", "IDENTITY_CONFLICT_COM_UNI_CODE", f"{code} 多批选券的发行人唯一编号冲突"),
                        ("bond_uni_code", "IDENTITY_CONFLICT_BOND_UNI_CODE", f"{code} 多批选券的债券唯一编号冲突"),
                    ):
                        if (existing_id.get(id_key) is not None and identity.get(id_key) is not None
                                and str(existing_id[id_key]) != str(identity[id_key])):
                            raise HTTPException(409, {"code": conflict_code, "message": msg})
                    continue
                verified[code] = identity
    except SelectionTokenError as exc:
        raise HTTPException(400, str(exc)) from exc
    kept = [verified[code] for code in dict.fromkeys(payload.bond_codes) if code in verified]
    return {"selection_token": issue_selection_token(_SELECTION_SECRET, kept), "kept": len(kept)}


class EnrichPayload(BaseModel):
    bonds: list[dict] = Field(min_length=1, max_length=500)
    selection_tokens: list[str] = Field(default_factory=list, max_length=200)
    selection_token: str | None = Field(default=None, max_length=500000)


@router.post("/enrich")
def enrich_selected_bonds(payload: EnrichPayload, connection: Connection = Depends(database)):
    """Enrich confirmed/disambiguated bonds with verified DM fundamentals before estimate."""
    verified: dict[str, dict] = {}
    try:
        for token in [payload.selection_token, *payload.selection_tokens]:
            if not token:
                continue
            for code, identity in read_selection_token(_SELECTION_SECRET, token).items():
                existing_id = verified.get(code)
                if existing_id is not None:
                    for id_key, conflict_code, msg in (
                        ("com_uni_code", "IDENTITY_CONFLICT_COM_UNI_CODE", f"{code} 多批选券的发行人唯一编号冲突"),
                        ("bond_uni_code", "IDENTITY_CONFLICT_BOND_UNI_CODE", f"{code} 多批选券的债券唯一编号冲突"),
                    ):
                        if (existing_id.get(id_key) is not None and identity.get(id_key) is not None
                                and str(existing_id[id_key]) != str(identity[id_key])):
                            raise HTTPException(409, {"code": conflict_code, "message": msg})
                    continue
                verified[code] = identity
    except SelectionTokenError as exc:
        raise HTTPException(400, str(exc)) from exc

    to_enrich: list[dict] = []
    for bond in payload.bonds:
        code = str(bond.get("bond_code") or "").strip()
        if not code:
            raise HTTPException(400, "bond_code is required")
        identity = verified.get(code)
        if identity is None:
            local = connection.execute("SELECT * FROM bonds WHERE bond_code=?", (code,)).fetchone()
            if local is None:
                raise HTTPException(400, {"code": "UNVERIFIED_NEW_BONDS", "message": f"{code} 未经确认", "bond_codes": [code]})
            record = dict(local)
            try:
                extra = json.loads(record.get("extra_json") or "{}")
            except (TypeError, ValueError):
                extra = {}
            if isinstance(extra, dict):
                for key in ("com_uni_code", "bond_uni_code", "list_date"):
                    if extra.get(key) is not None:
                        record[key] = extra[key]
            to_enrich.append(record)
        else:
            # Dates and issuer identifiers must come from verified sources, never the UI.
            to_enrich.append(dict(identity))

    provider = OfflineDMProvider() if _offline_provider_enabled() else DMProvider()
    try:
        enriched = provider.enrich_bonds(to_enrich)
    finally:
        provider.close()
    new_token = issue_selection_token(_SELECTION_SECRET, enriched)
    return {"bonds": enriched, "selection_token": new_token}


# ------------------------------------------------------------------ discovery

def _local_bond_context(connection: Connection, codes: list[str],
                        node_date: str | None = None) -> tuple[dict, dict, dict, dict]:
    """Bounded local context for the surviving candidate codes only.

    All statements are parameterized by the candidate codes (chunked at 500); there is no
    ``SELECT * FROM bonds`` and no scan of unrelated valuation history.  Volume/trade
    days come from one shared statistics window ending on the node date; missing data
    stays ``None`` (never 0).
    """
    from backend.app.services.issuer_context import resolve_local_context
    context = resolve_local_context(connection, codes, node_date=node_date)
    return context["local"], context["valuations"], context["coverage"], context["window"]


@router.post("/search/issuers")
def search_issuers(payload: SearchPayload):
    """Real DM issuer/search lookup. Read-only; the UI confirms before anything is planned."""
    if _offline_provider_enabled():
        raise HTTPException(409, "离线测试源不支持真实搜索")
    provider = DMProvider(session=None)
    try:
        result = provider.search_issuers_only(payload.keyword, limit=payload.limit)
    except DMAuthRequiredError as exc:
        raise HTTPException(401, {"code": exc.reason, "message": "DM 会话不可用，请先在设置页测试连接"}) from exc
    except Exception as exc:
        raise HTTPException(502, {"code": safe_error(exc), "message": "DM 检索失败，请稍后重试"}) from exc
    return result


@router.post("/search/bonds")
def search_bonds(payload: PastePayload, connection: Connection = Depends(database)):
    """Resolve a pasted list OR read one confirmed issuer's formal bond detail.

    ``{issuer_full_name, com_uni_code}`` and ``{tokens}`` are mutually exclusive per the
    D1 contract.  The issuer path reads DM「流通中债券 → 债券明细」: source static filters
    first, then local coverage/observations joined only for surviving candidate codes, then
    server-side filtering/sorting/pagination.  The returned ``selection_token`` carries the
    verified identities of the current candidate page.
    """
    if _offline_provider_enabled():
        raise HTTPException(409, "离线测试源不支持真实搜索")
    has_issuer = bool(payload.issuer_full_name) or payload.com_uni_code is not None
    has_tokens = bool(payload.tokens)
    if has_issuer and has_tokens:
        raise HTTPException(422, "issuer_full_name/com_uni_code 与 tokens 只能二选一")
    if not has_issuer and not has_tokens:
        raise HTTPException(422, "需要提供 tokens 或 issuer_full_name + com_uni_code")
    if has_issuer and (not payload.issuer_full_name or payload.com_uni_code is None):
        raise HTTPException(422, "issuer_full_name 与 com_uni_code 必须同时提供")
    provider = DMProvider(session=None)
    try:
        if has_issuer:
            result = _issuer_detail_with_local(provider, payload, connection)
            confirming = result.get("matched") or []
            return {**result, "issuer_confirmed": {
                "full_name": result["issuer_full_name"], "com_uni_code": result["com_uni_code"]},
                "selection_token": issue_selection_token(_SELECTION_SECRET, confirming)}
        result = provider.resolve_tokens(payload.tokens)
    except DMAuthRequiredError as exc:
        raise HTTPException(401, {"code": exc.reason, "message": "DM 会话不可用，请先在设置页测试连接"}) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, {"code": safe_error(exc), "message": "DM 解析失败，请稍后重试"}) from exc
    confirming = [*result["matched"], *(c for group in result["ambiguous"] for c in group["candidates"])]
    return {**result, "selection_token": issue_selection_token(_SELECTION_SECRET, confirming)}


def _issuer_detail_with_local(provider, payload: PastePayload, connection: Connection) -> dict:
    """Formal detail -> static source filter -> local filter facts -> page display facts.

    1. Read the formal circulation-detail snapshot (cached per issuer/date; refresh flag
       forces a fresh read) and apply source-field filters during the read.
    2. For the static survivors only, batch-join the local facts the filters actually need
       (statistics-window volume/trade days and as-of valuation date).  These are two
       set-based queries per 500 candidates regardless of library size.
    3. Apply the full filter/sort/page selection in memory.
    4. Only then fetch display-only local context (master fields, latest valuation values,
       coverage range) for the current page's codes.
    """
    from backend.app.providers.dm_provider import filter_candidates
    from backend.app.services.issuer_context import resolve_local_context, stats_window

    filters = dict(payload.filters or {})
    if payload.refresh:
        filters["refresh"] = True
    if payload.node_date:
        filters["node_date"] = payload.node_date
    if payload.stats_days:
        filters["stats_days"] = payload.stats_days
    source_only = provider.search_issuer_bonds(
        payload.issuer_full_name.strip(), payload.com_uni_code,
        filters={**filters, "__static_only__": True},
    )
    survivors = source_only.get("items") or []
    codes = [item["bond_code"] for item in survivors]
    node_date = filters.get("node_date")
    stats_days = int(filters.get("stats_days") or 20)
    context = resolve_local_context(connection, codes, node_date=node_date, stats_days=stats_days)
    local, valuations, coverage, window = (
        context["local"], context["valuations"], context["coverage"], context["window"]
    )
    # Filter-fact join for all static survivors (volume/days and as-of valuation date).
    merged = []
    for item in survivors:
        code = item["bond_code"]
        local_row = local.get(code) or {}
        valuation = valuations.get(code) or {}
        merged.append({
            **item,
            "volume_wan": local_row.get("volume_wan"),
            "trade_days": local_row.get("trade_days"),
            "volume_observed": local_row.get("volume_wan") is not None,
            "days_observed": local_row.get("trade_days") is not None,
            "local_observed": code in local,
            "local_valuation_date": valuation.get("trade_date"),
        })
    filtered = filter_candidates(merged, filters)
    static_missing = source_only.get("missing") or {}
    merged_missing = {
        key: int(static_missing.get(key, 0)) + int(filtered["missing"].get(key, 0))
        for key in set(static_missing) | set(filtered["missing"])
    }
    filtered = {**filtered, "missing": merged_missing}
    # Display-only context for the returned page only.
    page_codes = [item["bond_code"] for item in filtered["items"]]
    page_context = resolve_local_context(connection, page_codes, node_date=node_date, stats_days=stats_days) if page_codes else {
        "local": {}, "valuations": {}, "coverage": {}, "window": window}
    display_local = page_context["local"]
    display_vals = page_context["valuations"]
    display_cov = page_context["coverage"]
    display_items = []
    for item in filtered["items"]:
        code = item["bond_code"]
        local_row = display_local.get(code) or {}
        valuation = display_vals.get(code) or {}
        display_items.append({
            **item,
            "coverage": display_cov.get(code) or {"first": None, "last": None, "local": False},
            "local_valuation_date": valuation.get("trade_date"),
            "local_ytm_pct": valuation.get("ytm_pct"),
            "local_yte_pct": valuation.get("yte_pct"),
            "local_observed": code in display_local,
        })
    return {
        **{key: value for key, value in source_only.items()
           if key not in ("items", "total", "page", "page_size", "missing", "matched", "matched_count")},
        **{key: filtered[key] for key in ("total", "page", "page_size", "missing")},
        "items": display_items,
        "matched": merged,
        "matched_count": len(merged),
        "obs_window": window,
        "node_date": node_date or (window or {}).get("end"),
        "stats_days": stats_days,
    }


# ------------------------------------------------------------------ planning
def _estimate_fingerprint(payload: EstimatePayload, bonds: list[dict], plans: list[dict]) -> str:
    """Bind preflight confirmation to scope, confirmed identities, and live gaps."""
    import hashlib
    canonical = {
        "bond_codes": sorted(dict.fromkeys(str(c) for c in payload.bond_codes)),
        "date_start": payload.date_start,
        "date_end": payload.date_end,
        "channel_mode": payload.channel_mode,
        "backfill_wind_gaps": bool(payload.backfill_wind_gaps),
        "identities": [
            {
                "bond_code": b.get("bond_code"),
                "com_uni_code": b.get("expected_com_uni_code") or b.get("com_uni_code"),
                "bond_uni_code": b.get("expected_bond_uni_code") or b.get("bond_uni_code"),
                "issue_size_wan": b.get("issue_size_wan"),
                "list_date": b.get("list_date"),
                "maturity_date": b.get("maturity_date"),
            }
            for b in bonds
        ],
        "gaps": [
            {
                "bond_code": p.get("bond_code"),
                "action_type": p.get("action_type"),
                "dm_missing": p.get("dm_missing_dates") or [],
                "dm_review": p.get("dm_review_dates") or [],
                "wind_ib": p.get("wind_ib_missing_dates") or [],
                "wind_out": p.get("wind_out_missing_dates") or [],
            }
            for p in plans
        ],
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _validate_window(payload: EstimatePayload) -> None:
    from datetime import date as _date
    for value in (payload.date_start, payload.date_end):
        if not isinstance(value, str) or len(value) != 10:
            raise HTTPException(422, "日期格式必须为 YYYY-MM-DD")
        try:
            if _date.fromisoformat(value).isoformat() != value:
                raise ValueError
        except ValueError:
            raise HTTPException(422, "日期不是有效日期")
    if payload.date_start > payload.date_end:
        raise HTTPException(422, "开始日期不能晚于结束日期")


@router.post("/estimate")
def estimate(payload: EstimatePayload, connection: Connection = Depends(database)):
    """Read-only preflight: builds no plan and contacts no external source."""
    _validate_window(payload)
    bonds = _resolve_bonds(connection, payload)
    try:
        result = estimate_plan(connection, bonds, payload.date_start, payload.date_end,
                               payload.channel_mode, payload.backfill_wind_gaps)
    except Exception as exc:
        raise HTTPException(400, {"code": safe_error(exc), "message": "无法预估：请检查日期区间与市场日历"}) from exc
    return {**result, "channel_mode": payload.channel_mode,
            "backfill_wind_gaps": payload.backfill_wind_gaps,
            "estimate_fingerprint": _estimate_fingerprint(payload, bonds, result["plans"])}


def _validated_outcomes(payload: CreatePayload) -> list[dict] | None:
    if payload.input_outcomes is None:
        return None
    codes = set(payload.bond_codes)
    confirmed = set()
    records = []
    for position, item in enumerate(payload.input_outcomes, 1):
        decision, code = item.get("decision"), item.get("final_code")
        raw = item.get("raw_input")
        if (not isinstance(raw, str) or not raw.strip() or len(raw) > 256
                or decision not in ("confirmed", "duplicate", "excluded")
                or (code is not None and not isinstance(code, str))):
            raise HTTPException(422, "输入去向格式无效，请重新确认名单")
        if decision == "confirmed":
            if code not in codes or code in confirmed:
                raise HTTPException(422, "确认券码与采集名单不一致")
            confirmed.add(code)
        records.append({"position": position, "raw_input": raw, "normalized": raw.strip().upper(),
                        "decision": decision, "final_code": code, "entered_plan": decision == "confirmed",
                        "reason": str(item.get("reason") or "")[:256]})
    if confirmed != codes:
        raise HTTPException(422, "采集名单缺少对应的确认记录")
    return records


@router.post("/plans")
def create(payload: CreatePayload, connection: Connection = Depends(database)):
    _validate_window(payload)
    bonds = _resolve_bonds(connection, payload)
    fingerprint_fn = (
        (lambda live_plans: _estimate_fingerprint(payload, bonds, live_plans))
        if payload.estimate_fingerprint else None
    )
    try:
        plan = import_engine.create_plan(
            connection, channel_mode=payload.channel_mode,
            backfill_wind_gaps=payload.backfill_wind_gaps,
            date_start=payload.date_start, date_end=payload.date_end, bonds=bonds,
            expected_fingerprint=payload.estimate_fingerprint,
            fingerprint_fn=fingerprint_fn,
            input_outcomes=_validated_outcomes(payload),
        )
    except import_engine.PlanEstimateStaleError as exc:
        raise HTTPException(409, {
            "code": "ESTIMATE_STALE",
            "message": "名单、身份、缺口或通道已变化，请重新计算预估后再确认",
        }) from exc
    except import_engine.PlanConflictError as exc:
        open_plan = import_engine.active_plan(connection)
        raise HTTPException(409, {
            "code": "PLAN_ACTIVE",
            "message": "已有未完成的导入方案，请先继续或放弃",
            "plan_id": (open_plan or {}).get("plan_id"),
        }) from exc
    return plan


@router.get("/plans/active")
def active(request: Request, connection: Connection = Depends(database)):
    plan = import_engine.active_plan(connection)
    if not plan:
        return None
    snapshot = import_engine.get_plan(connection, plan["plan_id"], include_staging=False)
    snapshot["executor_owned"] = bool(getattr(request.app.state, "executor_owner", False))
    runner = getattr(request.app.state, "import_runner", None)
    pid = plan["plan_id"]
    worker_alive = bool(runner is not None and getattr(runner, "worker_alive", lambda _id=None: False)(pid))
    snapshot["progress"] = runner.progress_snapshot(pid) if runner is not None and hasattr(runner, "progress_snapshot") else None
    snapshot["runner_exiting"] = bool(snapshot["status"] in ("PAUSED_USER", "PAUSED_CAPTCHA") and worker_alive)
    return snapshot


@router.get("/plans/latest-result")
def latest_result(connection: Connection = Depends(database)):
    row = connection.execute(
        "SELECT plan_id FROM import_plans WHERE status IN ('COMPLETED', 'ABANDONED') "
        "ORDER BY updated_at DESC, plan_id DESC LIMIT 1"
    ).fetchone()
    return import_engine.get_plan(connection, row[0], include_staging=False) if row else None


@router.get("/plans/{plan_id}")
def get_plan(plan_id: str, request: Request, connection: Connection = Depends(database)):
    try:
        plan = import_engine.get_plan(connection, plan_id, include_staging=False)
    except import_engine.PlanStateError as exc:
        raise HTTPException(404, str(exc)) from exc
    runner = getattr(request.app.state, "import_runner", None)
    worker_alive = bool(runner is not None and getattr(runner, "worker_alive", lambda _id=None: False)(plan_id))
    progress = runner.progress_snapshot(plan_id) if runner is not None and hasattr(runner, "progress_snapshot") else None
    return {
        **plan,
        "progress": progress,
        "runner_exiting": bool(plan["status"] in ("PAUSED_USER", "PAUSED_CAPTCHA") and worker_alive),
    }


@router.post("/plans/{plan_id}/start")
def start(plan_id: str, request: Request, connection: Connection = Depends(database)):
    """Confirm and dispatch the single background executor.

    The wizard's "confirm" is the only click required: the loop starts here, the response
    returns immediately, and the progress panel polls the plan snapshot.
    """
    _require_execution_owner(request)
    try:
        plan_before = import_engine.get_plan(connection, plan_id)
        if plan_before["items"] and all(item["action_type"] == "SKIP" for item in plan_before["items"]):
            # All-SKIP plan: zero provider startup — no executor is dispatched.  The plan
            # completes directly with every item SKIPPED.
            import_engine.start_plan(connection, plan_id)
            import_engine.finish_plan(connection, plan_id)
            plan = import_engine.get_plan(connection, plan_id)
            return {**plan, "dispatch": {"accepted": False, "reason": "ALL_SKIP",
                                         "plan_id": plan_id, "zero_startup": True}}
        import_engine.start_plan(connection, plan_id)
    except import_engine.PlanStateError as exc:
        raise HTTPException(409, str(exc)) from exc
    plan = import_engine.get_plan(connection, plan_id)
    dispatch = _dispatch_plan(request, connection, plan_id, "DRAFT")
    if not dispatch.get("accepted"):
        fresh = import_engine.get_plan(connection, plan_id)
        return {**fresh, "dispatch": dispatch}
    return {**plan, "dispatch": dispatch}


@router.post("/plans/{plan_id}/pause")
def pause(plan_id: str, request: Request, connection: Connection = Depends(database)):
    _require_execution_owner(request)
    # Pause is recorded immediately; the executor observes it at the next bond boundary, so
    # the already-committed bonds stay untouched and the current one is not half-written.
    request_status = "PAUSED_USER"
    try:
        paused = import_engine.pause_plan(connection, plan_id, request_status)
    except import_engine.PlanStateError as exc:
        raise HTTPException(409, str(exc)) from exc
    runner = getattr(request.app.state, "import_runner", None)
    if runner is not None and getattr(runner, "worker_alive", lambda _id=None: False)(plan_id):
        runner.begin_exit()
    return {**paused, "runner_exiting": bool(runner is not None and getattr(runner, "worker_alive", lambda _id=None: False)(plan_id))}


@router.post("/plans/{plan_id}/resume")
def resume(plan_id: str, request: Request, connection: Connection = Depends(database)):
    _require_execution_owner(request)
    runner = getattr(request.app.state, "import_runner", None)
    if runner is not None and getattr(runner, "worker_alive", lambda _id=None: False)(plan_id):
        # An old worker is still winding down (e.g. paused mid-bond).  Never flip the
        # plan to RUNNING while that worker may exit without an executor: give it a
        # short hand-off window, then report a retryable EXITING conflict.
        if not runner.wait_for_exit(timeout=2.0):
            raise HTTPException(409, {
                "code": "EXITING",
                "message": "上一次执行正在退出，请稍后重试续跑",
            })
    try:
        plan = import_engine.resume_plan(connection, plan_id)
    except import_engine.PlanStateError as exc:
        raise HTTPException(409, str(exc)) from exc
    dispatch = _dispatch_plan(request, connection, plan_id, "PAUSED")
    if not dispatch.get("accepted"):
        fresh = import_engine.get_plan(connection, plan_id)
        return {**fresh, "dispatch": dispatch}
    return {**plan, "dispatch": dispatch}


@router.post("/plans/{plan_id}/retry-failed")
def retry_failed(plan_id: str, request: Request, connection: Connection = Depends(database)):
    _require_execution_owner(request)
    try:
        retried = import_engine.retry_failed_items(connection, plan_id)
    except import_engine.PlanStateError as exc:
        raise HTTPException(409, str(exc)) from exc
    # Retrying failures resumes the plan, so the executor must be dispatched with it.
    if not retried:
        return {"retried": 0, "dispatch": None}
    dispatch = _dispatch_plan(request, connection, plan_id, "PAUSED")
    return {"retried": retried, "dispatch": dispatch}


@router.post("/plans/{plan_id}/abandon")
def abandon(plan_id: str, request: Request, connection: Connection = Depends(database)):
    _require_execution_owner(request)
    runner = getattr(request.app.state, "import_runner", None)
    if runner is not None and getattr(runner, "worker_alive", lambda _id=None: False)(plan_id):
        runner.begin_exit()
    try:
        return import_engine.abandon_plan(connection, plan_id)
    except import_engine.PlanStateError as exc:
        raise HTTPException(409, str(exc)) from exc


class ExecutePayload(BaseModel):
    max_bonds: int | None = Field(default=None, ge=1, le=5000)


def _build_provider(plan: dict, *, offline: bool):
    """One provider per run; offline source never reaches the network."""
    if offline:
        return OfflineDMProvider(channel_mode=plan["channel_mode"])
    return DMProvider(channel_mode=plan["channel_mode"], session=dm_credentials.load_dm_session())


@router.post("/plans/{plan_id}/execute")
def execute(plan_id: str, request: Request, connection: Connection = Depends(database)):
    """Compatibility entry point for the confirmed plan.

    Both ``/start`` and this route dispatch the *same* single executor; neither runs a loop
    inside the request. Calling it twice, or alongside ``/start``, cannot start a second
    collection — the runner refuses a second loop for the same plan.
    """
    plan = import_engine.get_plan(connection, plan_id)
    if plan["status"] not in ("RUNNING", "DRAFT"):
        raise HTTPException(409, f"plan {plan_id} is {plan['status']}, not runnable")
    if plan["status"] == "DRAFT":
        plan = import_engine.start_plan(connection, plan_id)
    dispatch = _dispatch_plan(request, connection, plan_id, plan["status"])
    request.app.state.meta_cache = None
    return {"status": plan["status"], "plan_id": plan_id, "dispatch": dispatch,
            "offline_source": _offline_provider_enabled()}


# ------------------------------------------------------------------ settings
@settings_router.get("/dm")
def dm_status(request: Request):
    summary = dm_credentials.get_dm_credential_summary()
    if _offline_provider_enabled():
        summary["offline_source"] = True
    fingerprint = _session_fingerprint()
    verified = getattr(request.app.state, "dm_business_verified", None)
    business_verified = bool(verified and fingerprint and verified.get("fingerprint") == fingerprint)
    summary["business_verified"] = business_verified
    provider = DMProvider(session=None)
    health = provider.check_health().model_dump()
    # "Available" means the current saved session was proven by a real business read, not
    # merely that a session file exists or a browser window was opened.
    health["available"] = bool(summary.get("configured") and summary.get("session_valid") and business_verified)
    if summary.get("session_valid") and not business_verified:
        health["detail"] = "会话已保存但尚未通过真实业务读取验证，请测试连接"
    return {**summary, "health": health}


@settings_router.post("/dm/credentials")
def save_credentials(payload: CredentialsPayload, request: Request):
    global _CREDENTIAL_GENERATION
    state = request.app.state
    with _AUTH_LOCK:
        _CREDENTIAL_GENERATION += 1
        generation = _CREDENTIAL_GENERATION
        try:
            dm_credentials.save_dm_credentials(payload.username, payload.password)
        except dm_credentials.CredentialError as exc:
            code = str(exc)
            if not code.startswith("CREDENTIAL_"):
                code = "CREDENTIAL_SAVE_FAILED"
            raise HTTPException(500, {"code": code, "message": "凭证无法安全保存，请检查本机数据目录权限"}) from exc
        dm_credentials.clear_dm_session()
        _AUTH_BROWSER.cancel()
        _AUTH_BROWSER.state = "idle"
        if getattr(state, "dm_probe_cache", None) is not None:
            state.dm_probe_cache.clear()
        state.dm_business_verified = None
        state.dm_credential_generation = generation
        from backend.app.providers.dm_provider import clear_issuer_snapshot_cache
        clear_issuer_snapshot_cache()
        return dm_credentials.get_dm_credential_summary()


@settings_router.delete("/dm/credentials")
def clear_credentials(request: Request):
    global _CREDENTIAL_GENERATION
    state = request.app.state
    with _AUTH_LOCK:
        # A visible validation window must not be able to save an old account back after
        # the user explicitly cleared credentials.
        _CREDENTIAL_GENERATION += 1
        _AUTH_BROWSER.cancel()
        _AUTH_BROWSER.state = "idle"
        dm_credentials.clear_dm_credentials()
        dm_credentials.clear_dm_session()
        if getattr(state, "dm_probe_cache", None) is not None:
            state.dm_probe_cache.clear()
        state.dm_business_verified = None
        from backend.app.providers.dm_provider import clear_issuer_snapshot_cache
        clear_issuer_snapshot_cache()
        return dm_credentials.get_dm_credential_summary()


class _AuthBrowser:
    """In-process owner of the one visible validation window.

    Keeping the manager here (instead of inside the request) is what gives the window a
    lifecycle: the UI can poll ``/auth-browser`` for its state, completing it saves the
    session, and a second start reuses/restarts instead of spawning a pile of Chromes.
    """

    def __init__(self) -> None:
        self.manager: DMCDPSessionManager | None = None
        self.started_at: float | None = None
        self.state = "idle"  # idle | running | completed | cancelled | expired | failed
        self._generation = 0

    def start(self) -> dict:
        self.cancel()
        manager = DMCDPSessionManager(timeout=60)
        manager.launch_auth_browser()
        self._generation += 1
        generation = self._generation
        self.manager, self.started_at, self.state = manager, time.time(), "running"
        self._credential_generation = _CREDENTIAL_GENERATION
        # Reclaim the visible window on timeout even when nobody polls status.
        import threading as _threading
        def _expire():
            time.sleep(manager.auth_timeout + 0.5)
            with _AUTH_LOCK:
                if self._generation == generation and self.state == "running":
                    self.cancel()
                    self.state = "expired"
        _threading.Thread(target=_expire, daemon=True, name="dm-auth-expire").start()
        return self.snapshot()

    def finish(self, bond_code: str | None = None) -> dict:
        if getattr(self, "_credential_generation", None) != _CREDENTIAL_GENERATION:
            self.cancel()
            self.state = "stale"
            raise DMAuthRequiredError("SESSION_EXPIRED", detail="账号已变更，旧验证窗口失效")
        if self.manager is None or self.state != "running":
            raise DMAuthRequiredError("SESSION_EXPIRED", detail="no visible browser to complete")
        if self.manager.visible_expired():
            self.cancel()
            self.state = "expired"
            raise DMAuthRequiredError("HEADLESS_TIMEOUT", detail="visible window expired")
        session = self.manager.collect_visible_session(bond_code=bond_code)
        dm_credentials.save_dm_session(session)
        self.cancel()
        self.state = "completed"
        return {"state": self.state, "session_saved_at": dm_credentials.get_dm_credential_summary()["session_saved_at"]}

    def cancel(self) -> None:
        if self.manager is not None:
            self.manager.close()
        if self.state == "running":
            self.state = "cancelled"
        self.manager, self.started_at = None, None

    def snapshot(self) -> dict:
        if self.state == "running" and self.manager is not None and self.manager.visible_expired():
            self.cancel()
            self.state = "expired"
        return {"state": self.state, "started_at": self.started_at,
                "expires_in": (max(0, int(self.manager.auth_timeout - (time.time() - self.started_at)))
                               if self.manager and self.started_at else None)}


_AUTH_BROWSER = _AuthBrowser()
_AUTH_LOCK = threading.Lock()


def is_auth_browser_active() -> bool:
    """Return True if the manual DM verification browser window is currently running."""
    with _AUTH_LOCK:
        return _AUTH_BROWSER.snapshot().get("state") == "running"
#: Bumped on every credential save/clear so a stale concurrent verification or auth-browser
#: completion can never write back a verdict for the previous account.
_CREDENTIAL_GENERATION = 0


@settings_router.post("/dm/test")
def test_dm(request: Request, allow_visible: bool = False):
    """Prove authorization with a real business read; never returns credentials.

    Success must mean "the saved session can read business data", not merely "cookies were
    captured". A captcha/risk challenge is a normal status so the UI can offer the visible
    hand-off, and ``requires_manual_auth`` is the flag the settings card switches on.
    """
    with _AUTH_LOCK:
        credentials = dm_credentials.load_dm_credentials()
        if not credentials:
            raise HTTPException(400, "尚未配置 DM 账号")
        generation = _CREDENTIAL_GENERATION
        saved = dm_credentials.load_dm_session()
    state = request.app.state
    if getattr(state, "dm_probe_cache", None) is None:
        state.dm_probe_cache = {}
    probe_code = "2228006.IB"
    manager = DMCDPSessionManager()
    try:
        session = manager.ensure_valid_session(credentials[0], credentials[1], saved,
                                               allow_visible_fallback=allow_visible,
                                               bond_code=probe_code)
        provider = DMProvider(session=session)
        try:
            probe = provider.business_probe(probe_code)
        finally:
            provider.close()
        with _AUTH_LOCK:
            if generation != _CREDENTIAL_GENERATION:
                return {"ok": False, "reason": "SESSION_EXPIRED",
                        "detail": "账号已变更，旧的测试结果失效，请重新测试连接",
                        "requires_manual_auth": False}
            if not probe.get("ok") or not probe.get("valuation_rows"):
                dm_credentials.clear_dm_session()
                state.dm_business_verified = None
                return {"ok": False, "reason": "BUSINESS_READ_EMPTY",
                        "detail": "授权读取未返回估值数据，无法确认业务可用", "probe": probe,
                        "requires_manual_auth": False}
            from datetime import datetime as _dt, timezone as _tz
            session["business_verified_at"] = _dt.now(_tz.utc).isoformat().replace("+00:00", "Z")
            dm_credentials.save_dm_session(session)
            probe = {**probe, "session_fingerprint": _session_fingerprint()}
            state.dm_business_verified = {"fingerprint": probe["session_fingerprint"]}
            state.dm_probe_cache["result"] = probe
            return {"ok": True, "detail": "授权会话可用，已读取真实业务数据", "probe": probe,
                    "requires_manual_auth": False,
                    "session_saved_at": dm_credentials.get_dm_credential_summary()["session_saved_at"]}
    except DMAuthRequiredError as exc:
        with _AUTH_LOCK:
            if generation != _CREDENTIAL_GENERATION:
                return {"ok": False, "reason": "SESSION_EXPIRED",
                        "detail": "账号已变更，旧测试结果失效，请重新测试连接",
                        "requires_manual_auth": False}
            dm_credentials.clear_dm_session()
            state.dm_business_verified = None
            return {"ok": False, "reason": exc.reason, "detail": "需要人工完成验证",
                    "requires_manual_auth": exc.reason in (
                        "CAPTCHA_CHALLENGE", "HEADLESS_TIMEOUT", "LOGIN_REJECTED", "SESSION_METADATA_MISSING"),
                    "visible_fallback": allow_visible}
    except Exception as exc:
        with _AUTH_LOCK:
            if generation != _CREDENTIAL_GENERATION:
                return {"ok": False, "reason": "SESSION_EXPIRED",
                        "detail": "账号已变更，旧测试结果失效，请重新测试连接",
                        "requires_manual_auth": False}
            dm_credentials.clear_dm_session()
            state.dm_business_verified = None
            return {"ok": False, "reason": safe_error(exc),
                    "detail": "授权后业务读取失败，请检查网络或重新测试连接",
                    "requires_manual_auth": False}
    finally:
        manager.close()


@settings_router.post("/dm/auth-browser")
def launch_auth_browser():
    """Open the single visible validation window (human clears captcha/risk)."""
    with _AUTH_LOCK:
        try:
            return _AUTH_BROWSER.start()
        except DMAuthRequiredError as exc:
            raise HTTPException(503, {"code": exc.reason, "message": "无法打开验证窗口"}) from exc


@settings_router.get("/dm/auth-browser")
def auth_browser_status():
    with _AUTH_LOCK:
        return _AUTH_BROWSER.snapshot()


@settings_router.post("/dm/auth-browser/complete")
def auth_browser_complete(request: Request):
    """The user says the challenge is cleared: collect the session and verify authorization."""
    with _AUTH_LOCK:
        generation = _CREDENTIAL_GENERATION
        try:
            result = _AUTH_BROWSER.finish("2228006.IB")
        except DMAuthRequiredError as exc:
            return {"ok": False, "reason": exc.reason, "state": _AUTH_BROWSER.state}
        except Exception as exc:
            return {"ok": False, "reason": safe_error(exc), "detail": "无法完成验证会话收集",
                    "state": "failed"}
        if generation != _CREDENTIAL_GENERATION:
            return {"ok": False, "reason": "SESSION_EXPIRED",
                    "detail": "账号已变更，旧验证结果失效，请重新验证", "state": "failed"}
        session = dm_credentials.load_dm_session()
    # Verify the freshly captured session with a real business read.
    if not session:
        return {"ok": False, "reason": "SESSION_METADATA_MISSING", "state": "failed"}
    provider = DMProvider(session=session)
    try:
        probe = provider.business_probe("2228006.IB")
    except Exception as exc:
        with _AUTH_LOCK:
            if generation != _CREDENTIAL_GENERATION:
                return {"ok": False, "reason": "SESSION_EXPIRED",
                        "detail": "账号已变更，旧验证结果失效，请重新验证", "state": "failed"}
            dm_credentials.clear_dm_session()
            request.app.state.dm_business_verified = None
            return {"ok": False, "reason": safe_error(exc),
                    "detail": "验证后业务读取失败，请重新验证", "state": "failed"}
    finally:
        provider.close()
    with _AUTH_LOCK:
        if generation != _CREDENTIAL_GENERATION:
            return {"ok": False, "reason": "SESSION_EXPIRED",
                    "detail": "账号已变更，旧验证结果失效，请重新验证", "state": "failed"}
        if not probe.get("ok") or not probe.get("valuation_rows"):
            dm_credentials.clear_dm_session()
            request.app.state.dm_business_verified = None
            return {"ok": False, "reason": "BUSINESS_READ_EMPTY",
                    "detail": "验证窗口已关闭但业务读取为空，请重新验证", "state": "failed"}
        from datetime import datetime as _dt, timezone as _tz
        session["business_verified_at"] = _dt.now(_tz.utc).isoformat().replace("+00:00", "Z")
        dm_credentials.save_dm_session(session)
        request.app.state.dm_business_verified = {"fingerprint": _session_fingerprint()}
        return {**result, "ok": True, "probe": probe}


@settings_router.delete("/dm/auth-browser")
def auth_browser_cancel():
    with _AUTH_LOCK:
        _AUTH_BROWSER.cancel()
        return _AUTH_BROWSER.snapshot()


@settings_router.get("/wind")
def wind_status(probe: bool = False):
    provider = WindProvider()
    health = provider.check_health()
    payload = health.model_dump()
    if probe:
        payload["probe"] = provider.probe_report()
    return payload


@settings_router.get("/providers")
def providers_status():
    registry = ProviderRegistry()
    registry.register(ChinaBondProvider())
    registry.register(DMProvider(session=None))
    registry.register(WindProvider())
    return registry.health_report()


# ----------------------------------------------------- Wind gap template (batch E)
class WindTemplateCommit(BaseModel):
    preview_token: str = Field(min_length=1, max_length=128)


@router.get("/wind-template/download")
def wind_template_download(format: Literal["xlsx", "csv"] = "xlsx"):
    """Download the blank template; it only accepts local bonds in the two Wind tables."""
    try:
        payload = wind_template_importer.generate_template(format)
    except wind_template_importer.WindTemplateError as exc:
        raise HTTPException(400, str(exc)) from exc
    media = ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
             if format == "xlsx" else "text/csv; charset=utf-8")
    filename = f"wind-gap-template.{format}"
    return Response(content=payload, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.post("/wind-template/validate")
async def wind_template_validate(request: Request, file: UploadFile = File(...),
                                 connection: Connection = Depends(database)):
    """Preflight a template: any unknown bond or bad row blocks the whole file."""
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in (".xlsx", ".csv"):
        raise HTTPException(400, "只支持 .xlsx 或 .csv 模板")
    upload = Path(request.app.state.db_path).parent / f".wind-template-{secrets.token_hex(8)}{suffix}"
    try:
        with upload.open("xb") as stream:
            while chunk := await file.read(1024 * 1024):
                stream.write(chunk)
                if stream.tell() > 20 * 1024 * 1024:
                    raise HTTPException(413, "模板文件过大")
        # A new validation invalidates all earlier previews for this work database.
        wind_template_importer.invalidate_db_cache(str(request.app.state.db_path))
        result = wind_template_importer.validate_wind_template(
            connection, upload, suffix[1:], db_key=str(request.app.state.db_path),
        )
        result["expires_in_seconds"] = wind_template_importer.TTL_SECONDS
        return result
    except wind_template_importer.WindTemplateError as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        await file.close()
        upload.unlink(missing_ok=True)


@router.delete("/wind-template/preview")
def wind_template_preview_cancel(request: Request):
    wind_template_importer.invalidate_db_cache(str(request.app.state.db_path))
    return {"invalidated": True}


@router.post("/wind-template/commit")
def wind_template_commit(payload: WindTemplateCommit, request: Request,
                         connection: Connection = Depends(database)):
    try:
        result = wind_template_importer.commit_wind_template(
            connection, payload.preview_token, db_key=str(request.app.state.db_path),
        )
    except wind_template_importer.WindTemplateUnknownBonds as exc:
        raise HTTPException(409, {"code": "UNKNOWN_BONDS", "message": str(exc),
                                  "bond_codes": exc.codes}) from exc
    except wind_template_importer.WindTemplateError as exc:
        raise HTTPException(400, str(exc)) from exc
    request.app.state.meta_cache = None
    from backend.app.services.observatory_query import invalidate_basket_cache
    invalidate_basket_cache(request.app.state.db_path)
    return result


# --------------------------------------------------- ChinaBond curve sync (batch E)
class CurveSyncPayload(BaseModel):
    start: str | None = None
    end: str | None = None


@router.post("/curves/sync")
def curves_sync(payload: CurveSyncPayload, request: Request,
                connection: Connection = Depends(database)):
    """Update the official ChinaBond curves. Public HTTP only; works without Wind.

    Phase-3 cloud sync stays disabled: this endpoint never contacts the cloud.
    """
    try:
        result = curve_sync.sync_curves(connection, start=payload.start, end=payload.end)
    except curve_sync.CurveSyncError as exc:
        raise HTTPException(400, str(exc)) from exc
    request.app.state.meta_cache = None
    from backend.app.services.observatory_query import invalidate_basket_cache
    invalidate_basket_cache(request.app.state.db_path)
    return result
