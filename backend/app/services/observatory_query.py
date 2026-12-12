from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections import defaultdict
from datetime import date
from typing import Any

from workflow.exercise_balance import attach_exercise_balance
from workflow.normalize import number as normalize_number


MARKETS = ("IB", "SH", "SZ", "BJ")
SORTS = {
    "face": "face_wan",
    "volume": "face_wan",
    "days": "trade_days",
    "turnover": "turnover_pct",
    "maturity": "maturity_date",
    "code": "bond_code",
    "name": "short_name",
}


def _json(value: str | None, fallback):
    if not value:
        return fallback
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def bond_meta(row: sqlite3.Row | dict, liquidity=None, coverage=None) -> dict[str, Any]:
    data = dict(row)
    code = data["bond_code"]
    extra = _json(data.get("extra_json"), {})
    history = _json(data.get("historical_terms_json"), [])
    if isinstance(history, dict):
        historical = history.get("historicalTerms", [])
        terms = history.get("terms", historical)
    else:
        historical = history
        terms = history
    result = {
        **extra,
        "id": code,
        "code": code,
        "bondCode": code,
        "name": data["short_name"],
        "shortName": data["short_name"],
        "issuer": data["issuer"],
        "issuerId": data["issuer"],
        "market": data["market"],
        "category": data.get("category"),
        "type": data.get("bond_type"),
        "bondType": data.get("bond_type"),
        "issueMethod": data.get("issue_method"),
        "issueDate": data.get("issue_date"),
        "interestStart": data.get("interest_start"),
        "activeFrom": data.get("interest_start") or data.get("issue_date"),
        "issueYear": (data.get("issue_date") or "")[:4] or None,
        "maturityDate": data.get("maturity_date"),
        "firstExerciseDate": data.get("first_exercise_date"),
        "issueSizeWan": data.get("issue_size_wan"),
        "termStructure": data.get("term_structure"),
        "structure": data.get("term_structure"),
        "callableFlag": bool(data.get("callable_flag")),
        "perpetualFlag": bool(data.get("perpetual_flag")),
        "cashflowFlag": bool(data.get("cashflow_flag")),
        "historicalTerms": historical,
        "terms": terms,
        "waves": _json(data.get("waves_json"), []),
        "updatedAt": data.get("updated_at"),
        "liquidity": liquidity or {"faceWan": 0, "tradeDays": 0, "turnoverPct": None},
        "coverage": coverage or {"hasApproxOutstanding": False, "missingWindInterbankDays": 0, "noTradeDays": 0},
    }
    result["coverageLabel"] = "DM 发行规模近似" if result["coverage"]["hasApproxOutstanding"] else "Wind 精确"
    return result


def _filters(params: dict) -> tuple[str, list]:
    clauses = []
    values: list = []
    search = str(params.get("search") or "").strip()
    if search:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        clauses.append("(bond_code LIKE ? ESCAPE '\\' OR short_name LIKE ? ESCAPE '\\' OR issuer LIKE ? ESCAPE '\\')")
        values.extend((like, like, like))
    for key, column in (("market", "market"), ("issuer", "issuer"), ("category", "category"), ("bond_type", "bond_type")):
        if params.get(key):
            clauses.append(f"{column}=?")
            values.append(params[key])
    exclude = params.get("exclude_ids") or []
    if exclude:
        clauses.append(f"bond_code NOT IN ({','.join('?' for _ in exclude)})")
        values.extend(exclude)
    ids = params.get("ids") or []
    if ids:
        clauses.append(f"bond_code IN ({','.join('?' for _ in ids)})")
        values.extend(ids)
    tenor_date = params.get("tenor_date")
    if tenor_date:
        tenor = "((julianday(maturity_date)-julianday(?))/365.2425)"
        if params.get("tenor_min") is not None:
            clauses.append(f"{tenor}>=?")
            values.extend((tenor_date, float(params["tenor_min"])))
        if params.get("tenor_max") is not None:
            clauses.append(f"{tenor}<=?")
            values.extend((tenor_date, float(params["tenor_max"])))
    start = params.get("sort_start") or "0001-01-01"
    end = params.get("sort_end") or "9999-12-31"
    coverage = params.get("coverage_filter")
    if coverage == "approx":
        clauses.append("EXISTS (SELECT 1 FROM historical_outstanding h WHERE h.bond_code=bonds.bond_code AND h.is_approx=1)")
    elif coverage == "missing_wind":
        clauses.append("market='IB' AND EXISTS (SELECT 1 FROM dm_valuations v WHERE v.bond_code=bonds.bond_code AND v.trade_date BETWEEN ? AND ? AND NOT EXISTS (SELECT 1 FROM wind_interbank_daily w WHERE w.bond_code=v.bond_code AND w.trade_date=v.trade_date))")
        values.extend((start, end))
    return (" WHERE " + " AND ".join(clauses) if clauses else ""), values


def query_basket(connection: sqlite3.Connection, params: dict, facets=None) -> dict:
    page = max(1, int(params.get("page") or 1))
    page_size = min(200, max(1, int(params.get("page_size") or 50)))
    start = params.get("sort_start") or "0001-01-01"
    end = params.get("sort_end") or "9999-12-31"
    where, values = _filters(params)
    total = connection.execute(f"SELECT count(*) FROM bonds{where}", values).fetchone()[0]
    metric = SORTS.get(params.get("sort_metric") or "face", "face_wan")
    direction = "ASC" if str(params.get("sort_dir") or "desc").lower() == "asc" else "DESC"
    nulls = "NULLS LAST" if metric in ("maturity_date", "turnover_pct") else ""
    sql = f"""
      WITH candidates AS MATERIALIZED (
        SELECT * FROM bonds{where}
      ), metrics AS (
        SELECT c.*,
          ((SELECT coalesce(sum(w.face_volume_wan),0) FROM wind_interbank_daily w
             WHERE w.bond_code=c.bond_code AND w.fetch_status='OK' AND w.trade_date BETWEEN :start AND :end)
           +(SELECT coalesce(sum(e.face_volume_wan),0) FROM dm_exchange_daily e
             WHERE e.bond_code=c.bond_code AND e.trade_date BETWEEN :start AND :end)) AS face_wan,
          ((SELECT count(*) FROM wind_interbank_daily w
             WHERE w.bond_code=c.bond_code AND w.fetch_status='OK' AND w.trade_date BETWEEN :start AND :end)
           +(SELECT count(*) FROM dm_exchange_daily e
             WHERE e.bond_code=c.bond_code AND e.trade_date BETWEEN :start AND :end)) AS trade_days,
          (SELECT count(*) FROM wind_interbank_daily w
             WHERE w.bond_code=c.bond_code AND w.fetch_status='NO_TRADE' AND w.trade_date BETWEEN :start AND :end) AS no_trade_days,
          EXISTS(SELECT 1 FROM historical_outstanding h WHERE h.bond_code=c.bond_code AND h.is_approx=1) AS has_approx,
          CASE WHEN c.market='IB' THEN
            (SELECT count(*) FROM dm_valuations v WHERE v.bond_code=c.bond_code AND v.trade_date BETWEEN :start AND :end
              AND NOT EXISTS(SELECT 1 FROM wind_interbank_daily w WHERE w.bond_code=v.bond_code AND w.trade_date=v.trade_date))
            ELSE 0 END AS missing_wind_days,
          (SELECT h.outstanding_wan FROM historical_outstanding h WHERE h.bond_code=c.bond_code AND h.trade_date<=:end ORDER BY h.trade_date DESC LIMIT 1) AS outstanding_wan
        FROM candidates c
      )
      SELECT *, CASE WHEN outstanding_wan>0 THEN face_wan*100.0/outstanding_wan ELSE NULL END AS turnover_pct
      FROM metrics ORDER BY {metric} {direction} {nulls}, bond_code ASC LIMIT :limit OFFSET :offset
    """
    # Named values for filters keep the aggregate SQL legible and injection-safe.
    named = {f"v{index}": value for index, value in enumerate(values)}
    named_where = where
    for index in range(len(values)):
        named_where = named_where.replace("?", f":v{index}", 1)
    sql = sql.replace(where, named_where, 1) if where else sql
    named.update({"start": start, "end": end, "limit": page_size, "offset": (page - 1) * page_size})
    rows = connection.execute(sql, named).fetchall()
    items = []
    for row in rows:
        data = dict(row)
        liquidity = {"faceWan": data["face_wan"], "tradeDays": data["trade_days"], "turnoverPct": data["turnover_pct"]}
        coverage = {"hasApproxOutstanding": bool(data["has_approx"]), "missingWindInterbankDays": data["missing_wind_days"], "noTradeDays": data["no_trade_days"]}
        items.append(bond_meta(data, liquidity, coverage))
    return {"total": total, "page": page, "page_size": page_size, "items": items, "facets": facets or get_facets(connection)}


def get_facets(connection: sqlite3.Connection) -> dict:
    categories = [row[0] for row in connection.execute("SELECT DISTINCT category FROM bonds WHERE category IS NOT NULL ORDER BY category")]
    types = [row[0] for row in connection.execute("SELECT DISTINCT bond_type FROM bonds WHERE bond_type IS NOT NULL ORDER BY bond_type")]
    return {"markets": list(MARKETS), "categories": categories, "bondTypes": types}


def get_meta(connection: sqlite3.Connection) -> dict:
    defaults = [row[0] for row in connection.execute("SELECT bond_code FROM bonds ORDER BY bond_code LIMIT 4")]
    items = []
    if defaults:
        rows = connection.execute(f"SELECT * FROM bonds WHERE bond_code IN ({','.join('?' for _ in defaults)}) ORDER BY bond_code", defaults)
        items = [bond_meta(row) for row in rows]
    bounds = connection.execute("SELECT min(trade_date),max(trade_date) FROM market_calendar").fetchone()
    observed = connection.execute("SELECT min(trade_date),max(trade_date) FROM dm_valuations").fetchone()
    registries = connection.execute("SELECT * FROM curve_registry ORDER BY family").fetchall()
    families = [row["family"] for row in registries]
    tenors = {}
    coverage = {}
    curve_items = []
    for family in families:
        values = [row[0] for row in connection.execute(
            "SELECT DISTINCT tenor_years FROM benchmark_curves b JOIN curve_registry r ON r.curve_id=b.curve_id WHERE r.family=? ORDER BY tenor_years", (family,)
        )]
        tenors[family] = values
        coverage[family] = connection.execute(
            "SELECT max(b.trade_date) FROM benchmark_curves b JOIN curve_registry r ON r.curve_id=b.curve_id WHERE r.family=?", (family,)
        ).fetchone()[0]
        for tenor in values:
            curve_items.append({"id": f"curve:{family}:{tenor:g}", "kind": "curve", "name": f"{family} {tenor:g}Y", "family": family, "tenor": tenor})
    return {
        "defaultIds": defaults,
        "defaultItems": items,
        "calendarBounds": {"first": bounds[0], "last": bounds[1]},
        "observationBounds": {"first": observed[0], "last": observed[1]},
        "curveFamilies": families,
        "curveTenors": tenors,
        "curveCoverage": coverage,
        "curveItems": curve_items,
        "facets": get_facets(connection),
    }


def list_issuers(connection: sqlite3.Connection, query: str, limit: int = 30) -> list[dict]:
    like = f"%{query.strip()}%"
    return [dict(row) for row in connection.execute(
        "SELECT issuer,count(*) AS bondCount FROM bonds WHERE (?='' OR issuer LIKE ?) GROUP BY issuer ORDER BY issuer LIMIT ?",
        (query.strip(), like, min(100, max(1, limit))),
    )]


def _source(table: str, code: str, day: str, label: str, raw: str | None) -> dict:
    digest = hashlib.sha256(f"{table}|{code}|{day}|{label}|{raw or ''}".encode()).hexdigest()
    return {"file": f"sqlite:///{table}/{code}/{day}", "sha256": digest, "来源": label, "raw": raw}


def _ref(base: dict, field: str, value) -> dict:
    return {**base, "字段": field, "值": value}


def _yield(value, basis: str, tenor, source: dict) -> dict | None:
    clean = normalize_number(value)
    if clean is None:
        return None
    return {"yieldPct": clean, "yieldBasis": basis, "tenor": tenor, "tenorYears": tenor, "tenorSource": "DM 同日平台期限" if tenor is not None else None, "spreadEligible": tenor is not None, "status": "source_observed", "sourceRefs": [source]}


def _trade_from_row(row: sqlite3.Row | dict) -> dict:
    data = dict(row)
    code, day = data["bond_code"], data["trade_date"]
    base = _source("dm_trades", code, day, data.get("channel") or "DM", data.get("source_json"))
    base.update({"时点": data.get("trade_time"), "渠道": data.get("channel"), "dedupHash": data.get("dedup_hash")})
    tenor = data.get("tenor_years")
    yields = [item for item in (_yield(data.get("ytm_pct"), "YTM", tenor, base), _yield(data.get("yte_pct"), "YTE", tenor, base)) if item]
    preferred = next((item for item in yields if item["yieldBasis"] == data.get("yield_basis")), yields[-1] if yields else {})
    return {
        "id": code, "date": day, "time": data.get("trade_time"), "kind": "trade",
        "basis": "DM 来源记录 · 净价", "price": normalize_number(data.get("clean_price")),
        "volumeWan": data.get("volume_wan"), "source": base, "sourceRefs": [base], "yields": yields,
        "priceFlag": data.get("price_flag"), **preferred,
    }


def _trade_summaries(connection: sqlite3.Connection, ids: list[str], start: str, end: str) -> list[dict]:
    placeholders = ",".join("?" for _ in ids)
    price_sql = f"""
      WITH ranked AS (
        SELECT bond_code,trade_date,clean_price,channel,source_json,
          row_number() OVER(PARTITION BY bond_code,trade_date ORDER BY clean_price) rn,
          count(*) OVER(PARTITION BY bond_code,trade_date) n,
          count(*) OVER(PARTITION BY bond_code,trade_date) trade_count
        FROM dm_trades WHERE bond_code IN ({placeholders}) AND trade_date BETWEEN ? AND ? AND clean_price IS NOT NULL
      ) SELECT bond_code,trade_date,avg(clean_price) price,max(trade_count) trade_count,max(channel) channel,max(source_json) source_json
        FROM ranked WHERE rn IN ((n+1)/2,(n+2)/2) GROUP BY bond_code,trade_date ORDER BY trade_date,bond_code
    """
    summaries = []
    for row in connection.execute(price_sql, [*ids, start, end]):
        data = dict(row)
        base = _source("dm_trades", data["bond_code"], data["trade_date"], data["channel"], data["source_json"])
        source = _ref(base, "netPrice", data["price"])
        summaries.append({"id": data["bond_code"], "date": data["trade_date"], "kind": "trade", "summaryMetric": "price", "tradeCount": data["trade_count"], "basis": "DM 来源记录 · 净价", "price": data["price"], "source": source, "sourceRefs": [source]})
    yield_sql = f"""
      WITH ranked AS (
        SELECT bond_code,trade_date,yield_basis,display_yield_pct,tenor_years,channel,source_json,
          row_number() OVER(PARTITION BY bond_code,trade_date,yield_basis ORDER BY display_yield_pct) rn,
          count(*) OVER(PARTITION BY bond_code,trade_date,yield_basis) n,
          avg(tenor_years) OVER(PARTITION BY bond_code,trade_date,yield_basis) mean_tenor
        FROM dm_trades WHERE bond_code IN ({placeholders}) AND trade_date BETWEEN ? AND ? AND display_yield_pct IS NOT NULL
      ) SELECT bond_code,trade_date,yield_basis,avg(display_yield_pct) yield_pct,avg(mean_tenor) tenor,max(channel) channel,max(source_json) source_json,count(*) trade_count
        FROM ranked WHERE rn IN ((n+1)/2,(n+2)/2) GROUP BY bond_code,trade_date,yield_basis
    """
    for row in connection.execute(yield_sql, [*ids, start, end]):
        data = dict(row)
        basis = data["yield_basis"] or "RAW"
        base = _source("dm_trades", data["bond_code"], data["trade_date"], data["channel"], data["source_json"])
        source = _ref(base, "displayYieldPct", data["yield_pct"])
        tenor = data["tenor"]
        summaries.append({"id": data["bond_code"], "date": data["trade_date"], "kind": "trade", "summaryMetric": "yield", "basis": f"DM 来源 · {basis}", "price": None, "yieldPct": data["yield_pct"], "yieldBasis": basis, "tenor": tenor, "tenorYears": tenor, "tenorSource": "DM 同日平台期限" if tenor is not None else None, "spreadEligible": tenor is not None, "source": source, "sourceRefs": [source], "tradeCount": connection.execute("SELECT count(*) FROM dm_trades WHERE bond_code=? AND trade_date=? AND yield_basis IS ?", (data["bond_code"], data["trade_date"], data["yield_basis"])).fetchone()[0]})
    return summaries


def _coverage_alerts(connection: sqlite3.Connection, ids: list[str], start: str, end: str) -> dict:
    approx, missing = [], []
    for code in ids:
        bond = connection.execute("SELECT market FROM bonds WHERE bond_code=?", (code,)).fetchone()
        if not bond:
            continue
        if connection.execute("SELECT 1 FROM historical_outstanding WHERE bond_code=? AND is_approx=1 LIMIT 1", (code,)).fetchone():
            approx.append({"bondCode": code, "reason": "DM 发行规模近似"})
        if bond[0] == "IB":
            rows = connection.execute(
                "SELECT v.trade_date FROM dm_valuations v WHERE v.bond_code=? AND v.trade_date BETWEEN ? AND ? AND NOT EXISTS(SELECT 1 FROM wind_interbank_daily w WHERE w.bond_code=v.bond_code AND w.trade_date=v.trade_date) ORDER BY v.trade_date",
                (code, start, end),
            ).fetchall()
            if rows:
                missing.append({"bondCode": code, "missingDays": len(rows), "firstDate": rows[0][0], "lastDate": rows[-1][0]})
    return {"approxOutstanding": approx, "missingWindInterbank": missing}


def get_selection(connection: sqlite3.Connection, params: dict) -> dict:
    ids = list(dict.fromkeys(params.get("ids") or []))
    start = params.get("start") or "0001-01-01"
    end = params.get("end") or "9999-12-31"
    details = bool(params.get("details"))
    if not ids:
        return {"observations": [], "quantities": [], "curveNodes": [], "curveTenors": {}, "calendar": {m: [] for m in MARKETS}, "closedCalendar": {m: [] for m in MARKETS}, "sourceRows": [], "coverageAlerts": {"approxOutstanding": [], "missingWindInterbank": []}, "selectedItems": []}
    placeholders = ",".join("?" for _ in ids)
    observations, source_rows = [], []
    quantities: dict[tuple[str, str], dict] = {}
    bonds = {row["bond_code"]: bond_meta(row) for row in connection.execute(f"SELECT * FROM bonds WHERE bond_code IN ({placeholders})", ids)}
    for row in connection.execute(f"SELECT * FROM dm_valuations WHERE bond_code IN ({placeholders}) AND trade_date BETWEEN ? AND ? ORDER BY trade_date,bond_code", [*ids, start, end]):
        data = dict(row)
        code, day = data["bond_code"], data["trade_date"]
        base = _source("dm_valuations", code, day, data["valuation_source"], data.get("source_json"))
        tenor = data.get("tenor_years")
        yields = [item for item in (_yield(data.get("ytm_pct"), "YTM", tenor, base), _yield(data.get("yte_pct"), "YTE", tenor, base)) if item]
        preferred = yields[-1] if yields else {}
        observation = {"id": code, "date": day, "kind": "valuation", "basis": data["valuation_source"], "price": normalize_number(data.get("clean_price")), "source": base, "sourceRefs": [base], "yields": yields, **preferred}
        observations.append(observation)
        source_rows.append({"代码": code, "日期": day, "口径": data["valuation_source"], **base, "净价": data.get("clean_price"), "YTM": data.get("ytm_pct"), "YTE": data.get("yte_pct")})
    for table, basis, price_field, face_field in (
        ("wind_interbank_daily", "Wind 日成交均价", "avg_price1", "volume_face10000"),
        ("dm_exchange_daily", "DM 日成交均价", "dm_daily_avg_price", "dm_daily_face"),
    ):
        for row in connection.execute(f"SELECT * FROM {table} WHERE bond_code IN ({placeholders}) AND trade_date BETWEEN ? AND ? ORDER BY trade_date,bond_code", [*ids, start, end]):
            data = dict(row)
            code, day = data["bond_code"], data["trade_date"]
            if data.get("fetch_status") == "NO_TRADE":
                continue
            base = _source(table, code, day, data["source_label"], data.get("source_json"))
            price = normalize_number(data.get("avg_clean_price"))
            face = data.get("face_volume_wan")
            if price is not None:
                source = _ref(base, price_field, price)
                observations.append({"id": code, "date": day, "kind": "dailySummary", "basis": basis, "price": price, "source": source, "sourceRefs": [source]})
            key = (code, day)
            quantity = quantities.setdefault(key, {"id": code, "date": day, "market": bonds.get(code, {}).get("market") or code.rsplit(".", 1)[-1], "sourceRefs": []})
            if face is not None:
                quantity["face"] = face
                quantity["sourceRefs"].append(_ref(base, face_field, face))
            if data.get("amount_wan") is not None:
                quantity["amount"] = data["amount_wan"]
                quantity["sourceRefs"].append(_ref(base, "amount1", data["amount_wan"]))
            if data.get("fetch_status"):
                quantity["fetchStatus"] = data["fetch_status"]
    for row in connection.execute(f"SELECT * FROM historical_outstanding WHERE bond_code IN ({placeholders}) AND trade_date BETWEEN ? AND ? ORDER BY trade_date,bond_code", [*ids, start, end]):
        data = dict(row)
        code, day = data["bond_code"], data["trade_date"]
        base = _source("historical_outstanding", code, day, data["source_label"], str(data.get("is_approx")))
        quantity = quantities.setdefault((code, day), {"id": code, "date": day, "market": bonds.get(code, {}).get("market") or code.rsplit(".", 1)[-1], "sourceRefs": []})
        quantity["balance"] = data["outstanding_wan"]
        quantity["isApprox"] = bool(data["is_approx"])
        quantity["sourceRefs"].append(_ref(base, "historical_outstanding", data["outstanding_wan"]))
    if details:
        raw = connection.execute(f"SELECT * FROM dm_trades WHERE bond_code IN ({placeholders}) AND trade_date BETWEEN ? AND ? ORDER BY trade_date,trade_time,bond_code", [*ids, start, end])
        observations.extend(_trade_from_row(row) for row in raw)
    else:
        observations.extend(_trade_summaries(connection, ids, start, end))
    calendar = {market: [] for market in MARKETS}
    closed = {market: [] for market in MARKETS}
    for row in connection.execute("SELECT market,trade_date,is_open FROM market_calendar WHERE trade_date BETWEEN ? AND ? ORDER BY trade_date", (start, end)):
        (calendar if row[2] else closed)[row[0]].append(row[1])
    family = params.get("family")
    curve_params: list = []
    curve_where = ""
    if family:
        curve_where = "WHERE r.family=?"
        curve_params.append(family)
    curve_nodes, curve_tenors = [], defaultdict(set)
    for row in connection.execute(f"SELECT r.family,b.* FROM benchmark_curves b JOIN curve_registry r ON r.curve_id=b.curve_id {curve_where} AND b.trade_date BETWEEN ? AND ? ORDER BY b.trade_date,r.family,b.tenor_years" if curve_where else "SELECT r.family,b.* FROM benchmark_curves b JOIN curve_registry r ON r.curve_id=b.curve_id WHERE b.trade_date BETWEEN ? AND ? ORDER BY b.trade_date,r.family,b.tenor_years", [*curve_params, start, end]):
        node = {"family": row["family"], "curveId": row["curve_id"], "date": row["trade_date"], "tenor": row["tenor_years"], "value": row["yield_pct"], "source": _source("benchmark_curves", row["curve_id"], row["trade_date"], row["family"], row["source_json"])}
        curve_nodes.append(node)
        curve_tenors[row["family"]].add(row["tenor_years"])
        source_rows.append({"曲线": row["family"], "日期": row["trade_date"], "期限": row["tenor_years"], "收益率": row["yield_pct"], **node["source"]})
    quantity_rows = sorted(quantities.values(), key=lambda row: (row["date"], row["id"]))
    for row in quantity_rows:
        for ref in row["sourceRefs"]:
            source_rows.append({"代码": row["id"], "日期": row["date"], "口径": "量能", **ref})
    open_days = set(calendar["IB"])
    closed_days = set(closed["IB"])
    selected_items = list(bonds.values())
    for item in selected_items:
        if item.get("firstExerciseDate"):
            attach_exercise_balance(item, [row for row in quantity_rows if row["id"] == item["id"]], open_days, closed_days, None)
    return {
        "observations": observations, "quantities": quantity_rows, "curveNodes": curve_nodes,
        "curveTenors": {key: sorted(value) for key, value in curve_tenors.items()}, "calendar": calendar,
        "closedCalendar": closed, "sourceRows": source_rows, "coverageAlerts": _coverage_alerts(connection, ids, start, end),
        "selectedItems": selected_items,
    }


def get_trades_page(connection: sqlite3.Connection, bond_code: str, start: str, end: str, page: int, page_size: int) -> dict:
    page = max(1, page)
    page_size = min(500, max(1, page_size))
    total = connection.execute("SELECT count(*) FROM dm_trades WHERE bond_code=? AND trade_date BETWEEN ? AND ?", (bond_code, start, end)).fetchone()[0]
    rows = connection.execute("SELECT * FROM dm_trades WHERE bond_code=? AND trade_date BETWEEN ? AND ? ORDER BY trade_date,trade_time,dedup_hash LIMIT ? OFFSET ?", (bond_code, start, end, page_size, (page - 1) * page_size))
    return {"total": total, "page": page, "page_size": page_size, "items": [_trade_from_row(row) for row in rows]}
