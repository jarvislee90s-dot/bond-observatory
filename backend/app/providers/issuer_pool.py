"""Formal DM issuer bond-detail reader (「流通中债券 → 债券明细」).

The issuer page's formal endpoint is ``POST /onshore-bond-service/api/bond/circulation/
bond/detail/page`` (source verified on the authorized DM account 2026-12-16; see the
round-5 source record).  It is paged (``pageNum``/``pageSize``/``pages``/``total``/
``hasNextPage``) and scoped by ``comUniCode`` with explicit source filters
(``bondStatus=[17]`` active / ``[18]`` matured, ``crossMarketDedupStatus``,
``secondMarkets``, ``publicOfferings``, ``bondTypes``, ``bondTerms``).

This module is the only reader of that endpoint.  It:
  * reads every page of the confirmed issuer's detail and refuses to present a prefix
    (page-count/total/hasNextPage/paginated-identity checks; a broken page is an explicit
    incomplete result, never "complete");
  * verifies every row belongs to the confirmed issuer (``comUniCode`` and exact full name);
  * maps the source fields to the candidate view.  The source carries no valuation date
    and no volume/trade-days, so those stay ``None`` (never fabricated, never 0);
  * never calls keyword search to stand in for the detail.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from backend.app.providers.dm_provider import (
    _clean_name, _market, filter_candidates, tenor_parts,
)
from workflow.dm_source import normalize_name
from workflow.normalize import number

DETAIL_PATH = "/onshore-bond-service/api/bond/circulation/bond/detail/page"
PAGE_SIZE = 200
MAX_PAGES = 200
STATUS_ACTIVE = 17
STATUS_MATURED = 18
#: Source status codes accepted by the endpoint.  Mapping to the UI's active/matured:
STATUS_CODES = {"active": STATUS_ACTIVE, "matured": STATUS_MATURED}
#: Source market codes inside the detail page (secondMarket).  The detail's own market list
#: is CIB/SSE/SZSE/BSE; the code suffix is the same IB/SH/SZ/BJ vocabulary used externally.
MARKET_BY_CODE = {"IB": "IB", "SH": "SH", "SZ": "SZ", "BJ": "BJ"}
#: The endpoint's own filter vocabulary (verified 2026-12-16 on the page):
#: secondMarkets: CIB=3, SSE=2, SZSE=1, BSE=78 (the page's own option values).
SOURCE_MARKET = {"IB": 3, "SH": 2, "SZ": 1, "BJ": 78}
OFFERING = {"public": 1, "private": 0}


class IssuerPoolError(ValueError):
    """The formal issuer detail could not be read completely or consistently."""


def _int(value: Any) -> int | None:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _row_identity(row: dict, issuer_name: str, com_uni_code: int) -> dict | None:
    """Map one detail-page row, verifying the issuer identity exactly."""
    if not isinstance(row, dict):
        return None
    code = str(row.get("bondCode") or "").strip().upper()
    market = _market(code)
    if market is None:
        return None
    if _int(row.get("comUniCode")) != com_uni_code:
        return None
    if _clean_name(row.get("comFullName")) != issuer_name:
        return None
    bond_uni = _int(row.get("bondUniCode"))
    if bond_uni is None:
        return None
    short_name = _clean_name(row.get("bondShortName"))
    if not short_name:
        return None
    return {
        "bond_code": code,
        "short_name": short_name,
        "issuer": issuer_name,
        "market": market,
        "com_uni_code": com_uni_code,
        "bond_uni_code": bond_uni,
        "bond_type": row.get("displayBondType"),
        "rating": row.get("comExtRatingMapping"),
        "public_offering": row.get("publicOffering"),
        "second_market": row.get("secondMarket"),
    }


def _source_status(row: dict, *, default: str = "active") -> str:
    """active unless the source row explicitly marks maturity or its maturity has passed."""
    tenor = str(row.get("remainingTenor") or "").strip()
    if "已到期" in tenor:
        return "matured"
    maturity = str(row.get("maturityDate") or "").strip()
    if maturity:
        try:
            return "matured" if date.fromisoformat(maturity) < date.today() else "active"
        except ValueError:
            pass
    if row.get("bondStatus") == STATUS_MATURED:
        return "matured"
    if tenor:
        return "active"
    return default


def _source_field_state(row: dict, field: str) -> str:
    """Classify one source valuation cell: valid / source_null / not_queried."""
    if field not in row:
        return "not_queried"
    value = row.get(field)
    if value is None:
        return "source_null"
    text = str(value).strip()
    if text in ("", "--", "-", "N/A", "null", "None"):
        return "source_null"
    return "valid" if number(value) is not None else "extract_failed"


def candidate_from_detail(row: dict, identity: dict, local: dict | None = None,
                          valuation: dict | None = None, coverage: dict | None = None,
                          *, status_basis: str | None = None) -> dict:
    """One formal detail row -> candidate view.

    Field mapping verified against the live page (2026-12-16):
      * ``issueScale`` (亿元) -> ``issue_size_wan``（万元）;
      * ``issueTenor`` -> issue tenor text; ``remainingTenor`` -> raw compound tenor;
      * ``interestStartDate`` / ``listDate`` / ``maturityDate`` / ``exerciseDate``;
      * ``cbYte`` / ``cbYtm`` -> source 中债 row-exercise / maturity valuation yields (%),
        independently preserved (``--`` = absent, never 0);
      * no valuation date and no volume/trade days in this payload -> None（not queried）.
    """
    parts = tenor_parts(row.get("remainingTenor"))
    local = local or {}
    valuation = valuation or {}
    callable_flag = bool(local.get("callable_flag")) if "callable_flag" in local and local.get("callable_flag") is not None else parts["callable"]
    perpetual_flag = bool(local.get("perpetual_flag")) if "perpetual_flag" in local and local.get("perpetual_flag") is not None else bool(
        str(row.get("remainingTenor") or "").strip().endswith("+N")
    )
    issue_scale_yi = number(row.get("issueScale"))
    issue_size_wan = (
        issue_scale_yi * 10000.0 if issue_scale_yi is not None and issue_scale_yi > 0
        else local.get("issue_size_wan")
    )
    yte = number(row.get("cbYte"))
    ytm = number(row.get("cbYtm"))
    status = status_basis or _source_status(row)
    default_basis = "YTE" if callable_flag and not perpetual_flag else "YTM"
    exercise_tenor = parts["yte"]
    maturity_tenor = parts["ytm"]
    return {
        **identity,
        "issuer_full_name": identity["issuer"],
        "issue_size_wan": issue_size_wan,
        "issue_tenor": row.get("issueTenor"),
        "issue_date": row.get("issueStartDate"),
        "interest_start": row.get("interestStartDate"),
        "list_date": row.get("listDate"),
        "maturity_date": row.get("maturityDate"),
        "exercise_date": row.get("exerciseDate"),
        "remaining_tenor": row.get("remainingTenor"),
        "remaining_tenor_raw": row.get("remainingTenor"),
        "ytm_tenor_years": maturity_tenor,
        "yte_tenor_years": exercise_tenor,
        "callable_flag": int(callable_flag),
        "perpetual_flag": int(perpetual_flag),
        "status": status,
        "default_basis": default_basis,
        # Source 中债 current row/maturity yields, plus local-last-observation reference.
        "source_yte_pct": yte,
        "source_ytm_pct": ytm,
        "source_yte_state": _source_field_state(row, "cbYte"),
        "source_ytm_state": _source_field_state(row, "cbYtm"),
        "valuation_date": None,
        "source_valuation_date": None,
        "local_valuation_date": valuation.get("trade_date"),
        "local_ytm_pct": number(valuation.get("ytm_pct")),
        "local_yte_pct": number(valuation.get("yte_pct")),
        # Kept for backward-compatible client fields; these are source values, not local.
        "yte_pct": yte if yte is not None else number(valuation.get("yte_pct")),
        "ytm_pct": ytm if ytm is not None else number(valuation.get("ytm_pct")),
        "valuation_source": "DM 中债估值（流通中债券明细）" if (yte is not None or ytm is not None) else None,
        "source_valuation_state": {
            "YTE": _source_field_state(row, "cbYte"),
            "YTM": _source_field_state(row, "cbYtm"),
        },
        "data_quality": {
            "source_detail": "dm_circulation_bond_detail_page",
            "valuation_date_present": False,
            "volume_present": False,
            "trade_days_present": False,
            "volume_note": "源明细无成交量字段；本地观测另列" if not local.get("volume_wan") else None,
        },
        "coverage": coverage or (local.get("coverage") if isinstance(local, dict) else None) or {},
        "volume_wan": local.get("volume_wan") if isinstance(local, dict) else None,
        "trade_days": local.get("trade_days") if isinstance(local, dict) else None,
        "volume_observed": isinstance(local, dict) and local.get("volume_wan") is not None,
        "days_observed": isinstance(local, dict) and local.get("trade_days") is not None,
        "local_observed": bool(local),
    }


def _cache_key_for(provider, issuer_full_name: str, com_uni_code: int,
                   source_filters: dict | None) -> str:
    from backend.app.services import issuer_snapshot
    transport = getattr(provider, "_transport", None)
    signature = {
        "transport": "live" if transport is None else id(transport),
        "source_filters": source_filters or {},
    }
    return issuer_snapshot.IssuerSnapshotCache.key(issuer_full_name, com_uni_code,
                                                   issuer_snapshot.source_date(), signature)


def read_issuer_detail(client, *, issuer_full_name: str, com_uni_code: int,
                       source_filters: dict | None = None, refresh: bool = False,
                       cache_key: str | None = None) -> dict:
    """Read every page of the formal issuer detail and verify its completeness.

    Returns ``rows`` (raw detail rows), ``total``, ``pages_read``, ``truncated`` and
    ``incomplete_reason``.  Raises :class:`IssuerPoolError` only for an invalid identity;
    network/auth errors propagate as their own typed errors so the caller can classify.
    A partial read is reported explicitly (never rewritten as complete).
    """
    name = _clean_name(issuer_full_name)
    if not name or not isinstance(com_uni_code, int) or com_uni_code <= 0:
        raise IssuerPoolError("issuer_full_name 与 com_uni_code 必须同时提供")
    filters = dict(source_filters or {})
    cached = None
    if cache_key and not refresh:
        from backend.app.services import issuer_snapshot
        cached = issuer_snapshot.CACHE.get(cache_key)
        if cached is not None:
            return cached
    body = {
        "bondStatus": list(filters.get("bondStatus") or [STATUS_ACTIVE]),
        "crossMarketDedupStatus": int(filters.get("crossMarketDedupStatus", 0)),
        "pageSize": PAGE_SIZE,
        "sortDirection": "ASC",
        "sortProperty": "",
        "comUniCode": com_uni_code,
        "pageNum": 1,
        "bondTypes": list(filters.get("bondTypes") or []),
    }
    if filters.get("secondMarkets") is not None:
        body["secondMarkets"] = list(filters["secondMarkets"])
    if filters.get("publicOfferings") is not None:
        body["publicOfferings"] = list(filters["publicOfferings"])
    if filters.get("bondTerms") is not None:
        body["bondTerms"] = list(filters["bondTerms"])

    rows: list[dict] = []
    seen_codes: set[str] = set()
    total = pages = None
    page_num = 1
    incomplete = None
    while page_num <= MAX_PAGES:
        page = client.post(DETAIL_PATH, {**body, "pageNum": page_num})
        if not isinstance(page, dict) or not isinstance(page.get("list"), list):
            raise IssuerPoolError("主体债券明细响应格式异常")
        if page_num == 1:
            total, pages = page.get("total"), page.get("pages")
        if type(total) is not int or type(pages) is not int:
            raise IssuerPoolError("主体债券明细缺少分页元数据")
        # An issuer with no matching rows answers total=0, pages=0, pageNum=0, list=[]:
        # that is a complete empty detail, not a pagination inconsistency.
        if total == 0 and pages == 0 and page_num == 1 and not page.get("list"):
            break
        if page.get("pageNum") != page_num or page.get("total") != total or page.get("pages") != pages:
            incomplete = "pagination_changed"
            break
        chunk = page["list"]
        if not chunk and page_num <= pages:
            incomplete = "empty_page"
            break
        for item in chunk:
            if not isinstance(item, dict):
                incomplete = "malformed_row"
                continue
            rows.append(item)
        if page_num >= pages or page.get("hasNextPage") is False:
            break
        page_num += 1
    pages_read = page_num
    if incomplete is None and len(rows) < (total or 0):
        incomplete = "rows_short_of_total"
    if incomplete is None and len(rows) > (total or 0):
        incomplete = "rows_exceed_total"
    result = {
        "issuer_full_name": name,
        "com_uni_code": com_uni_code,
        "rows": rows,
        "total": total or 0,
        "pages": pages or 0,
        "pages_read": pages_read,
        "truncated": incomplete is not None,
        "complete": incomplete is None,
        "incomplete_reason": incomplete,
        "source_path": DETAIL_PATH,
        "filters": {
            "bondStatus": body["bondStatus"],
            "crossMarketDedupStatus": body["crossMarketDedupStatus"],
            "secondMarkets": body.get("secondMarkets"),
            "publicOfferings": body.get("publicOfferings"),
            "bondTypes": body["bondTypes"],
            "bondTerms": body.get("bondTerms"),
        },
    }
    if cache_key and result["complete"]:
        from backend.app.services import issuer_snapshot
        issuer_snapshot.CACHE.put(cache_key, result)
    return result


def source_filters_from_request(filters: dict | None) -> dict:
    """Source request parameters for the snapshot.

    By default, cross-market dedup is OFF (``crossMarketDedupStatus=0``) so distinct
    exchange/interbank listings (e.g. SH vs IB) are preserved and deduplicated by
    complete market code.  ``bondStatus`` aligns with the requested status filter
    (``[17]`` active, ``[18]`` matured, ``[17, 18]`` all).
    """
    filters = dict(filters or {})
    status = str(filters.get("status") or "active").lower()
    if status == "active":
        bond_status = [STATUS_ACTIVE]
    elif status == "matured":
        bond_status = [STATUS_MATURED]
    else:
        bond_status = [STATUS_ACTIVE, STATUS_MATURED]
    raw_dedup = filters.get("crossMarketDedupStatus")
    dedup = int(raw_dedup) if raw_dedup is not None else 0
    return {
        "bondStatus": bond_status,
        "crossMarketDedupStatus": dedup,
    }


def search_issuer_bonds_formal(provider, issuer_full_name: str, com_uni_code: int, *,
                               local_by_code: dict | None = None,
                               valuations_by_code: dict | None = None,
                               coverage_by_code: dict | None = None,
                               filters: dict | None = None) -> dict:
    """Search the confirmed issuer's formal circulation-bond detail, server-side.

    Pipeline (each step on the same one-time detail read):
      1. read every page of the formal detail (never keyword search);
      2. verify issuer identity and de-duplicate by complete market code;
      3. static source-field filtering: status, markets, tenor bounds, source valuation
         bounds (source fields only — no local join yet);
      4. join local per-code facts only for the surviving candidate codes;
      5. apply the complete filter set (incl. local volume/days/node-date), sort, paginate.

    ``filters['__static_only__']`` returns the unpaginated static survivors for the route's
    two-step local join.
    """
    filters = dict(filters or {})
    static_only = bool(filters.get("__static_only__"))
    name = _clean_name(issuer_full_name)
    if not name or not isinstance(com_uni_code, int) or com_uni_code <= 0:
        raise IssuerPoolError("issuer_full_name 与 com_uni_code 必须同时提供")
    source_filters = source_filters_from_request(filters)
    cache_key = _cache_key_for(provider, name, com_uni_code, source_filters)
    client = provider._client()
    try:
        detail = read_issuer_detail(client, issuer_full_name=name, com_uni_code=com_uni_code,
                                    source_filters=source_filters,
                                    refresh=bool(filters.get("refresh")), cache_key=cache_key)
    finally:
        client.close()

    mismatched = 0
    rows: list[tuple[dict, dict]] = []
    for raw in detail["rows"]:
        identity = _row_identity(raw, name, com_uni_code)
        if identity is None:
            mismatched += 1
            continue
        rows.append((raw, identity))

    unique: dict[str, tuple[dict, dict]] = {}
    duplicates = 0
    for raw, identity in rows:
        if identity["bond_code"] in unique:
            duplicates += 1
            continue
        unique[identity["bond_code"]] = (raw, identity)

    status_filter = str(filters.get("status") or "active").lower()
    default_status = "matured" if status_filter == "matured" else "active"

    def row_status(raw: dict) -> str:
        return _source_status(raw, default=default_status)

    market_filter = {str(m).upper() for m in (filters.get("markets") or ["IB", "SH", "SZ", "BJ"])}
    basis_choice = str(filters.get("basis") or "default").lower()
    strict = filters.get("strict_tenor_min", True)
    # Default tenor is unlimited (None, None); strict >1Y is applied only when explicitly requested.
    tenor_min = filters.get("tenor_min")
    tenor_max = filters.get("tenor_max")
    if tenor_min == "":
        tenor_min = None
    if tenor_max == "":
        tenor_max = None
    yield_min = filters.get("yield_min")
    yield_max = filters.get("yield_max")
    if yield_min == "":
        yield_min = None
    if yield_max == "":
        yield_max = None

    static_rows: list[tuple[dict, dict]] = []
    missing = {"tenor": 0, "yield": 0, "volume": 0, "days": 0, "node_date": 0,
               "yield_source_empty": 0, "yield_not_queried": 0, "yield_extract_failed": 0}
    for raw, identity in unique.values():
        if identity["market"] not in market_filter:
            continue
        status = row_status(raw)
        if status_filter == "active" and status != "active":
            continue
        if status_filter == "matured" and status != "matured":
            continue
        parts = tenor_parts(raw.get("remainingTenor"))
        callable_flag = bool(parts["callable"])
        perpetual_flag = str(raw.get("remainingTenor") or "").strip().endswith("+N")
        use_yte = callable_flag and not perpetual_flag and basis_choice in ("default", "exercise", "yte")
        tenor = parts["yte"] if use_yte else parts["ytm"]
        source_yield = number(raw.get("cbYte" if use_yte else "cbYtm"))
        if tenor_min is not None or tenor_max is not None:
            if tenor is None:
                missing["tenor"] += 1
                continue
            if tenor_min is not None and (tenor <= float(tenor_min) if strict else tenor < float(tenor_min)):
                continue
            if tenor_max is not None and tenor > float(tenor_max):
                continue
        if yield_min is not None or yield_max is not None:
            if source_yield is None:
                missing["yield"] += 1
                state = _source_field_state(raw, "cbYte" if use_yte else "cbYtm")
                if state == "source_null":
                    missing["yield_source_empty"] += 1
                elif state == "not_queried":
                    missing["yield_not_queried"] += 1
                else:
                    missing["yield_extract_failed"] += 1
                continue
            if yield_min is not None and source_yield < float(yield_min):
                continue
            if yield_max is not None and source_yield > float(yield_max):
                continue
        static_rows.append((raw, identity))

    local_by_code = local_by_code or {}
    valuations_by_code = valuations_by_code or {}
    coverage_by_code = coverage_by_code or {}
    candidates = []
    for raw, identity in static_rows:
        code = identity["bond_code"]
        view = candidate_from_detail(raw, identity, local_by_code.get(code),
                                     valuations_by_code.get(code), coverage_by_code.get(code),
                                     status_basis=row_status(raw))
        if view:
            candidates.append(view)

    base = {
        "issuer_full_name": name,
        "com_uni_code": com_uni_code,
        "source": "dm_circulation_bond_detail_page",
        "source_path": detail["source_path"],
        "source_filters": detail["filters"],
        "raw_count": len(detail["rows"]),
        "returned_count": len(unique),
        "matched_count": len(candidates),
        "detail_pages": detail["pages"],
        "detail_total": detail["total"],
        "duplicates": duplicates,
        "mismatched_rows": mismatched,
        "static_missing": missing,
        "complete": detail["complete"],
        "truncated": not detail["complete"],
        "incomplete_reason": detail["incomplete_reason"],
        "scope_note": ("主体明细分页未完整读取：" + str(detail["incomplete_reason"])) if not detail["complete"]
                      else f"已读取主体债券明细全部 {detail['pages']} 页（共 {detail['total']} 条，去重 {len(unique)} 只）",
    }
    if static_only:
        return {**base, "matched": candidates, "items": candidates,
                "total": len(candidates), "page": 1,
                "page_size": max(1, len(candidates)), "missing": missing}
    filtered = filter_candidates(candidates, filters)
    merged_missing = {key: int(missing.get(key, 0)) + int(filtered["missing"].get(key, 0))
                      for key in set(missing) | set(filtered["missing"])}
    return {**base, "matched": candidates,
            "missing": merged_missing, "items": filtered["items"],
            "total": filtered["total"], "page": filtered["page"],
            "page_size": filtered["page_size"]}
