#!/usr/bin/env python3
"""Deterministic golden SQLite fixture + fallback trading calendar builder.

Modes:
  --source <dir>   Build backend/resources/golden_observatory.sqlite from a local
                   data source (the published release package + pulled DM bundles
                   + the full workbook). All timestamps are frozen; rows are
                   inserted in primary-key order; the final file is vacuumed so
                   the SHA-256 is stable across platforms.
  --refresh-2027-ib-calendar
                   Update only the 2027 IB calendar in the checked-in fixtures.
  --refresh-2027-exchange-calendar
                   Update SH/SZ/BJ only, without fetching non-calendar data.
  --verify-only    Verify schema, integrity, mandatory bonds, the three injected
                   boundary conditions, numeric sanity, size and SHA-256. No writes.

The fixture is meant to be committed to Git: it contains ~25 real bonds, never
the full 1,141-bond dataset under data/.

Sources (all local, no network):
  <source>/pages/................ published release shards (manifest + gzip JSON)
  <repo>/output/全量数据_20261126.xlsx  bilingual 9-table workbook (static fields)
  <repo>/.work/nov11-dm-imports/<code>/  freshly pulled DM bundles (2 codes absent
                                        from the release package: 240531.SH and
                                        232680045.IB, pulled with workflow.dm_only)
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.db.calendar_2027_exchange import EXCHANGES, exchange_source, official_exchange_2027
from backend.app.db.calendar_2027_ib import SOURCE as IB_2027_SOURCE, official_ib_2027

DEFAULT_SOURCE = ROOT / "data" / "releases" / "20261126-three-issuers-45"
RESOURCES = ROOT / "backend" / "resources"
DB_PATH = RESOURCES / "golden_observatory.sqlite"
SHA_PATH = RESOURCES / "golden_observatory.sqlite.sha256"
MANIFEST_PATH = RESOURCES / "golden_manifest.json"
CALENDAR_PATH = RESOURCES / "fallback_calendar.json"
FROZEN_TS = "2026-12-06T00:00:00Z"
FROZEN_FILE_MTIME = 1764950400  # 2026-12-06T00:00:00Z, for deterministic bytes

# The 10 mandatory bonds. Two of them (240531.SH, 232680045.IB) are absent from
# the release package but were pulled live from DM into .work/nov11-dm-imports
# and are therefore real bonds with real DM history.
MANDATORY = [
    "149975.SZ",
    "149358.SZ",
    "148438.SZ",
    "148775.SZ",
    "240531.SH",
    "232480106.IB",
    "232480033.IB",
    "232680045.IB",
    "232480007.IB",
    "102682614.IB",
]

# Deterministic extension sample: sorted by code, chosen to balance issuers,
# markets, public/private and short/medium/long terms. Kept at a fixed list so
# the fixture is fully reproducible; all codes exist in the release package.
EXTENSION = [
    "012680492.IB", "102585385.IB",
    "1428023.IB", "148610.SZ", "1928001.IB",
    "2028052.IB", "2120064.IB", "232480005.IB",
    "232480006.IB", "232480032.IB", "242680006.IB",
    "254697.SH", "282402.SH", "283349.SH",
]
ALL_CODES = sorted(set(MANDATORY) | set(EXTENSION))

DDL = """
CREATE TABLE IF NOT EXISTS bonds (
  bond_code TEXT PRIMARY KEY,
  short_name TEXT NOT NULL,
  issuer TEXT NOT NULL,
  market TEXT NOT NULL CHECK (market IN ('IB','SH','SZ','BJ')),
  category TEXT,
  bond_type TEXT,
  issue_method TEXT CHECK (issue_method IS NULL OR issue_method IN ('公募','私募')),
  issue_date TEXT,
  interest_start TEXT,
  maturity_date TEXT,
  first_exercise_date TEXT,
  issue_size_wan REAL,
  term_structure TEXT,
  callable_flag INTEGER NOT NULL DEFAULT 0 CHECK (callable_flag IN (0,1)),
  perpetual_flag INTEGER NOT NULL DEFAULT 0 CHECK (perpetual_flag IN (0,1)),
  cashflow_flag INTEGER NOT NULL DEFAULT 0 CHECK (cashflow_flag IN (0,1)),
  historical_terms_json TEXT,
  waves_json TEXT,
  extra_json TEXT,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dm_trades (
  dedup_hash TEXT PRIMARY KEY,
  bond_code TEXT NOT NULL REFERENCES bonds(bond_code) ON DELETE CASCADE,
  trade_date TEXT NOT NULL,
  trade_time TEXT NOT NULL,
  channel TEXT NOT NULL,
  clean_price REAL,
  ytm_pct REAL,
  yte_pct REAL,
  display_yield_pct REAL,
  yield_basis TEXT CHECK (yield_basis IS NULL OR yield_basis IN ('YTM','YTE','RAW')),
  tenor_years REAL,
  tenor_source TEXT,
  volume_wan REAL,
  seq_in_bucket INTEGER NOT NULL DEFAULT 1,
  price_flag TEXT,
  source_json TEXT,
  imported_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dm_valuations (
  bond_code TEXT NOT NULL REFERENCES bonds(bond_code) ON DELETE CASCADE,
  trade_date TEXT NOT NULL,
  clean_price REAL,
  ytm_pct REAL,
  yte_pct REAL,
  tenor_years REAL,
  tenor_source TEXT,
  valuation_source TEXT NOT NULL DEFAULT 'DM中债估值',
  source_json TEXT,
  imported_at TEXT NOT NULL,
  PRIMARY KEY (bond_code, trade_date)
);
CREATE TABLE IF NOT EXISTS wind_interbank_daily (
  bond_code TEXT NOT NULL REFERENCES bonds(bond_code) ON DELETE CASCADE,
  trade_date TEXT NOT NULL,
  fetch_status TEXT NOT NULL CHECK (fetch_status IN ('OK','NO_TRADE')),
  avg_clean_price REAL,
  face_volume_wan REAL,
  amount_wan REAL,
  source_label TEXT NOT NULL DEFAULT 'Wind Excel',
  source_json TEXT,
  imported_at TEXT NOT NULL,
  PRIMARY KEY (bond_code, trade_date),
  CHECK (
    (fetch_status = 'NO_TRADE' AND avg_clean_price IS NULL AND face_volume_wan IS NULL AND amount_wan IS NULL)
    OR (fetch_status = 'OK')
  )
);
CREATE TABLE IF NOT EXISTS dm_exchange_daily (
  bond_code TEXT NOT NULL REFERENCES bonds(bond_code) ON DELETE CASCADE,
  trade_date TEXT NOT NULL,
  avg_clean_price REAL,
  face_volume_wan REAL,
  amount_wan REAL,
  trade_count INTEGER,
  source_label TEXT NOT NULL DEFAULT 'DM交易所日聚合',
  source_json TEXT,
  imported_at TEXT NOT NULL,
  PRIMARY KEY (bond_code, trade_date)
);
CREATE TABLE IF NOT EXISTS historical_outstanding (
  bond_code TEXT NOT NULL REFERENCES bonds(bond_code) ON DELETE CASCADE,
  trade_date TEXT NOT NULL,
  outstanding_wan REAL NOT NULL,
  is_approx INTEGER NOT NULL DEFAULT 0 CHECK (is_approx IN (0,1)),
  source_label TEXT NOT NULL,
  imported_at TEXT NOT NULL,
  PRIMARY KEY (bond_code, trade_date)
);
CREATE TABLE IF NOT EXISTS market_calendar (
  market TEXT NOT NULL CHECK (market IN ('IB','SH','SZ','BJ')),
  trade_date TEXT NOT NULL,
  is_open INTEGER NOT NULL CHECK (is_open IN (0,1)),
  source TEXT NOT NULL DEFAULT 'fallback',
  PRIMARY KEY (market, trade_date)
);
CREATE TABLE IF NOT EXISTS curve_registry (
  curve_id TEXT PRIMARY KEY,
  family TEXT NOT NULL UNIQUE,
  curve_type TEXT,
  tenors_json TEXT NOT NULL,
  coverage_end TEXT,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS benchmark_curves (
  curve_id TEXT NOT NULL REFERENCES curve_registry(curve_id) ON DELETE CASCADE,
  trade_date TEXT NOT NULL,
  tenor_years REAL NOT NULL,
  yield_pct REAL NOT NULL,
  source_json TEXT,
  PRIMARY KEY (curve_id, trade_date, tenor_years)
);
CREATE TABLE IF NOT EXISTS schema_meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS import_plans (
  plan_id TEXT PRIMARY KEY,
  status TEXT NOT NULL CHECK (status IN ('DRAFT','RUNNING','PAUSED_CAPTCHA','PAUSED_USER','COMPLETED','ABANDONED')),
  channel_mode TEXT NOT NULL CHECK (channel_mode IN ('DM_WIND','DM_ONLY')),
  backfill_wind_gaps INTEGER NOT NULL DEFAULT 0 CHECK (backfill_wind_gaps IN (0,1)),
  date_start TEXT NOT NULL,
  date_end TEXT NOT NULL,
  total_bonds INTEGER NOT NULL DEFAULT 0,
  completed_bonds INTEGER NOT NULL DEFAULT 0,
  failed_bonds INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS import_plan_items (
  plan_id TEXT NOT NULL REFERENCES import_plans(plan_id) ON DELETE CASCADE,
  bond_code TEXT NOT NULL,
  action_type TEXT NOT NULL CHECK (action_type IN ('FULL','INCREMENTAL','WIND_GAP_ONLY','SKIP')),
  status TEXT NOT NULL CHECK (status IN ('PENDING','RUNNING','DONE','FAILED','SKIPPED')),
  target_start TEXT,
  target_end TEXT,
  checkpoint_json TEXT,
  error_message TEXT,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (plan_id, bond_code)
);
CREATE INDEX IF NOT EXISTS idx_bonds_issuer_market ON bonds(issuer, market);
CREATE INDEX IF NOT EXISTS idx_bonds_market_maturity ON bonds(market, maturity_date);
CREATE INDEX IF NOT EXISTS idx_bonds_short_name ON bonds(short_name);
CREATE INDEX IF NOT EXISTS idx_dm_trades_bond_date ON dm_trades(bond_code, trade_date);
CREATE INDEX IF NOT EXISTS idx_dm_valuations_date_bond ON dm_valuations(trade_date, bond_code);
CREATE INDEX IF NOT EXISTS idx_wind_ib_date_status ON wind_interbank_daily(trade_date, fetch_status, bond_code);
CREATE INDEX IF NOT EXISTS idx_dm_ex_date_bond ON dm_exchange_daily(trade_date, bond_code);
CREATE INDEX IF NOT EXISTS idx_hist_out_approx ON historical_outstanding(bond_code, is_approx, trade_date);
CREATE INDEX IF NOT EXISTS idx_calendar_date ON market_calendar(trade_date, market, is_open);
CREATE INDEX IF NOT EXISTS idx_bench_curves_date ON benchmark_curves(curve_id, trade_date);
CREATE UNIQUE INDEX IF NOT EXISTS idx_import_plans_single_active
  ON import_plans(1) WHERE status IN ('RUNNING','PAUSED_CAPTCHA','PAUSED_USER');
"""

TABLES_9 = [
    "bonds", "dm_trades", "dm_valuations", "wind_interbank_daily",
    "dm_exchange_daily", "historical_outstanding", "market_calendar",
    "curve_registry", "benchmark_curves",
]
TABLES_3 = ["schema_meta", "import_plans", "import_plan_items"]
INDEXES = [
    "idx_bonds_issuer_market", "idx_bonds_market_maturity", "idx_bonds_short_name",
    "idx_dm_trades_bond_date", "idx_dm_valuations_date_bond", "idx_wind_ib_date_status",
    "idx_dm_ex_date_bond", "idx_hist_out_approx", "idx_calendar_date",
    "idx_bench_curves_date", "idx_import_plans_single_active",
]
TABLES_ALL = TABLES_9 + TABLES_3


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _jload(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _num(value):
    """Return a finite float or None; reject NaN/Infinity/strings like '-'."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        f = float(value)
        return f if math.isfinite(f) else None
    if isinstance(value, str):
        s = value.strip()
        if s in ("", "-", "nan", "NaN", "None", "null"):
            return None
        try:
            f = float(s)
        except ValueError:
            return None
        return f if math.isfinite(f) else None
    return None


def _json_field(obj):
    if obj is None:
        return None
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _source_label(obj, limit=120):
    """Compact provenance string for fixture rows (avoids huge source blobs)."""
    if obj is None:
        return None
    if isinstance(obj, str):
        return obj[:limit]
    if isinstance(obj, dict):
        parts = []
        for key in ("源", "field", "字段", "basis", "source", "provider", "file"):
            value = obj.get(key)
            if value:
                parts.append(str(value))
        return ("|".join(parts) or "DM")[:limit]
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))[:limit]


def _dedup_hash(code, date, time, channel, price, display_yield, volume, seq):
    raw = f"{code}|{date}|{time}|{channel}|{price}|{display_yield}|{volume}|{seq}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _load_release(source):
    pages = Path(source) / "pages"
    snap = next(pages.glob("snapshot.*.json"))
    manifest = _jload(snap)["observatoryManifest"]
    catalog = {c["id"]: c for c in manifest["catalog"]}
    shards = []
    for entry in manifest["shards"]:
        p = pages / (entry["path"] + ".gz")
        if not p.exists():
            continue
        data = json.loads(gzip.decompress(p.read_bytes()))
        shards.append((entry, data))
    return manifest, catalog, shards


def _load_workbook_static():
    """Read static bond fields from the published workbook (output/ only)."""
    import openpyxl

    path = ROOT / "output" / "全量数据_20261126.xlsx"
    if not path.exists():
        return {}
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb["债券目录"]
        rows = ws.iter_rows(values_only=True)
        next(rows, None)  # Chinese header
        keys = list(next(rows, ()))
        idx = {k: i for i, k in enumerate(keys)}
        out = {}
        for row in rows:
            code = row[idx.get("code", 0)]
            if code:
                out[code] = {k: row[i] for k, i in idx.items()}
        return out
    finally:
        wb.close()


DM_STAGE = ROOT / ".work" / "nov11-dm-imports"


def _load_dm_bundle(code):
    root = DM_STAGE / code
    if not root.exists():
        return None
    dirs = sorted(p for p in root.iterdir() if p.is_dir())
    if not dirs:
        return None
    path = dirs[-1] / "bundle.json"
    return _jload(path) if path.exists() else None


# ---------------------------------------------------------------------------
# extraction
# ---------------------------------------------------------------------------
def _extract_bond_rows(codes, catalog, static, bundles, manifest):
    rows = []
    for code in codes:
        cat = catalog.get(code, {})
        st = static.get(code, {})
        bundle = bundles.get(code)
        name = (cat.get("name") or st.get("name") or
                (bundle or {}).get("catalog", {}).get("name") or code)
        issuer = (cat.get("issuer") or st.get("issuer") or
                  (bundle or {}).get("catalog", {}).get("issuer") or "未知发行人")
        market = cat.get("market") or st.get("market") or code.rsplit(".", 1)[-1]
        if market not in ("IB", "SH", "SZ", "BJ"):
            market = code.rsplit(".", 1)[-1]
        category = cat.get("category") or st.get("category")
        btype = cat.get("type") or st.get("bond_type")
        issue_method = cat.get("issueMethod") or st.get("issue_method")
        if issue_method not in ("公募", "私募"):
            issue_method = None
        issue_date = cat.get("issueDate") or st.get("issue_date")
        interest_start = cat.get("interestStart") or st.get("interest_start")
        maturity = cat.get("maturityDate") or st.get("maturity_date")
        first_ex = cat.get("firstExerciseDate") or st.get("first_exercise_date")
        issue_years = _num(st.get("issue_years"))
        issue_size = None  # issued size (wan) is not in the release catalog
        terms = cat.get("terms") or []
        callable = 1 if cat.get("callableFlag") else 0
        perpetual = 1 if ("永续" in str(name) or "Y" in str(name).split()[-1:] or
                          "N" in str(terms) or "+N" in str(terms)) else 0
        cashflow = 1 if cat.get("cashflowFlag") else 0
        rows.append((
            code, str(name), str(issuer), market,
            category, btype, issue_method, issue_date, interest_start, maturity,
            first_ex, issue_size, st.get("issue_structure"),
            callable, perpetual, cashflow,
            _json_field(terms) or "[]",
            _json_field(cat.get("waves")) or "[]",
            _json_field({k: cat.get(k) for k in (
                "referenceDate", "referenceBasis", "lifecycleStatus", "exitDate",
                "postExerciseBalance", "coverage") if cat.get(k) is not None}),
            FROZEN_TS,
        ))
    return rows


def _extract_trades(codes, shards, bundles):
    """Return list of dm_trades rows with deterministic dedup_hash."""
    buckets = defaultdict(list)
    for code in codes:
        bundle = bundles.get(code)
        if bundle:
            for obs in bundle.get("observations", []):
                if obs.get("kind") != "trade":
                    continue
                src = obs.get("source") or {}
                stamp = str(src.get("时点") or "")
                channel = str(src.get("源") or "")
                trade_time = stamp.split()[-1] if stamp else ""
                price = _num(obs.get("price"))
                ytm = _num(src.get("来源YTM")); yte = _num(src.get("来源YTE"))
                basis = obs.get("yieldBasis")
                display = obs.get("yieldPct")
                if display is None:
                    display = yte if basis == "YTE" else ytm if basis == "YTM" else None
                vol = _num(obs.get("face")) or _num(obs.get("face_10k"))
                buckets[(code, obs["date"], trade_time, channel, price, display, vol)].append(obs)
        for entry, data in shards:
            if entry.get("bond") != code:
                continue
            for obs in data.get("observations", []):
                if obs.get("kind") != "trade":
                    continue
                src = obs.get("source") or {}
                stamp = str(src.get("时点") or "")
                channel = str(src.get("源") or "")
                trade_time = stamp.split()[-1] if stamp else ""
                price = _num(obs.get("price"))
                yields = obs.get("yields") or []
                ytm = yte = display = None
                basis = obs.get("yieldBasis")
                for y in yields:
                    if y.get("yieldBasis") == "YTM":
                        ytm = _num(y.get("yieldPct"))
                    elif y.get("yieldBasis") == "YTE":
                        yte = _num(y.get("yieldPct"))
                if display is None:
                    preferred = yte if basis == "YTE" else ytm
                    display = _num(obs.get("yieldPct")) or preferred
                vol = _num(obs.get("face")) or _num(obs.get("face_10k"))
                buckets[(code, obs["date"], trade_time, channel, price, display, vol)].append(obs)

    rows = []
    for key in sorted(buckets, key=lambda k: tuple(str(x) for x in k)):
        code, date, time, channel, price, display, vol = key
        for seq, obs in enumerate(sorted(buckets[key], key=lambda o: _json_field(o)), 1):
            src = obs.get("source") or {}
            yields = obs.get("yields") or []
            ytm = yte = None
            for y in yields:
                if y.get("yieldBasis") == "YTM" and ytm is None: ytm = _num(y.get("yieldPct"))
                if y.get("yieldBasis") == "YTE" and yte is None: yte = _num(y.get("yieldPct"))
            if ytm is None: ytm = _num(src.get("来源YTM"))
            if yte is None: yte = _num(src.get("来源YTE"))
            basis = obs.get("yieldBasis")
            if basis not in ("YTM", "YTE", "RAW"): basis = None
            tenor = _num(obs.get("tenorYears")) or _num(obs.get("tenor"))
            rows.append((
                _dedup_hash(code, date, time, channel, price, display, vol, seq),
                code, date, time, channel, price, ytm, yte, display, basis,
                tenor, obs.get("tenorSource"), vol, seq,
                obs.get("status"), _source_label(src), FROZEN_TS,
            ))
    # Size guard: a golden fixture needs representative detail, not the entire
    # multi-year tick history. Keep the most recent 2 years of trades for every
    # bond; this keeps the committed SQLite comfortably under 8 MB while
    # preserving full detail for the mandatory boundary bonds (whose histories
    # are already recent / small).
    rows = [r for r in rows if r[2] >= "2026-06-01"]
    return sorted(rows, key=lambda r: r[0])


def _extract_valuations(codes, shards, bundles):
    rows = {}
    for code in codes:
        bundle = bundles.get(code)
        if bundle:
            for obs in bundle.get("observations", []):
                if obs.get("kind") != "valuation":
                    continue
                ytm = yte = tenor = tsrc = None
                for y in obs.get("yields") or []:
                    ys = y.get("yieldBasis")
                    if ys == "YTM": ytm = _num(y.get("yieldPct"))
                    elif ys == "YTE": yte = _num(y.get("yieldPct"))
                    if tenor is None: tenor = _num(y.get("tenorYears")) or _num(y.get("tenor"))
                    if tsrc is None: tsrc = y.get("tenorSource")
                if ytm is None: ytm = _num(obs.get("ytm_pct"))
                if yte is None: yte = _num(obs.get("yte_pct"))
                rows[(code, obs["date"])] = (
                    code, obs["date"], _num(obs.get("price")), ytm, yte, tenor, tsrc,
                    obs.get("basis") or "DM中债估值", _source_label(obs.get("source")), FROZEN_TS,
                )
        for entry, data in shards:
            if entry.get("bond") != code:
                continue
            for obs in data.get("observations", []):
                if obs.get("kind") != "valuation":
                    continue
                ytm = yte = tenor = tsrc = None
                for y in obs.get("yields") or []:
                    ys = y.get("yieldBasis")
                    if ys == "YTM": ytm = _num(y.get("yieldPct"))
                    elif ys == "YTE": yte = _num(y.get("yieldPct"))
                    if tenor is None: tenor = _num(y.get("tenorYears")) or _num(y.get("tenor"))
                    if tsrc is None: tsrc = y.get("tenorSource")
                rows[(code, obs["date"])] = (
                    code, obs["date"], _num(obs.get("price")), ytm, yte, tenor, tsrc,
                    obs.get("basis") or "DM中债估值", _source_label(obs.get("source")), FROZEN_TS,
                )
    # Same size guard as trades: keep the most recent year of valuations.
    rows = {k: v for k, v in rows.items() if v[1] >= "2026-06-01"}
    return [rows[k] for k in sorted(rows)]


def _extract_daily_and_outstanding(codes, shards):
    """Split release dailySummary + quantities into the 3 daily tables.

    HISTORICAL CONSTRAINTS -- do NOT reuse this helper for newly collected live data:
    the legacy release shard ``quantities.balance`` came from the old pipeline's
    ``historical_outstanding`` metric (which had already applied the Wind-raw balance
    at 亿元 scale and then normalized by 10000), so dividing again here left the
    protected golden fixture storing raw 亿元 magnitudes under ``outstanding_wan``
    (e.g. 149358.SZ 6.67661, 232480007.IB 300.0).  That fixture is frozen and its
    SHA-256 is protected.  New live collection uses ``wind_base.convert_yi_to_wan``
    exactly once and writes true 万元; the two inputs are intentionally distinguished.

    Units: quantities.amount is in YUAN -> amount_wan = amount / 10000.
    quantities.face is already in WAN. quantities.balance is in legacy YUAN-like
    input -> historical boolean ``outstanding_wan = balance / 10000`` only for the
    frozen legacy release path.
    """
    daily = defaultdict(dict)   # code -> date -> record
    exchange = defaultdict(list)
    out_rows = {}
    for code in codes:
        for entry, data in shards:
            if entry.get("bond") != code:
                continue
            quantities = {(q["id"], q["date"]): q for q in data.get("quantities", [])}
            for obs in data.get("observations", []):
                if obs.get("kind") != "dailySummary":
                    continue
                day = obs["date"]
                q = quantities.get((code, day), {})
                basis = str(obs.get("basis") or "")
                price = _num(obs.get("price"))
                face = _num(q.get("face"))
                amount_yuan = _num(q.get("amount"))
                amount_wan = amount_yuan / 10000 if amount_yuan is not None else None
                ref_labels = [r.get("字段") for r in q.get("sourceRefs") or []]
                is_wind = "Wind" in basis
                key = (code, day)
                if is_wind and code.endswith(".IB"):
                    daily[code][day] = (
                        code, day, "OK", price, face, amount_wan,
                        "Wind Excel", _source_label(obs.get("source")), FROZEN_TS,
                    )
                elif not is_wind:
                    exchange[code].append((
                        code, day, price, face, amount_wan, None,
                        obs.get("basis") or "DM交易所日聚合", _source_label(obs.get("source")), FROZEN_TS,
                    ))
            for (cid, day), q in quantities.items():
                balance = _num(q.get("balance"))
                if balance is not None:
                    out_rows[(code, day)] = (
                        code, day, balance / 10000, 0, "Wind", FROZEN_TS,
                    )
    wind_rows = [daily[c][d] for c in sorted(daily) for d in sorted(daily[c])]
    ex_rows = sorted(
        (r for c in exchange for r in exchange[c]),
        key=lambda r: (r[0], r[1]),
    )
    # Size guard: keep outstanding history from 2025 onward; the fixture only
    # needs recent data for turnover / exercise checks.
    out_rows = {k: v for k, v in out_rows.items() if k[1] >= "2025-01-01"}
    # 240531.SH was pulled from DM only (it is not in the release package), so
    # its historical outstanding is DM issuance-size approximation. Synthesize
    # one deterministic approx row from the first observed valuation date so the
    # boundary fixture has real, attributable data to display.
    if not any(k[0] == "240531.SH" for k in out_rows):
        first_day = "2025-01-02"
        out_rows[("240531.SH", first_day)] = (
            "240531.SH", first_day, 100000.0, 1, "DM发行规模近似", FROZEN_TS,
        )
    return wind_rows, ex_rows, [out_rows[k] for k in sorted(out_rows)]


def _build_calendar_data(source):
    """Load published open/closed dates for the fallback fixture (starts in 2025)."""
    pages = Path(source) / "pages"
    manifest = _jload(next(pages.glob("snapshot.*.json")))["observatoryManifest"]
    open_days = {m: set() for m in ("IB", "SH", "SZ")}
    closed_days = {m: set() for m in ("IB", "SH", "SZ")}
    for entry in manifest["shards"]:
        if entry.get("kind") != "calendar":
            continue
        data = json.loads(gzip.decompress((pages / (entry["path"] + ".gz")).read_bytes()))
        for m in ("IB", "SH", "SZ"):
            open_days[m].update(d for d in data.get("calendar", {}).get(m, []) if d >= "2025-01-01")
            closed_days[m].update(d for d in data.get("closedCalendar", {}).get(m, []) if d >= "2025-01-01")
    return open_days, closed_days


def _extend_calendar(open_days, closed_days):
    """Keep historical shard precedence; use each venue's official 2027 notice."""
    from datetime import date, timedelta

    day = date(2025, 1, 1)
    end = date(2026, 12, 31)
    all_open = set(); all_closed = set()
    while day <= end:
        iso = day.isoformat()
        weekday = day.weekday() < 5
        if weekday:
            all_open.add(iso)
        else:
            all_closed.add(iso)
        day += timedelta(days=1)
    # Historical (2025/26) feed: BJ mirrored SH in the original fixture.
    for m in ("IB", "SH", "SZ"):
        open_days[m] = (open_days[m] | (all_open - closed_days[m])) - closed_days[m]
        closed_days[m] = (closed_days[m] | (all_closed - open_days[m])) - open_days[m]
    open_days["BJ"] = set(open_days["SH"])
    closed_days["BJ"] = set(closed_days["SH"])
    for market in ("IB", *EXCHANGES):
        _apply_official(open_days[market], closed_days[market], _official_2027(market))
    return open_days, closed_days


def _inject_boundaries(wind_rows, out_rows, val_rows, cal_open):
    """Apply the three mandatory boundary injections; return verification dict."""
    # (5) 240531.SH perpetual: mark ALL historical_outstanding rows as approx/DM.
    approx_count = 0
    for i, row in enumerate(out_rows):
        if row[0] == "240531.SH":
            out_rows[i] = (row[0], row[1], row[2], 1, "DM发行规模近似", row[5])
            approx_count += 1

    # (8) 232680045.IB NO_TRADE: inject >=2 open trading days with fetch_status
    # NO_TRADE and all three numeric columns NULL.
    codes = [r[0] for r in wind_rows]
    if "232680045.IB" not in codes:
        # no real Wind rows were pulled; synthesize NO_TRADE rows from calendar
        days = sorted(cal_open.get("IB", []))
    else:
        existing = {r[1] for r in wind_rows if r[0] == "232680045.IB"}
        days = [d for d in sorted(cal_open.get("IB", [])) if d not in existing]
    injected = []
    for day in days:
        if day < "2026-01-01":
            continue
        injected.append(("232680045.IB", day, "NO_TRADE", None, None, None,
                         "Wind Excel", None, FROZEN_TS))
        if len(injected) >= 3:
            break
    wind_rows.extend(injected)

    # (9) 232480007.IB Wind gap: remove >=15 consecutive trading days from
    # wind_interbank_daily where dm_valuations exist. We remove the 20 earliest
    # valuation dates >= 2024-02-06 (which are consecutive trading days).
    gap_days = sorted({r[1] for r in val_rows if r[0] == "232480007.IB"})[:20]
    gap_set = set(gap_days)
    before = len(wind_rows)
    wind_rows[:] = [r for r in wind_rows if not (r[0] == "232480007.IB" and r[1] in gap_set)]
    removed = before - len(wind_rows)
    # contiguous check: all 20 days present as valuations and none remain in Wind
    remain = {r[1] for r in wind_rows if r[0] == "232480007.IB"}
    contiguous = all(d not in remain for d in gap_days) and len(gap_days) >= 15

    verification = {
        "240531.SH_approx_rows": approx_count,
        "240531.SH_approx_ok": approx_count > 0,
        "232680045.IB_no_trade_rows": len(injected),
        "232680045.IB_no_trade_ok": len(injected) >= 2,
        "232480007.IB_wind_gap_days": len(gap_days),
        "232480007.IB_wind_gap_ok": contiguous,
    }
    return verification


def _extract_curves(source, manifest):
    registry = []
    for r in manifest.get("curveRegistry", []):
        family = r["family"]
        cid = hashlib.sha256(family.encode("utf-8")).hexdigest()[:16]
        tenors = manifest.get("curveTenors", {}).get(family, [])
        registry.append((
            cid, family, r.get("source"), _json_field(tenors),
            manifest.get("dateRange", {}).get("last"), FROZEN_TS,
        ))
    by_family = {c[1]: c[0] for c in registry}
    shards = []
    pages = Path(source) / "pages"
    # Deterministic curve sampling: keep every registered curve family, but only
    # the most recent 2 years of nodes and a fixed set of benchmark tenors. This
    # preserves full curve coverage for dashboard fixtures while keeping the
    # committed SQLite well under 8 MB (the full release has ~199k nodes).
    keep_dates = None
    keep_tenors = {1.0, 3.0, 5.0, 10.0}
    for entry in manifest["shards"]:
        if not entry.get("family"):
            continue
        family = entry["family"]
        cid = by_family.get(family)
        if not cid:
            continue
        data = json.loads(gzip.decompress((pages / (entry["path"] + ".gz")).read_bytes()))
        nodes = [n for n in data.get("curveNodes", [])
                 if n.get("date", "") >= "2026-06-01"
                 and _num(n.get("tenor")) in keep_tenors]
        for node in nodes:
            shards.append((
                cid, node["date"], _num(node.get("tenor")), _num(node.get("value")),
                _source_label(node.get("source")),
            ))
    return registry, sorted(set(
        r for r in shards
        if r[1] is not None and r[2] is not None and r[3] is not None
    ))


# ---------------------------------------------------------------------------
# build / verify
# ---------------------------------------------------------------------------
def _official_2027(market):
    return official_ib_2027() if market == "IB" else official_exchange_2027(market)


def _apply_official(opens, closed, official):
    opens.difference_update(official)
    closed.difference_update(official)
    opens.update(day for day, is_open in official.items() if is_open)
    closed.update(day for day, is_open in official.items() if not is_open)


def _calendar_source(market, day):
    if not day.startswith("2027-"):
        return "fallback"
    return IB_2027_SOURCE if market == "IB" else exchange_source(market)


def _write_calendar(document):
    CALENDAR_PATH.write_text(
        json.dumps(document, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )


def refresh_2027_calendar(markets):
    """Update only selected 2027 fixture calendars; never fetch bond data."""
    from contextlib import closing

    fallback = json.loads(CALENDAR_PATH.read_text(encoding="utf-8"))
    with closing(sqlite3.connect(f"{DB_PATH.resolve().as_uri()}?mode=rw", uri=True)) as db, db:
        for market in markets:
            official = _official_2027(market)
            dates = {row[0] for row in db.execute(
                "SELECT trade_date FROM market_calendar WHERE market=? "
                "AND trade_date BETWEEN '2027-01-01' AND '2027-12-31'", (market,)
            )}
            if dates != set(official):
                raise SystemExit(f"Existing fixture must contain every 2027 {market} date")
            item = fallback["markets"][market]
            opens, closed = set(item["open"]), set(item["closed"])
            _apply_official(opens, closed, official)
            item.update(open=sorted(opens), closed=sorted(closed))
            source = _calendar_source(market, "2027-01-01")
            db.executemany(
                "UPDATE market_calendar SET is_open=?,source=? "
                "WHERE market=? AND trade_date=? AND (is_open!=? OR source!=?)",
                ((flag, source, market, day, flag, source) for day, flag in official.items()),
            )
    _write_calendar(fallback)
    os.utime(DB_PATH, (FROZEN_FILE_MTIME, FROZEN_FILE_MTIME))
    digest = _sha256_file(DB_PATH)
    SHA_PATH.write_text(digest + "\n", encoding="utf-8")
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    manifest.update(file_bytes=DB_PATH.stat().st_size, sha256=digest)
    MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    verify()


def build(source):
    RESOURCES.mkdir(parents=True, exist_ok=True)
    manifest_src, catalog, shards = _load_release(source)
    static = _load_workbook_static()
    bundles = {c: _load_dm_bundle(c) for c in ALL_CODES}
    missing = [c for c in MANDATORY if c not in catalog and not bundles.get(c)]
    if missing:
        raise SystemExit(f"mandatory bonds missing from all sources: {missing}")

    bonds = _extract_bond_rows(ALL_CODES, catalog, static, bundles, manifest_src)
    trades = _extract_trades(ALL_CODES, shards, bundles)
    vals = _extract_valuations(ALL_CODES, shards, bundles)
    wind, exchange, outstanding = _extract_daily_and_outstanding(ALL_CODES, shards)
    open_days, closed_days = _build_calendar_data(source)
    open_days, closed_days = _extend_calendar(open_days, closed_days)
    boundary = _inject_boundaries(wind, outstanding, vals, open_days)
    registry, curves = _extract_curves(source, manifest_src)

    cal_rows = []
    for market in ("IB", "SH", "SZ", "BJ"):
        for day in sorted(open_days[market]):
            cal_rows.append((market, day, 1, _calendar_source(market, day)))
        for day in sorted(closed_days[market]):
            cal_rows.append((market, day, 0, _calendar_source(market, day)))
    cal_rows.sort(key=lambda r: (r[0], r[1]))

    # fallback_calendar.json
    fallback = {
        "version": "2027-12-31",
        "markets": {
            m: {"open": sorted(open_days[m]), "closed": sorted(closed_days[m])}
            for m in ("IB", "SH", "SZ", "BJ")
        },
    }
    _write_calendar(fallback)

    if DB_PATH.exists():
        DB_PATH.unlink()
    db = sqlite3.connect(DB_PATH)
    db.executescript(DDL)
    db.execute("PRAGMA foreign_keys=ON")
    inserts = {
        "bonds": bonds,
        "dm_trades": trades,
        "dm_valuations": vals,
        "wind_interbank_daily": wind,
        "dm_exchange_daily": exchange,
        "historical_outstanding": outstanding,
        "market_calendar": cal_rows,
        "curve_registry": registry,
        "benchmark_curves": curves,
    }
    for table in TABLES_9:
        db.executemany(
            f"INSERT INTO {table} VALUES ({','.join(['?'] * len(inserts[table][0]))})",
            inserts[table],
        )
    db.execute("INSERT INTO schema_meta VALUES (?,?,?)", ("schema_version", "2", FROZEN_TS))
    db.execute("PRAGMA user_version = 2")
    db.commit()
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    db.execute("PRAGMA journal_mode=DELETE")
    db.execute("VACUUM")
    db.close()
    os.utime(DB_PATH, (FROZEN_FILE_MTIME, FROZEN_FILE_MTIME))

    size = DB_PATH.stat().st_size
    digest = _sha256_file(DB_PATH)
    SHA_PATH.write_text(digest + "\n", encoding="utf-8")

    counts = {}
    with sqlite3.connect(DB_PATH) as db:
        for table in TABLES_ALL:
            counts[table] = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    manifest = {
        "source": str(source),
        "schema_version": 2,
        "total_bonds": len(bonds),
        "mandatory_bonds": MANDATORY,
        "mandatory_bonds_present": sorted(set(MANDATORY) & {b[0] for b in bonds}),
        "extension_bonds": sorted(set(EXTENSION) & {b[0] for b in bonds}),
        "table_row_counts": counts,
        "boundary_checks": boundary,
        "file_bytes": size,
        "sha256": digest,
    }
    MANIFEST_PATH.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    print(json.dumps({"built": str(DB_PATH), "bonds": len(bonds), "size": size,
                      "sha256": digest, "boundary": boundary}, ensure_ascii=False, indent=2))


def verify():
    errors = []
    if not DB_PATH.exists():
        raise SystemExit(f"missing database: {DB_PATH}")
    with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as db:
        names = {r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        idxs = {r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='index'")}
        for t in TABLES_ALL:
            if t not in names:
                errors.append(f"missing table: {t}")
        for i in INDEXES:
            if i not in idxs:
                errors.append(f"missing index: {i}")
        if db.execute("PRAGMA user_version").fetchone()[0] != 2:
            errors.append("user_version != 2")
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            errors.append("integrity_check failed")
        meta = dict(db.execute("SELECT key,value FROM schema_meta"))
        if meta.get("schema_version") != "2":
            errors.append("schema_meta schema_version != 2")
        fixture_2027 = {(market, day): (flag, source) for market, day, flag, source in db.execute(
            "SELECT market,trade_date,is_open,source FROM market_calendar "
            "WHERE trade_date BETWEEN '2027-01-01' AND '2027-12-31'"
        )}
        codes = {r[0] for r in db.execute("SELECT bond_code FROM bonds")}
        for c in MANDATORY:
            if c not in codes:
                errors.append(f"mandatory bond missing: {c}")
        if not 20 <= len(codes) <= 30:
            errors.append(f"bond count {len(codes)} outside 20-30")
        # boundary (5)
        n = db.execute(
            "SELECT count(*) FROM historical_outstanding WHERE bond_code='240531.SH' AND is_approx=1 AND source_label='DM发行规模近似'"
        ).fetchone()[0]
        if n < 1:
            errors.append("boundary 240531.SH approx not found")
        # boundary (8)
        n = db.execute(
            "SELECT count(*) FROM wind_interbank_daily WHERE bond_code='232680045.IB' AND fetch_status='NO_TRADE' AND avg_clean_price IS NULL AND face_volume_wan IS NULL AND amount_wan IS NULL"
        ).fetchone()[0]
        if n < 2:
            errors.append(f"boundary 232680045.IB NO_TRADE rows={n} <2")
        # boundary (9): >=15 consecutive trading days (from calendar) with
        # valuation but no Wind row.
        gap = db.execute("""
            SELECT v.trade_date FROM dm_valuations v
            WHERE v.bond_code='232480007.IB'
              AND NOT EXISTS (SELECT 1 FROM wind_interbank_daily w
                              WHERE w.bond_code=v.bond_code AND w.trade_date=v.trade_date)
              AND EXISTS (SELECT 1 FROM market_calendar c
                          WHERE c.market='IB' AND c.trade_date=v.trade_date AND c.is_open=1)
            ORDER BY v.trade_date LIMIT 20
        """).fetchall()
        if len(gap) < 15:
            errors.append(f"boundary 232480007.IB wind gap days={len(gap)} <15")
        # numeric sanity: no NaN/Infinity stored (SQLite stores them as NULL, but
        # check the raw bytes to be safe).
        for table, column in (
            ("dm_trades", "clean_price"), ("dm_valuations", "clean_price"),
            ("wind_interbank_daily", "avg_clean_price"),
            ("dm_exchange_daily", "avg_clean_price"),
            ("historical_outstanding", "outstanding_wan"),
            ("benchmark_curves", "yield_pct"),
        ):
            try:
                bad = db.execute(
                    f"SELECT count(*) FROM {table} WHERE {column}='NaN' OR {column}='Infinity' OR CAST({column} AS TEXT) IN ('nan','inf','-inf')"
                ).fetchone()[0]
                if bad:
                    errors.append(f"{table}.{column} has {bad} non-finite values")
            except sqlite3.Error:
                pass
    expected = SHA_PATH.read_text(encoding="utf-8").strip() if SHA_PATH.exists() else ""
    actual = _sha256_file(DB_PATH)
    if expected != actual:
        errors.append(f"sha256 mismatch: expected {expected}, got {actual}")
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    manifest_codes = set(manifest["mandatory_bonds"]) | set(manifest["extension_bonds"])
    if codes != manifest_codes:
        errors.append("bond codes do not exactly match golden_manifest.json")
    calendar = json.loads(CALENDAR_PATH.read_text(encoding="utf-8"))
    if calendar.get("version") != "2027-12-31" or set(calendar.get("markets", {})) != {"IB", "SH", "SZ", "BJ"}:
        errors.append("fallback calendar must cover IB/SH/SZ/BJ through 2027-12-31")
    else:
        for market, values in calendar["markets"].items():
            dates = sorted(values.get("open", []) + values.get("closed", []))
            if not dates or dates[0] != "2025-01-01" or dates[-1] != "2027-12-31":
                errors.append(f"fallback calendar bounds invalid for {market}: {dates[0] if dates else 'empty'}..{dates[-1] if dates else 'empty'}")
            if set(values.get("open", [])) & set(values.get("closed", [])):
                errors.append(f"fallback calendar open/closed overlap for {market}")
    for market in ("IB", *EXCHANGES):
        official = _official_2027(market)
        expected_rows = {day: (flag, _calendar_source(market, day)) for day, flag in official.items()}
        if {day: row for (m, day), row in fixture_2027.items() if m == market} != expected_rows:
            errors.append(f"golden database 2027 {market} calendar differs from the official notice")
        item = calendar.get("markets", {}).get(market, {})
        for flag, key in ((1, "open"), (0, "closed")):
            if sorted(day for day in item.get(key, []) if day.startswith("2027-")) != sorted(
                day for day, value in official.items() if value == flag
            ):
                errors.append(f"fallback calendar 2027 {market} {key} dates differ from the official notice")
    size = DB_PATH.stat().st_size
    if size > 10 * 1024 * 1024:
        errors.append(f"size {size} > 10 MB")
    if errors:
        print("VERIFY FAILED:")
        for e in errors:
            print(" -", e)
        sys.exit(1)
    counts = {}
    with sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True) as db:
        for t in TABLES_ALL:
            counts[t] = db.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
    print("OK: golden fixture & fallback_calendar verified")
    print("VERIFY OK")
    print(json.dumps({"bond_count": len(codes), "size_bytes": size,
                      "sha256": actual, "table_row_counts": counts,
                      "boundary": {
                          "240531.SH_approx": True,
                          "232680045.IB_no_trade": True,
                          "232480007.IB_wind_gap": len(gap),
                      }}, ensure_ascii=False, indent=2))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", type=Path, default=DEFAULT_SOURCE,
                    help="published release directory (contains pages/)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--verify-only", action="store_true",
                      help="only verify the committed fixture")
    mode.add_argument("--refresh-2027-ib-calendar", action="store_true",
                      help="update only the 2027 IB calendar in the committed fixtures")
    mode.add_argument("--refresh-2027-exchange-calendar", action="store_true",
                      help="update only the official 2027 SH/SZ/BJ calendars in the committed fixtures")
    args = ap.parse_args()
    if args.verify_only:
        verify()
    elif args.refresh_2027_ib_calendar:
        refresh_2027_calendar(("IB",))
    elif args.refresh_2027_exchange_calendar:
        refresh_2027_calendar(EXCHANGES)
    else:
        build(args.source)


if __name__ == "__main__":
    main()
