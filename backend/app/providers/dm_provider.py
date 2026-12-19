"""DM provider: pure HTTP collection on top of the repository's mature DM kernel.

Reuses (never re-implements) the existing modules:
  * ``workflow/vendor/dm_history_mcp/signing.py`` — device_id/v/qIntl MD5 request signature;
  * ``workflow/vendor/dm_history_mcp/client.py`` — REST client (incl. retry on 401/403);
  * ``workflow/vendor/dm_history_mcp/collector.py`` — cursor-paged trade detail;
  * ``workflow/vendor/dm_history_mcp/valuation.py`` — paged valuations;
  * ``workflow/dm_source.py::exact_bond`` — unique instrument resolution;
  * ``workflow/workbook_output.py::exchange_rollups`` — exchange daily aggregation rules,
    through the side-effect-free helper extracted below.

Field names and unit conventions were verified against a live authorized account on
2026-12-15 (see docs/superpowers/specs/2026-12-15-phase2-remaining.md): trades carry
``issueTimeDisplay``/``priceSourceDisplay``/``netPrice``/``volume`` (face, 100-unit lots
encoded ×10) / ``amount`` (万元), valuations carry ``valuationDate``/``valuationNetPrice``/
``valuationYield``/``remainingTenorYear``, and search returns ``onshoreBondWithScore``
(securities) plus ``comInfoWithScore`` (issuers).

The only changes here are the TET shape, in-memory output (no audit files) and the mapping
into ``NormalizedBatch``.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, ClassVar

from backend.app.db.dedup import assign_dedup_hashes
from backend.app.providers.base import BaseProvider, NormalizedBatch, ProviderHealth
from backend.app.providers.dm_cdp import DMAuthRequiredError, DMCDPSessionManager
from backend.app.providers import dm_credentials
from workflow.dm_source import exact_bond, normalize_name, normalize_platform_tenors
from workflow.normalize import number
from workflow.vendor.dm_history_mcp.client import DmApiClient
from workflow.vendor.dm_history_mcp.collector import collect as collect_trades
from workflow.vendor.dm_history_mcp.errors import DmError
from workflow.vendor.dm_history_mcp.valuation import collect_valuation


#: Currencies of the onshore book: only these are collected as bonds. Convertibles and
#: exchangeables are excluded by full-name match, exactly like ``exact_bond``.
MARKETS = {"IB", "SH", "SZ", "BJ"}
EXCLUDED_NAME_WORDS = ("可转换公司债券", "可交换公司债券", "可转换债券", "可交换债券", "定向工具")
#: ``DmApiClient.search`` has no pagination; the endpoint takes one page only. Issuer bond
#: lists are therefore bounded and the caller must surface truncation.
ISSUER_BOND_LIMIT = 200


def dm_windows(start: str, end: str) -> list[tuple[str, str]]:
    """Split a range on calendar years (the kernel's own convention)."""
    day, last = date.fromisoformat(start), date.fromisoformat(end)
    out: list[tuple[str, str]] = []
    while day <= last:
        stop = min(date(day.year, 12, 31), last)
        out.append((day.isoformat(), stop.isoformat()))
        day = stop + timedelta(days=1)
    return out


def _weekdays(start: str, end: str) -> list[str]:
    """Weekday dates in an inclusive range (only used to scope explicit-empty checks)."""
    day, last = date.fromisoformat(start), date.fromisoformat(end)
    out = []
    while day <= last:
        if day.weekday() < 5:
            out.append(day.isoformat())
        day += timedelta(days=1)
    return out


def _decimal_places(raw) -> int | None:
    """Source decimal precision of a yield string/number (e.g. ``1.4301%`` -> 4)."""
    if isinstance(raw, str):
        text = raw.strip().rstrip("%").strip()
        if "." in text:
            return len(text.split(".", 1)[1])
        return 0
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        text = repr(float(raw))
        if "e" in text.lower():
            return 10
        return len(text.split(".", 1)[1]) if "." in text else 0
    return None


def _matches_at_source_precision(display: float | None, candidate: float | None, *raw_values) -> bool:
    if display is None or candidate is None:
        return False
    for raw in raw_values:
        places = _decimal_places(raw)
        if places is None:
            continue
        if abs(round(candidate, places) - round(display, places)) <= 0.0 + 1e-12:
            return True
    return abs(display - candidate) <= 1e-9


def _yield_basis(row: dict, ytm: float | None, yte: float | None, display: float | None) -> str | None:
    """Choose YTM/YTE only when the displayed yield matches that source at source precision.

    With both bases present, if neither matches the displayed value, keep RAW and the real
    displayed yield.  Distance-based selection is forbidden because a non-convertible bond
    or a platform display convention can legitimately differ from both fields.
    """
    if display is None:
        if ytm is not None and yte is None:
            return "YTM"
        if yte is not None and ytm is None:
            return "YTE"
        return None
    candidates = []
    if ytm is not None and _matches_at_source_precision(display, ytm, row.get("yield"), row.get("ytm")):
        candidates.append("YTM")
    if yte is not None and _matches_at_source_precision(display, yte, row.get("yield"), row.get("yte")):
        candidates.append("YTE")
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        # Both fields equal the display (e.g. plain bond where yte is blank/identical):
        # prefer the plain-bond maturity basis; explicit YTE display equals ytm only when
        # the source fields are numerically identical.
        return "YTM" if abs((ytm or 0) - (yte or 0)) <= 1e-12 else "RAW"
    return "RAW"



def tenor_parts(raw) -> dict:
    """Split DM ``remainingTenor`` into exercise/YTE and maturity/YTM years.

    ``13D+2.00Y`` -> YTE 13D, YTM 2.04Y; ``3.75Y+5.00Y`` -> YTE 3.75Y, YTM 8.75Y;
    ``5.00Y`` (plain) -> both 5.00Y; ``已到期`` / invalid -> None.
    """
    ytm, yte = normalize_platform_tenors(raw)
    text = str(raw or "")
    compound = "+" in text and ytm is not None and yte is not None
    if not compound:
        # Plain bond: both bases share the single maturity tenor.
        return {"ytm": ytm, "yte": ytm, "callable": False, "display": text or None}
    return {"ytm": ytm, "yte": yte, "callable": True, "display": text or None}


def candidate_view(row: dict, local: dict | None = None, valuation: dict | None = None,
                   coverage: dict | None = None) -> dict:
    """One search hit + optional local/valuation context -> UI candidate record.

    Used by paste resolution and legacy search callers.  Formal issuer pools are read
    through :mod:`backend.app.providers.issuer_pool` (the circulation-detail endpoint),
    not keyword search.
    """
    identity = bond_identity(row)
    if identity is None:
        return {}
    parts = tenor_parts(row.get("remainingTenor"))
    local = local or {}
    valuation = valuation or {}
    callable_flag = bool(local.get("callable_flag")) if "callable_flag" in local and local.get("callable_flag") is not None else parts["callable"]
    perpetual_flag = bool(local.get("perpetual_flag")) if "perpetual_flag" in local and local.get("perpetual_flag") is not None else bool(
        str(row.get("remainingTenor") or "").strip().endswith("+N")
    )
    combined = " ".join([str(row.get("bondShortName") or ""), str(row.get("bondFullName") or "")])
    status = "matured" if ("已到期" in combined or (
        local.get("maturity_date") and str(local.get("maturity_date")) < date.today().isoformat()
        and not local.get("callable_flag"))) else "active"
    ytm = number(valuation.get("ytm_pct"))
    yte = number(valuation.get("yte_pct"))
    valuation_date = valuation.get("trade_date")
    default_basis = "YTE" if callable_flag and not perpetual_flag else "YTM"
    return {
        **identity,
        "issuer_full_name": identity["issuer"],
        "issue_size_wan": local.get("issue_size_wan"),
        "issue_date": local.get("issue_date") or local.get("interest_start"),
        "maturity_date": local.get("maturity_date"),
        "remaining_tenor": row.get("remainingTenor"),
        "remaining_tenor_raw": row.get("remainingTenor"),
        "ytm_tenor_years": parts["ytm"],
        "yte_tenor_years": parts["yte"],
        "callable_flag": int(callable_flag),
        "perpetual_flag": int(perpetual_flag),
        "status": status,
        "default_basis": default_basis,
        "ytm_pct": ytm,
        "yte_pct": yte,
        "valuation_date": valuation_date,
        "local_valuation_date": valuation_date,
        "coverage": coverage or (local.get("coverage") if isinstance(local, dict) else None) or {},
        "volume_wan": local.get("volume_wan") if isinstance(local, dict) else None,
        "trade_days": local.get("trade_days") if isinstance(local, dict) else None,
        "node_date": valuation_date,
        "volume_observed": isinstance(local, dict) and local.get("volume_wan") is not None,
        "days_observed": isinstance(local, dict) and local.get("trade_days") is not None,
    }


def _effective_basis(candidate: dict, requested: str) -> tuple[str, float | None, float | None]:
    """Resolve the effective valuation column for a candidate.

    Callable bonds default to exercise/YTE, plain bonds always maturity/YTM; the user may
    switch a callable bond between the two.  Source DM values (``source_*``) take
    precedence for formal issuer rows; local observation values are the fallback and are
    labelled separately in the row.
    """
    basis = str(requested or "default").lower()
    callable_flag = bool(candidate.get("callable_flag"))
    perpetual = bool(candidate.get("perpetual_flag"))
    if basis in ("default", ""):
        use_basis = "yte" if callable_flag and not perpetual else "ytm"
    elif basis in ("exercise", "yte") and callable_flag and not perpetual:
        use_basis = "yte"
    else:
        use_basis = "ytm"
    if use_basis == "yte":
        source = candidate.get("source_yte_pct")
        local = candidate.get("local_yte_pct") if candidate.get("local_yte_pct") is not None else candidate.get("yte_pct")
        tenor = candidate.get("yte_tenor_years")
    else:
        source = candidate.get("source_ytm_pct")
        local = candidate.get("local_ytm_pct") if candidate.get("local_ytm_pct") is not None else candidate.get("ytm_pct")
        tenor = candidate.get("ytm_tenor_years")
    # Formal issuer rows carry explicit source valuation-state metadata: their valuation
    # filter must use the source value only (a local past observation is displayed
    # separately and never substitutes for the current source valuation).  Legacy rows
    # without this metadata fall back to the pre-existing single-value fields.
    formal = isinstance(candidate.get("source_valuation_state"), dict)
    if formal:
        return ("YTE" if use_basis == "yte" else "YTM"), tenor, source
    if source is not None:
        return ("YTE" if use_basis == "yte" else "YTM"), tenor, source
    if local is not None:
        return ("YTE" if use_basis == "yte" else "YTM"), tenor, local
    return ("YTE" if use_basis == "yte" else "YTM"), tenor, None


def filter_candidates(candidates: list[dict], filters: dict | None = None) -> dict:
    """Apply issuer-candidate filters server-side (single snapshot, before pagination).

    Defaults: active only, all markets, remaining tenor strictly > 1 year under the
    exercise/YTE basis for callable bonds and maturity/YTM for plain bonds; no upper bound,
    no valuation bound.  Missing metrics never pass an active bound and are counted
    separately (never treated as 0).  ``node_date`` is only comparable for rows that carry
    a real local observation date; when the row has no local observation, the source's
    current valuation date is unknown and the node_date filter excludes it (while the
    missing counter stays honest).
    """
    filters = dict(filters or {})
    for key in ("tenor_min", "tenor_max", "yield_min", "yield_max", "volume_min", "volume_max",
                "days_min", "days_max", "node_date"):
        if filters.get(key) == "":
            filters[key] = None
    markets = filters.get("markets")
    if not markets:
        markets = ["IB", "SZ", "SH", "BJ"]
    market_set = {str(m).upper() for m in markets}
    status_filter = filters.get("status") or "active"
    basis = str(filters.get("basis") or filters.get("exercise_basis") or "default").lower()
    tenor_min = filters.get("tenor_min")
    tenor_max = filters.get("tenor_max")
    yield_min = filters.get("yield_min")
    yield_max = filters.get("yield_max")
    strict = filters.get("strict_tenor_min", True)
    node_date = filters.get("node_date")
    volume_min = filters.get("volume_min")
    volume_max = filters.get("volume_max")
    days_min = filters.get("days_min")
    days_max = filters.get("days_max")
    sort_metric = str(filters.get("sort") or filters.get("sort_metric") or "code").lower()
    sort_dir = "asc" if str(filters.get("sort_dir") or "asc").lower() == "asc" else "desc"
    missing = {"tenor": 0, "yield": 0, "volume": 0, "days": 0, "node_date": 0,
               "yield_source_empty": 0, "yield_not_queried": 0, "yield_extract_failed": 0}
    kept = []
    for candidate in candidates:
        if not candidate:
            continue
        row = dict(candidate)
        effective_basis, tenor_value, yield_value = _effective_basis(row, basis)
        row["effective_basis"] = effective_basis
        row["effective_tenor_years"] = tenor_value
        row["effective_valuation_pct"] = yield_value
        if status_filter == "active" and row.get("status") == "matured":
            continue
        if status_filter == "matured" and row.get("status") != "matured":
            continue
        if str(row.get("market") or "").upper() not in market_set:
            continue
        tenor_missing = tenor_value is None
        yield_missing = yield_value is None
        volume_missing = row.get("volume_wan") is None
        days_missing = row.get("trade_days") is None
        if tenor_min is not None or tenor_max is not None:
            if tenor_missing:
                missing["tenor"] += 1
                continue
            value = float(tenor_value)
            if tenor_min is not None and (value <= float(tenor_min) if strict else value < float(tenor_min)):
                continue
            if tenor_max is not None and value > float(tenor_max):
                continue
        if yield_min is not None or yield_max is not None:
            if yield_missing:
                missing["yield"] += 1
                state_map = row.get("source_valuation_state") if isinstance(row.get("source_valuation_state"), dict) else {}
                state = state_map.get(effective_basis)
                if state == "source_null":
                    missing["yield_source_empty"] += 1
                elif state in ("not_queried", None):
                    missing["yield_not_queried"] += 1
                else:
                    missing["yield_extract_failed"] += 1
                continue
            value = float(yield_value)
            if yield_min is not None and value < float(yield_min):
                continue
            if yield_max is not None and value > float(yield_max):
                continue
        if node_date:
            # Node date is an as-of reference, not an equality test against the latest
            # valuation: the local observation is the latest row at or before the node
            # date (resolved by the caller).  A candidate with no local observation as of
            # that date is excluded and counted as missing node observation.
            observed = row.get("local_valuation_date") or row.get("valuation_date")
            if not observed:
                missing["node_date"] += 1
                continue
            if str(observed) > str(node_date):
                missing["node_date"] += 1
                continue
        if volume_min is not None or volume_max is not None:
            if volume_missing:
                missing["volume"] += 1
                continue
            value = float(row["volume_wan"])
            if volume_min is not None and value < float(volume_min):
                continue
            if volume_max is not None and value > float(volume_max):
                continue
        if days_min is not None or days_max is not None:
            if days_missing:
                missing["days"] += 1
                continue
            value = float(row["trade_days"])
            if days_min is not None and value < float(days_min):
                continue
            if days_max is not None and value > float(days_max):
                continue
        kept.append(row)

    # Deterministic sort: explicit caller metric, else maturity/tenor/code.  Missing sort
    # keys always sort last regardless of direction.
    def sort_key(item: dict):
        if sort_metric in ("tenor", "remaining_tenor"):
            primary = item.get("effective_tenor_years")
        elif sort_metric in ("yield", "valuation"):
            primary = item.get("effective_valuation_pct")
        elif sort_metric in ("volume", "face", "volume_wan"):
            primary = item.get("volume_wan")
        elif sort_metric in ("days", "trade_days"):
            primary = item.get("trade_days")
        elif sort_metric in ("maturity", "maturity_date"):
            primary = item.get("maturity_date") or ""
        else:
            primary = item.get("bond_code") or ""
        return primary
    if sort_metric != "code":
        reverse = sort_dir == "desc"
        present = [item for item in kept if sort_key(item) not in (None, "")]
        absent = [item for item in kept if sort_key(item) in (None, "")]
        present.sort(key=lambda item: (str(sort_key(item)) if isinstance(sort_key(item), str) else sort_key(item), item.get("bond_code") or ""), reverse=reverse)
        kept = [*present, *sorted(absent, key=lambda item: item.get("bond_code") or "")]
    else:
        kept.sort(key=lambda item: item.get("bond_code") or "", reverse=(sort_dir == "desc"))
    page = max(1, int(filters.get("page") or 1))
    page_size = max(1, min(int(filters.get("page_size") or 50), 200))
    total = len(kept)
    start = (page - 1) * page_size
    return {
        "items": kept[start:start + page_size], "total": total, "page": page,
        "page_size": page_size, "missing": missing, "filters": {
            "defaults": {"status": "active", "markets": ["IB", "SZ", "SH", "BJ"],
                         "tenor_min": 1.0, "tenor_max": None, "strict_tenor_min": True,
                         "basis": "default", "yield_min": None, "yield_max": None},
        },
    }


def _clean_name(value: Any) -> str:
    """DM search highlights matches with ``<em>``; identities must carry the plain name."""
    text = str(value or "")
    for token in ("<em>", "</em>", "<EM>", "</EM>"):
        text = text.replace(token, "")
    return " ".join(text.split())


def _market(code: str) -> str | None:
    suffix = str(code).rsplit(".", 1)[-1].upper()
    return suffix if suffix in MARKETS else None


def _excluded(full_name: str) -> bool:
    return any(word in full_name for word in EXCLUDED_NAME_WORDS)


def bond_identity(row: dict) -> dict | None:
    """One search hit -> the identity the UI may confirm, or None if out of scope."""
    code = str(row.get("bondCode") or "").strip().upper()
    market = _market(code)
    if market is None:
        return None
    full_name = _clean_name(row.get("bondFullName"))
    if _excluded(full_name):
        return None
    try:
        bond_uni = int(row.get("bondUniCode"))
        com_uni = int(row.get("comUniCode"))
    except (TypeError, ValueError):
        return None
    if bond_uni <= 0 or com_uni <= 0:
        return None
    short_name = _clean_name(row.get("bondShortName"))
    issuer = _clean_name(row.get("comFullName"))
    if not short_name or not issuer:
        return None
    return {
        "bond_code": code,
        "short_name": short_name,
        "issuer": issuer,
        "full_name": full_name,
        "market": market,
        "com_uni_code": com_uni,
        "bond_uni_code": bond_uni,
        "remaining_tenor": row.get("remainingTenor"),
        "rating": row.get("rating"),
        "public_offering": row.get("publicOffering"),
    }


def issuer_identity(row: dict) -> dict:
    com_uni = row.get("comUniCode")
    return {
        "com_uni_code": int(com_uni) if isinstance(com_uni, (int, float)) and int(com_uni) > 0 else None,
        "short_name": _clean_name(row.get("comShortName")),
        "full_name": _clean_name(row.get("comFullName")),
        "industry": row.get("dmIndustrySecondName"),
        "urban_invest": row.get("urbanInvest"),
        "bond_issue_status": row.get("bondIssueStatus"),
    }


def exchange_daily_rows(code: str, trade_rows: list[dict]) -> list[dict]:
    """Aggregate exchange trades with the kernel's reconciliation and channel priority.

    ``workflow/workbook_output.py::exchange_rollups`` verifies each feed separately and
    publishes at most one reconciled day bar per bond/date: SH prefers 上交所 then 上固收;
    SZ accepts only 深交所.  The table's primary key is (bond_code, trade_date), so two
    reconciled channels must be resolved by that explicit priority rather than relying on
    iteration order or a swallowed duplicate key.  Rejected groups publish no daily row.

    DM trade ``volume`` is face volume in 100-unit lots encoded x10 (face_10k = volume/10);
    ``amount`` is turnover in 万元; ``clean_price`` is net price per 100 face.  This
    module stores 万元/万元, so the amount needs no conversion.
    """
    channels = {"SH": ("上交所", "上固收"), "SZ": ("深交所",)}.get(code.rsplit(".", 1)[-1], ())
    if not channels:
        return []
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in trade_rows:
        channel = row.get("_channel")
        if channel in channels:
            groups[(row["trade_date"], channel)].append(row)
    reconciled: dict[str, dict] = {}
    for channel in channels:
        for (day, name), group in sorted(groups.items()):
            if name != channel or day in reconciled:
                continue
            measures = [
                (number(row.get("_volume")), number(row.get("_amount")), number(row.get("clean_price")))
                for row in group
            ]
            if any(v is None or v <= 0 or a is None or a <= 0 or p is None or p <= 0
                   or abs(v / 10 * p / 100 - a) > max(.01, a * .0001) for v, a, p in measures):
                continue
            face = sum(v / 10 for v, _, _ in measures)
            amount = sum(a for _, a, _ in measures)
            price = sum(v / 10 * p for v, _, p in measures) / face
            reconciled[day] = {
                "bond_code": code,
                "trade_date": day,
                "avg_clean_price": round(price, 6),
                "face_volume_wan": round(face, 6),
                "amount_wan": round(amount, 6),
                "trade_count": len(group),
                "source_label": "DM交易所日聚合",
                "imported_at": _iso_now(),
                "source_json": json.dumps({"channel": channel}, ensure_ascii=False),
            }
    return [reconciled[day] for day in sorted(reconciled)]


def _valuation_basis_for_type(value: Any) -> tuple[str, ...]:
    """Map a DM valuationType row to its accounting basis.

    Live DM sends type 1 (到期/YTM) and type 2 (行权/YTE) rows for one date.  Missing or
    unknown types must never duplicate one yield into both YTM and YTE.
    """
    if value in (1, "1"):
        return ("YTM",)
    if value in (2, "2"):
        return ("YTE",)
    return ()


def _cell_value_state(row: dict, field: str) -> tuple[str, float | None, str | None]:
    """Classify one source valuation cell: valid / source_null / extract_failed.

    A missing key is a schema/field failure (never an empty value); a present null or
    ``--``/blank is an explicit source-empty; an unparseable value is an extraction
    failure.  These three cases must never be conflated (round-5 §3).
    """
    if field not in row:
        return "extract_failed", None, f"{field} 字段缺失"
    raw = row.get(field)
    if raw is None:
        return "source_null", None, None
    if isinstance(raw, bool):
        return "extract_failed", None, f"{field} 类型异常"
    text = str(raw).strip()
    if text in ("", "--", "-", "N/A", "null", "None"):
        return "source_null", None, None
    value = number(raw)
    if value is None:
        return "extract_failed", None, f"{field} 解析失败"
    return "valid", value, None


class DMProvider(BaseProvider):
    """Collect bonds/valuations/trades/day-aggregates for one bond at a time."""

    name: ClassVar[str] = "dm"

    def __init__(self, channel_mode: str = "DM_ONLY", page_size: int = 200,
                 session: dict | None = None, session_manager: DMCDPSessionManager | None = None,
                 transport=None) -> None:
        self.channel_mode = channel_mode
        # Kept out of repr/logs: the session dict holds cookies.
        self._session = session
        self._manager = session_manager
        self.page_size = page_size
        self._transport = transport
        self._shared_client: DmApiClient | None = None
        self._target_cache: dict[str, dict] = {}

    def _acquire_client(self, *, force: bool = False) -> DmApiClient:
        """Reuse a keep-alive HTTP client across windows/bonds to avoid repeated TLS cold starts."""
        if force or self._shared_client is None:
            if self._shared_client is not None:
                try:
                    self._shared_client.close()
                except Exception:
                    pass
                self._shared_client = None
            self._shared_client = self._client(force=force)
        return self._shared_client

    def close(self) -> None:
        if self._shared_client is not None:
            try:
                self._shared_client.close()
            except Exception:
                pass
            self._shared_client = None
        self._target_cache.clear()

    # ------------------------------------------------------------------ health
    def check_health(self) -> ProviderHealth:
        """Cheap status: does a saved/configured session exist? Never logs in here."""
        summary = dm_credentials.get_dm_credential_summary()
        producer = "cdp" if summary.get("configured") else "none"
        available = (bool(summary.get("configured")) and bool(summary.get("session_valid"))
                     and bool(summary.get("business_verified")))
        detail = (
            f"账号 {summary['username']}，会话时间 {summary.get('session_saved_at') or '未保存'}"
            if summary.get("configured") else "未配置 DM 账号"
        )
        if summary.get("configured") and not summary.get("session_valid"):
            detail += " · 需要先测试连接"
        from datetime import datetime, timezone
        return ProviderHealth(
            available=available, driver=producer, detail=detail,
            checked_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        )

    # ------------------------------------------------------------------- auth
    def _session_for(self, force: bool = False) -> dict:
        if self._session and not force:
            return self._session
        saved = None if force else dm_credentials.load_dm_session()
        if saved:
            self._session = saved
            return saved
        credentials = dm_credentials.load_dm_credentials()
        manager = self._manager or DMCDPSessionManager()
        try:
            session = manager.ensure_valid_session(
                credentials[0] if credentials else None,
                credentials[1] if credentials else None,
                None,
            )
        finally:
            if self._manager is None:
                manager.close()
        dm_credentials.save_dm_session(session)
        self._session = session
        return session

    def close(self) -> None:
        """Release the browser/session this provider owns (no-op for injected sessions)."""
        if self._manager is not None:
            self._manager.close()

    def _client(self, force: bool = False) -> DmApiClient:
        return DmApiClient(self._session_for(force), transport=self._transport)

    # --------------------------------------------------------------- search
    def search(self, keyword: str, *, limit: int = 20) -> dict:
        """Search issuers and securities in one call; never writes.

        Returns ``issuers``, ``bonds`` (each with a confirmed identity), ``ambiguous``
        (same short name on several codes) and ``unrecognized`` (hits outside the onshore
        bond scope, e.g. convertibles, ABS, offshore bonds).
        """
        keyword = (keyword or "").strip()
        if not keyword:
            raise ValueError("keyword is required")
        limit = max(1, min(int(limit), ISSUER_BOND_LIMIT))
        client = self._client()
        try:
            raw = client.search(keyword, page_size=limit)
        finally:
            client.close()
        issuer_rows = (raw.get("comInfoWithScore") or {}).get("results") or []
        bond_rows = (raw.get("onshoreBondWithScore") or {}).get("results") or []
        issuers, seen_issuers = [], set()
        for row in issuer_rows:
            identity = issuer_identity(row)
            key = identity["com_uni_code"] or identity["full_name"]
            if not identity["full_name"] or key in seen_issuers:
                continue
            seen_issuers.add(key)
            issuers.append(identity)
        bonds, seen_codes, unrecognized = [], set(), []
        for row in bond_rows:
            identity = bond_identity(row)
            if identity is None:
                name = _clean_name(row.get("bondShortName") or row.get("bondFullName") or row.get("bondCode"))
                unrecognized.append({
                    "input": name, "code": row.get("bondCode"),
                    "reason": "不在境内债券范围（转债/ABS/境外债或无统一编码）",
                })
                continue
            if identity["bond_code"] in seen_codes:
                continue
            seen_codes.add(identity["bond_code"])
            bonds.append(identity)
        # Same short name on several codes needs an explicit human choice.
        by_name: dict[str, list[str]] = defaultdict(list)
        for bond in bonds:
            by_name[bond["short_name"]].append(bond["bond_code"])
        ambiguous = []
        for name, codes in by_name.items():
            if len(codes) > 1:
                ambiguous.append({"short_name": name, "codes": sorted(codes),
                                  "candidates": [b for b in bonds if b["bond_code"] in codes]})
        return {
            "keyword": keyword,
            "issuers": issuers,
            "bonds": bonds,
            "ambiguous": ambiguous,
            "unrecognized": unrecognized,
            "truncated": len(bond_rows) >= limit,
            "limit": limit,
        }

    def search_issuers_only(self, keyword: str, *, limit: int = 20) -> dict:
        """Issuer suggestions only (keyword is never a bond-pool source).

        Maps only ``comInfoWithScore`` and filters out non-bond-issuing entities
        (``bondIssueStatus in (0, False)`` such as schools, museums, or equity-only firms).
        """
        keyword = (keyword or "").strip()
        if not keyword:
            raise ValueError("keyword is required")
        limit = max(1, min(int(limit), ISSUER_BOND_LIMIT))
        raw_limit = min(ISSUER_BOND_LIMIT, max(limit * 3, 100))
        client = self._client()
        try:
            raw = client.search(keyword, page_size=raw_limit)
        finally:
            client.close()
        issuer_rows = (raw.get("comInfoWithScore") or {}).get("results") or []
        issuers, seen = [], set()
        for row in issuer_rows:
            if row.get("bondIssueStatus") in (0, False):
                continue
            identity = issuer_identity(row)
            if not identity.get("full_name") or not identity.get("com_uni_code"):
                continue
            key = identity["com_uni_code"]
            if key in seen:
                continue
            seen.add(key)
            issuers.append(identity)
            if len(issuers) >= limit:
                break
        return {"keyword": keyword, "issuers": issuers[:limit], "limit": limit,
                "complete": len(issuer_rows) < raw_limit and len(issuers) <= limit}

    def search_issuer_bonds(self, issuer_full_name: str, com_uni_code: int, *,
                            limit: int = ISSUER_BOND_LIMIT,
                            local_by_code: dict | None = None,
                            valuations_by_code: dict | None = None,
                            coverage_by_code: dict | None = None,
                            filters: dict | None = None) -> dict:
        """Read the confirmed issuer's formal「流通中债券 → 债券明细」set.

        Delegates to :mod:`backend.app.providers.issuer_pool`, which reads the paged
        circulation-detail endpoint (``/onshore-bond-service/api/bond/circulation/bond/
        detail/page``) — never keyword search.  ``limit`` is accepted for interface
        compatibility; the formal endpoint is paged and read to completion.
        """
        from backend.app.providers.issuer_pool import search_issuer_bonds_formal
        return search_issuer_bonds_formal(
            self, issuer_full_name, com_uni_code,
            local_by_code=local_by_code, valuations_by_code=valuations_by_code,
            coverage_by_code=coverage_by_code, filters=filters or {},
        )

    def resolve_tokens(self, tokens: list[str], *, limit: int = ISSUER_BOND_LIMIT) -> dict:
        """Resolve pasted codes/short names into matched / ambiguous / unrecognized."""
        cleaned = []
        seen_upper: set[str] = set()
        for token in tokens:
            text = (token or "").strip()
            if text and text.upper() not in seen_upper:
                seen_upper.add(text.upper())
                cleaned.append(text)
        if not cleaned:
            raise ValueError("tokens are required")
        matched, ambiguous, unrecognized = [], [], []
        external_calls = 0
        for token in cleaned[:limit]:
            upper = token.upper()
            has_suffix = "." in upper
            bare = upper.split(".", 1)[0]
            try:
                external_calls += 1
                result = self.search(token, limit=limit)
            except Exception:
                unrecognized.append({"input": token, "reason": "DM 请求失败，未核实是否存在"})
                continue

            bare_result = None
            if has_suffix:
                # An explicit market suffix must match the complete code only: pasting
                # 240531.SH must never resolve to the same number on another market.
                candidates = [b for b in result["bonds"] if b["bond_code"].upper() == upper]
                if not candidates:
                    target_unrec = [
                        u for u in result["unrecognized"]
                        if str(u.get("code") or "").strip().upper() == upper
                    ]
                    if not result["bonds"] and not target_unrec:
                        try:
                            external_calls += 1
                            bare_result = self.search(bare, limit=limit)
                            candidates = [b for b in bare_result["bonds"] if b["bond_code"].upper() == upper]
                        except Exception:
                            unrecognized.append({"input": token, "reason": "DM 请求失败，未核实是否存在"})
                            continue
            else:
                # A bare number/name can be ambiguous across markets; surface candidates.
                same_code = [b for b in result["bonds"] if b["bond_code"].split(".")[0].upper() == upper]
                candidates = same_code or result["bonds"]
                if len(candidates) == 1 and not same_code:
                    # A keyword hit that is not the pasted code/name is not a resolution.
                    name_match = [b for b in result["bonds"] if normalize_name(b["short_name"]) == normalize_name(token)]
                    candidates = name_match

            if len(candidates) == 1:
                matched.append({**candidates[0], "input": token})
            elif len(candidates) > 1:
                ambiguous.append({"input": token, "candidates": candidates[:10]})
            else:
                # Never borrow an unrelated hit's reason: explain failure only from target matches.
                pool_bonds = list(result["bonds"]) + (list(bare_result["bonds"]) if bare_result else [])
                pool_unrec = list(result["unrecognized"]) + (list(bare_result["unrecognized"]) if bare_result else [])
                if has_suffix:
                    other_market = sorted({
                        b["bond_code"] for b in pool_bonds
                        if b["bond_code"].split(".")[0].upper() == bare and b["bond_code"].upper() != upper
                    })
                    target_unrec = [
                        u for u in pool_unrec
                        if str(u.get("code") or "").strip().upper() in (upper, bare)
                        or _clean_name(u.get("input")).upper() in (upper, bare)
                    ]
                    if target_unrec:
                        reason = "身份字段不足（缺少唯一编号或不在境内债券范围）"
                    elif other_market:
                        reason = f"市场不符（仅找到 {', '.join(other_market[:3])}，与目标市场 {upper.split('.', 1)[1]} 不符）"
                    elif result.get("truncated") or (bare_result and bare_result.get("truncated")):
                        reason = "搜索结果未取齐，请缩小关键词或使用主体搜索"
                    else:
                        reason = "DM 未命中该券码"
                else:
                    target_unrec = [
                        u for u in pool_unrec
                        if str(u.get("code") or "").strip().upper() == upper
                        or _clean_name(u.get("input")).upper() == upper
                    ]
                    if target_unrec:
                        reason = "身份字段不足（缺少唯一编号或不在境内债券范围）"
                    elif result.get("truncated"):
                        reason = "搜索结果未取齐，请缩小关键词或使用主体搜索"
                    else:
                        reason = "DM 未找到唯一匹配"
                unrecognized.append({"input": token, "reason": reason})
        return {
            "matched": matched,
            "ambiguous": ambiguous,
            "unrecognized": unrecognized,
            "bonds": [*matched, *(c for group in ambiguous for c in group["candidates"])],
            "external_calls": external_calls,
        }

    def enrich_bonds(self, bonds: list[dict]) -> list[dict]:
        """Enrich pasted/incomplete bonds with verified lifecycle & fundamental fields.

        Reuses the formal issuer detail snapshot cache (or reads ``read_issuer_detail``
        once per missing ``com_uni_code``), merging ONLY when ``bond_code``,
        ``com_uni_code`` and ``bond_uni_code`` all match.  Never copies ``issue_date``
        into ``interest_start`` or ``list_date``; unconfirmed fields remain ``None``.
        If no safe lifecycle start (``issue_date``, ``interest_start``, or ``list_date``)
        can be verified, marks ``fundamentals_status = "pending"`` (待核基本要素).
        """
        from backend.app.providers import issuer_pool

        by_issuer: dict[tuple[str, int], list[dict]] = defaultdict(list)
        for bond in bonds:
            has_start = any(bond.get(k) for k in ("issue_date", "interest_start", "list_date"))
            if has_start and bond.get("maturity_date"):
                bond.setdefault("fundamentals_status", "verified")
                continue
            issuer_name = _clean_name(bond.get("issuer_full_name") or bond.get("issuer"))
            com_uni = bond.get("com_uni_code")
            if issuer_name and isinstance(com_uni, int) and com_uni > 0:
                by_issuer[(issuer_name, com_uni)].append(bond)

        for (issuer_name, com_uni), group in by_issuer.items():
            try:
                client = self._client()
            except Exception:
                for bond in group:
                    bond["fundamentals_reason"] = "无法连接 DM，请检查授权后重试"
                continue
            try:
                detail = issuer_pool.read_issuer_detail(
                    client,
                    issuer_full_name=issuer_name,
                    com_uni_code=com_uni,
                    source_filters={"bondStatus": [issuer_pool.STATUS_ACTIVE, issuer_pool.STATUS_MATURED],
                                    "crossMarketDedupStatus": 0},
                    cache_key=f"enrich:{com_uni}:{issuer_name}",
                )
            except Exception:
                for bond in group:
                    bond["fundamentals_reason"] = "主体明细读取失败，请重试"
                continue
            finally:
                client.close()
            by_code: dict[str, dict] = {}
            for raw_row in detail.get("rows") or []:
                code = str(raw_row.get("bondCode") or "").strip().upper()
                if code:
                    by_code[code] = raw_row
            for bond in group:
                raw_row = by_code.get(str(bond.get("bond_code") or "").strip().upper())
                if not raw_row:
                    continue
                if bond.get("bond_uni_code") is not None and raw_row.get("bondUniCode") is not None:
                    if str(bond["bond_uni_code"]) != str(raw_row["bondUniCode"]):
                        continue
                if bond.get("com_uni_code") is not None and raw_row.get("comUniCode") is not None:
                    if str(bond["com_uni_code"]) != str(raw_row["comUniCode"]):
                        continue
                parts = tenor_parts(raw_row.get("remainingTenor"))
                issue_yi = number(raw_row.get("issueScale"))
                for dst_key, src_val in (
                    ("issue_date", raw_row.get("issueStartDate")),
                    ("interest_start", raw_row.get("interestStartDate")),
                    ("list_date", raw_row.get("listDate")),
                    ("maturity_date", raw_row.get("maturityDate")),
                    ("first_exercise_date", raw_row.get("exerciseDate")),
                    ("issue_tenor", raw_row.get("issueTenor")),
                    ("remaining_tenor", raw_row.get("remainingTenor")),
                ):
                    if not bond.get(dst_key) and isinstance(src_val, str) and src_val.strip():
                        bond[dst_key] = src_val.strip()
                if bond.get("issue_size_wan") is None and issue_yi is not None and issue_yi > 0:
                    bond["issue_size_wan"] = issue_yi * 10000.0
                if bond.get("callable_flag") is None:
                    bond["callable_flag"] = int(bool(parts["callable"]))
                if bond.get("perpetual_flag") is None:
                    bond["perpetual_flag"] = int(str(raw_row.get("remainingTenor") or "").strip().endswith("+N"))
                bond["fundamentals_source"] = "dm_circulation_bond_detail_page"

        for bond in bonds:
            has_start = any(bond.get(k) for k in ("issue_date", "interest_start", "list_date"))
            bond["fundamentals_status"] = "verified" if has_start else "pending"
        return bonds

    def business_probe(self, probe_code: str = "2228006.IB") -> dict:
        """A minimal read-only business query proving the session actually works.

        Cookies alone are not evidence: this runs one signed search and one one-day
        valuation read for a known liquid bond, and reports what came back. Used by the
        settings "test connection" so success means "authorized to read business data".
        """
        client = self._client()
        try:
            raw = client.search(probe_code, page_size=5)
            rows = (raw.get("onshoreBondWithScore") or {}).get("results") or []
            if not rows:
                raise DmError("API_SCHEMA_ERROR")
            target = exact_bond(probe_code, rows)
            today = date.today()
            start = (today - timedelta(days=20)).isoformat()
            end = today.isoformat()
            valuations, pages = collect_valuation(client, target, start, end, "中债", "全部")
            return {
                "ok": bool(valuations),
                "search_hits": len(rows),
                "target": target["bondCode"],
                "valuation_rows": len(valuations),
                "valuation_pages": pages,
                "window": [start, end],
            }
        finally:
            client.close()

    # -------------------------------------------------------------------- TET
    def transform_query(self, params: dict) -> dict:
        """Resolve the bond and split the window; no network calls here."""
        code = str(params.get("bondCode") or params.get("bond_code") or "").strip()
        start = str(params.get("start") or "")
        end = str(params.get("end") or "")
        date.fromisoformat(start), date.fromisoformat(end)  # fail fast on bad input
        if not code:
            raise ValueError("bondCode is required")
        if not start <= end:
            raise ValueError("start must not be after end")
        expected_dates = params.get("expected_dates")
        return {"bondCode": code, "start": start, "end": end, "windows": dm_windows(start, end),
                "expected_dates": list(expected_dates) if expected_dates is not None else None,
                "issue_size_wan": params.get("issue_size_wan"),
                "expected_com_uni_code": params.get("expected_com_uni_code"),
                "expected_bond_uni_code": params.get("expected_bond_uni_code")}

    def extract_raw(self, query: dict) -> Any:
        """Read DM over HTTP only. No files, no writes.

        Valuation evidence: for a window whose pagination completed with zero rows, the
        source has answered that no valuation exists in it (``explicit_empty``).  When a
        window returns rows for only some days, the dates without any row are confirmed
        individually with a single-day query: a clean zero-row answer is an explicit
        source-empty date, a schema/parse failure surfaces as a DmError so the runner
        aborts the bond instead of mistaking a failed extraction for an empty date.
        """
        def fetch(client: DmApiClient) -> dict:
            code = query["bondCode"]
            target = self._target_cache.get(code)
            if target is None:
                results = client.search(code).get("onshoreBondWithScore", {}).get("results")
                if not isinstance(results, list):
                    raise ValueError("DM 搜索结果格式异常")
                target = exact_bond(code, results)
                self._target_cache[code] = target
            identity = {key: target[key] for key in ("kind", "bondCode", "comUniCode", "bondUniCode")}
            trades: list[dict] = []
            valuations: list[dict] = []
            valuation_windows: list[dict] = []
            confirm_empty: dict[str, str] = {}
            expected_dates = query.get("expected_dates")
            val_page_size = 30 if self._transport is not None else 200
            for lo, hi in query["windows"]:
                trades.extend(collect_trades(client, identity, lo, hi, page_size=self.page_size))
                rows, pages = collect_valuation(client, target, lo, hi, "中债", "全部", page_size=val_page_size)
                valuations.extend(rows)
                if expected_dates is not None:
                    days = [day for day in expected_dates if lo <= day <= hi]
                else:
                    days = _weekdays(lo, hi)
                have = {str(r.get("valuationDate") or "") for r in rows}
                missing_days = [day for day in days if day not in have]
                if not rows:
                    # A complete, zero-row window explicitly confirms every requested
                    # trading day in it has no valuation (no extra requests needed).
                    for day in days:
                        confirm_empty[day] = "window_explicit_empty"
                elif missing_days:
                    # Confirm each unreturned date on its own so a silent partial
                    # extraction cannot be mistaken for "no valuation published".
                    for day in missing_days:
                        day_rows, _day_pages = collect_valuation(client, target, day, day, "中债", "全部")
                        if day_rows:
                            # The source does have data for the day after all: include it
                            # and treat the initial omission as an extraction inconsistency.
                            valuations.extend(day_rows)
                        else:
                            confirm_empty[day] = "single_day_explicit_empty"
                valuation_windows.append({
                    "start": lo, "end": hi, "requested": True, "response_received": True,
                    "pages": pages, "rows": len(rows),
                    "explicit_empty": len(rows) == 0,
                    "confirmed_empty_dates": sorted(confirm_empty),
                    "complete": True,
                })
            return {"target": target, "trades": trades, "trades_complete": True,
                    "valuations": valuations,
                    "valuation_windows": valuation_windows,
                    "confirmed_empty_dates": confirm_empty,
                    "valuation_query": {"start": query["start"], "end": query["end"]}}

        try:
            client = self._acquire_client()
        except DMAuthRequiredError:
            raise
        try:
            return fetch(client)
        except DmError as exc:
            if exc.code != "AUTH_EXPIRED":
                raise
            client = self._acquire_client(force=True)
            return fetch(client)

    def transform_data(self, raw: Any, query: dict) -> NormalizedBatch:
        target = raw["target"]
        # Identity conflict guard: confirmed issuer/bond unique ids must match the live
        # instrument target; any mismatch aborts before a row is produced (zero writes).
        expected_com = query.get("expected_com_uni_code")
        expected_bond = query.get("expected_bond_uni_code")
        if expected_com is not None and str(target.get("comUniCode")) != str(expected_com):
            raise ValueError("IDENTITY_CONFLICT_COM_UNI_CODE")
        if expected_bond is not None and str(target.get("bondUniCode")) != str(expected_bond):
            raise ValueError("IDENTITY_CONFLICT_BOND_UNI_CODE")
        code = target["bondCode"]
        market = code.split(".")[-1]
        batch = NormalizedBatch()

        batch.bonds.append({
            "bond_code": code,
            "short_name": target["name"],
            "issuer": target["issuer"],
            "market": market,
            "issue_method": None,
            "updated_at": _iso_now(),
        })

        # Valuations: one row per date (the table's PK is bond_code+trade_date). DM returns
        # both 到期 (valuationType=1) and 行权 (valuationType=2) rows for one date.  Keep
        # each basis's own remainingTenorYear; never copy one basis's tenor onto the other.
        # The recommended row (reliabilityType=1) is preferred as the display anchor.
        valuations_by_day: dict[str, dict] = {}
        valuation_states: dict[str, dict] = {}
        failed_dates: dict[str, str] = {}
        for row in raw["valuations"]:
            day = str(row.get("valuationDate") or "")
            if not day:
                raise ValueError("DM 估值缺少 valuationDate")
            kind = row.get("valuationType")
            bases = _valuation_basis_for_type(kind)
            if not bases:
                failed_dates[day] = "valuationType 解析失败"
                continue
            basis_states = valuation_states.setdefault(day, {})
            ytm = yte = None
            for basis in bases:
                state, value, reason = _cell_value_state(row, "valuationYield")
                # A basis present with a valid numeric value; a blank/-- value is the
                # source's explicit empty for that basis on that date.
                basis_states[basis] = {"state": state, "value": value, "reason": reason}
                if state == "extract_failed":
                    failed_dates[day] = reason or "valuationYield 提取失败"
                if basis == "YTM":
                    ytm = value if state == "valid" else None
                else:
                    yte = value if state == "valid" else None
            price_state, price_value, price_reason = _cell_value_state(row, "valuationNetPrice")
            if price_reason:
                failed_dates[day] = price_reason
            candidate = {
                "clean_price": price_value,
                "ytm_pct": ytm,
                "yte_pct": yte,
                "ytm_years": number(row.get("remainingTenorYear")) if ytm is not None else None,
                "yte_years": number(row.get("remainingTenorYear")) if yte is not None else None,
                "recommended": row.get("reliabilityType") == 1,
                "raw": row,
            }
            current = valuations_by_day.get(day)
            if current is None:
                valuations_by_day[day] = candidate
                continue
            # Merge the two option bases without cross-contaminating their tenors.
            if candidate["recommended"] and not current["recommended"]:
                anchor, other = candidate, current
            else:
                anchor, other = current, candidate
            for key in ("clean_price", "ytm_pct", "yte_pct", "ytm_years", "yte_years"):
                if anchor.get(key) is None and other.get(key) is not None:
                    anchor[key] = other[key]
            valuations_by_day[day] = anchor
        for day, value in sorted(valuations_by_day.items()):
            # A source row whose valuation fields are all explicitly empty has no usable
            # valuation: keep the state evidence and do not manufacture a valuation row
            # (never write zeros or empty placeholders).
            has_usable = any(value.get(key) is not None for key in ("clean_price", "ytm_pct", "yte_pct"))
            if not has_usable:
                continue
            raw_type = value["raw"].get("valuationType")
            if value["recommended"] and raw_type in (1, 2):
                preferred_basis = "YTM" if raw_type == 1 else "YTE"
            elif value["ytm_pct"] is not None:
                preferred_basis = "YTM"
            elif value["yte_pct"] is not None:
                preferred_basis = "YTE"
            else:
                preferred_basis = None
            tenor = value["ytm_years"] if preferred_basis == "YTM" else value["yte_years"]
            basis_states = valuation_states.setdefault(day, {})
            batch.dm_valuations.append({
                "bond_code": code,
                "trade_date": day,
                "clean_price": value["clean_price"],
                "ytm_pct": value["ytm_pct"],
                "yte_pct": value["yte_pct"],
                "tenor_years": tenor,
                "tenor_source": "DM 同日平台期限" if tenor is not None else None,
                "valuation_source": "DM 中债独立估值",
                "source_json": json.dumps({
                    "id": value["raw"].get("id"), "type": value["raw"].get("valuationType"),
                    "ytm_years": value["ytm_years"], "yte_years": value["yte_years"],
                    "basis_states": {basis: state.get("state") for basis, state in basis_states.items()},
                }, ensure_ascii=False),
                "imported_at": _iso_now(),
            })
        # Dates the source returned with explicit null valuation fields (no usable row)
        # and dates a completed window/day query confirmed empty are recorded as
        # source-empty rather than silently dropped or treated as failures.
        confirmed_empty = {
            str(day): str(reason) for day, reason in (raw.get("confirmed_empty_dates") or {}).items()
        }
        for day, states in valuation_states.items():
            if day not in failed_dates and states and all(
                entry.get("state") == "source_null" for entry in states.values()
            ) and not any(row["trade_date"] == day for row in batch.dm_valuations):
                confirmed_empty.setdefault(day, "source_null")
        valuation_windows = raw.get("valuation_windows") or []
        evidence = {
            "requested": bool(valuation_windows),
            "windows": valuation_windows,
            "date_states": {
                day: {basis: state.get("state") for basis, state in states.items()}
                for day, states in valuation_states.items()
            },
            "date_reasons": {
                day: next((state.get("reason") for state in states.values() if state.get("reason")), None)
                for day, states in valuation_states.items()
            },
            "confirmed_empty_dates": confirmed_empty,
            "failed_dates": sorted(failed_dates),
            "failed_reasons": failed_dates,
            "explicit_empty_windows": [w for w in valuation_windows if w.get("explicit_empty")],
            "has_source_answer": bool(valuation_windows),
            "source_complete": bool(valuation_windows) and all(w.get("complete") for w in valuation_windows),
            "trades_complete": bool(raw.get("trades_complete", True)),
        }
        batch.valuation_evidence = evidence

        # Trades: deterministic dedup hashes for same-second buckets, assigned once over the
        # whole bond (never per page or per window).
        trade_rows: list[dict] = []
        for row in raw["trades"]:
            stamp = str(row.get("issueTimeDisplay") or "")
            if not stamp:
                raise ValueError("DM 成交缺少 issueTimeDisplay")
            ytm, yte = number(row.get("ytm")), number(row.get("yte"))
            ytm_tenor, yte_tenor = normalize_platform_tenors(row.get("remainingTenor"))
            display = number(row.get("yield"))
            if display is None and (ytm is not None or yte is not None):
                display = ytm if ytm is not None else yte
            basis = _yield_basis(row, ytm, yte, display)
            # For a callable bond the displayed basis is YTE; for a plain bond YTM.  The
            # schema has one display_basis + display tenor pair.  Retain both basis tenors
            # in source_json so spread calculations use the matching basis tenor.  RAW
            # carries no matched source basis, so no tenor is assumed for it.
            if basis == "YTE":
                tenor = yte_tenor
            elif basis == "YTM":
                tenor = ytm_tenor
            else:
                tenor = None
            # DM volume is face volume in 100-unit lots encoded x10; the schema's
            # volume_wan is face amount in 万元, so divide by 10.  amount is turnover in
            # 万元 and is preserved separately in source_json.
            volume = number(row.get("volume"))
            amount = number(row.get("amount"))
            trade_rows.append({
                "bond_code": code,
                "trade_date": stamp[:10],
                "trade_time": stamp[11:19] if len(stamp) >= 19 else "00:00:00",
                "channel": str(row.get("priceSourceDisplay") or "DM"),
                "clean_price": number(row.get("netPrice")),
                "ytm_pct": ytm,
                "yte_pct": yte,
                "display_yield_pct": display,
                "yield_basis": basis,
                "tenor_years": tenor,
                "tenor_source": "DM 同日平台期限" if tenor is not None else None,
                # Schedule may be re-applied if another source sets the display basis.
                "volume_wan": volume / 10 if volume is not None else None,
                "price_flag": row.get("publicOffering"),
                "source_json": json.dumps({
                    "stamp": stamp, "channel": row.get("priceSourceDisplay"),
                    "tenor": row.get("remainingTenor"),
                    "volume": row.get("volume"), "amount": amount,
                    "ytm_years": ytm_tenor, "yte_years": yte_tenor,
                }, ensure_ascii=False),
                "imported_at": _iso_now(),
                # Private carriers for the exchange aggregation below; removed afterwards.
                "_channel": row.get("priceSourceDisplay"),
                "_volume": row.get("volume"),
                "_amount": row.get("amount"),
            })
        batch.dm_trades.extend(assign_dedup_hashes(trade_rows))
        for row in batch.dm_trades:
            for key in ("_channel", "_volume", "_amount"):
                row.pop(key, None)

        if market in ("SH", "SZ", "BJ"):
            batch.dm_exchange_daily.extend(exchange_daily_rows(code, trade_rows))

        # A DM_ONLY fallback balance needs a trusted issuance size.  The DM search payload
        # does not carry issue size; only the locally verified master record or a caller's
        # explicit trusted input may supply it.  Missing size stays unknown (no row).
        if self.channel_mode == "DM_ONLY":
            # Only an explicitly trusted caller-local issuance size (from the local
            # master record) may populate an approximate balance.  The DM search payload
            # has no issue size, and an old bogus issueSizeWan key is not trusted.
            size = query.get("issue_size_wan")
            if size is None:
                size = target.get("issue_size_wan")
            if size:
                days = sorted({row["trade_date"] for row in trade_rows}
                              | {row["trade_date"] for row in batch.dm_valuations})
                for day in days:
                    batch.historical_outstanding.append({
                        "bond_code": code,
                        "trade_date": day,
                        "outstanding_wan": float(size),
                        "is_approx": 1,
                        "source_label": "DM发行规模近似",
                        "imported_at": _iso_now(),
                    })

        return batch

def _iso_now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def clear_issuer_snapshot_cache() -> None:
    """Drop cached issuer detail snapshots (credential change / manual invalidation)."""
    try:
        from backend.app.services import issuer_snapshot
        issuer_snapshot.clear_issuer_snapshot_cache()
    except Exception:
        pass
