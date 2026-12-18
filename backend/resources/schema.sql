-- Bond Observatory v2: nine business tables and three local-only runtime tables.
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
  CHECK ((fetch_status = 'NO_TRADE' AND avg_clean_price IS NULL AND face_volume_wan IS NULL AND amount_wan IS NULL) OR (fetch_status = 'OK'))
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
  input_outcomes_json TEXT,
  summary_json TEXT,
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
CREATE UNIQUE INDEX IF NOT EXISTS idx_import_plans_single_active ON import_plans(1) WHERE status IN ('RUNNING','PAUSED_CAPTCHA','PAUSED_USER');
