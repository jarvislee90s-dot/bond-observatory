from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import sqlite3
import time
from datetime import date, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BASE = ROOT / "backend" / "resources" / "golden_observatory.sqlite"


def generate_stress_db(base_db: Path, out_db: Path, count: int = 50000, seed: int = 20261206) -> dict:
    started = time.perf_counter()
    base = Path(base_db).resolve()
    output = Path(out_db).resolve()
    if base == output:
        raise ValueError("Stress output must not overwrite the golden fixture")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + ".tmp")
    temporary.unlink(missing_ok=True)
    shutil.copy2(base, temporary)
    randomizer = random.Random(seed)
    connection = sqlite3.connect(temporary)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=MEMORY")
        connection.execute("PRAGMA synchronous=OFF")
        connection.execute("PRAGMA temp_store=MEMORY")
        connection.execute("PRAGMA cache_size=-200000")
        base_count = connection.execute("SELECT count(*) FROM bonds").fetchone()[0]
        if count < base_count:
            raise ValueError(f"count must be at least the {base_count} golden bonds")
        days = [row[0] for row in connection.execute(
            "SELECT trade_date FROM market_calendar WHERE market='IB' AND is_open=1 AND trade_date<='2026-12-06' ORDER BY trade_date DESC LIMIT 60"
        )]
        days.reverse()
        if len(days) != 60:
            raise ValueError("Golden fixture does not contain 60 stress calendar days")
        synthetic_count = count - base_count
        markets = ("IB", "SH", "SZ")
        categories = ("产业与城投", "金融", "房地产")
        bond_types = ("普通债券", "中期票据", "公司债")
        timestamp = "2026-12-06T00:00:00Z"
        reference = date(2026, 12, 6)

        def bond_rows():
            for index in range(synthetic_count):
                market = markets[index % len(markets)]
                code = f"SYN-{index + 1:07d}.{market}"
                issuer_id = index % 2000
                years = 0.2 + randomizer.random() * 9.8
                maturity = reference + timedelta(days=round(years * 365.2425))
                issue = reference - timedelta(days=randomizer.randint(30, 2000))
                yield (
                    code, f"合成券{index + 1:07d}", f"合成发行人{issuer_id:04d}", market,
                    categories[index % len(categories)], bond_types[index % len(bond_types)],
                    "公募" if index % 4 else "私募", issue.isoformat(), issue.isoformat(),
                    maturity.isoformat(), None, round(randomizer.uniform(10000, 2000000), 6),
                    f"{years:.2f}Y", int(index % 7 == 0), int(index % 101 == 0), 0,
                    "[]", "[]", json.dumps({"synthetic": True, "seed": seed}, separators=(",", ":")), timestamp,
                )

        connection.execute("DROP INDEX idx_wind_ib_date_status")
        connection.execute("DROP INDEX idx_dm_ex_date_bond")
        connection.execute("BEGIN")
        connection.executemany(
            "INSERT INTO bonds(bond_code,short_name,issuer,market,category,bond_type,issue_method,issue_date,interest_start,maturity_date,first_exercise_date,issue_size_wan,term_structure,callable_flag,perpetual_flag,cashflow_flag,historical_terms_json,waves_json,extra_json,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            bond_rows(),
        )

        def daily_rows():
            for index in range(synthetic_count):
                market = markets[index % len(markets)]
                code = f"SYN-{index + 1:07d}.{market}"
                base_price = 94 + randomizer.random() * 12
                for day_index, trade_date in enumerate(days):
                    face = round(randomizer.uniform(0, 300000), 6)
                    price = round(base_price + randomizer.uniform(-0.25, 0.25), 6)
                    if market == "IB":
                        yield (code, trade_date, "OK", price, face, round(face * price / 100, 6), "Synthetic Wind", None, timestamp)
                    else:
                        yield (code, trade_date, price, face, round(face * price / 100, 6), randomizer.randint(1, 30), "Synthetic DM", None, timestamp)

        ib_sql = "INSERT INTO wind_interbank_daily(bond_code,trade_date,fetch_status,avg_clean_price,face_volume_wan,amount_wan,source_label,source_json,imported_at) VALUES(?,?,?,?,?,?,?,?,?)"
        ex_sql = "INSERT INTO dm_exchange_daily(bond_code,trade_date,avg_clean_price,face_volume_wan,amount_wan,trade_count,source_label,source_json,imported_at) VALUES(?,?,?,?,?,?,?,?,?)"
        # Separate generators avoid type-specific conditionals in SQLite while retaining one transaction.
        def rows_for(market):
            for row in daily_rows():
                code = row[0]
                row_market = code.rsplit(".", 1)[1]
                if (market == "IB") == (row_market == "IB"):
                    yield row
        connection.executemany(ib_sql, rows_for("IB"))
        # Reset the deterministic generator for exchange rows and skip IB tuples.
        randomizer = random.Random(seed)
        for _ in bond_rows():
            pass
        connection.executemany(ex_sql, rows_for("EX"))
        connection.execute("CREATE INDEX idx_wind_ib_date_status ON wind_interbank_daily(trade_date,fetch_status,bond_code)")
        connection.execute("CREATE INDEX idx_dm_ex_date_bond ON dm_exchange_daily(trade_date,bond_code)")
        connection.commit()
        bond_count = connection.execute("SELECT count(*) FROM bonds").fetchone()[0]
        daily_count = connection.execute(
            "SELECT (SELECT count(*) FROM dm_exchange_daily)+(SELECT count(*) FROM wind_interbank_daily)"
        ).fetchone()[0]
        if bond_count != count or daily_count < 1_000_000:
            raise RuntimeError("Stress generator invariant failed")
    except Exception:
        connection.close()
        temporary.unlink(missing_ok=True)
        raise
    else:
        connection.close()
        os.replace(temporary, output)
    return {"bond_count": count, "daily_rows": daily_count, "seconds": round(time.perf_counter() - started, 3), "out": str(output)}


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate an isolated deterministic 50k-bond stress catalog")
    parser.add_argument("--base", type=Path, default=DEFAULT_BASE)
    parser.add_argument("--out", type=Path, default=ROOT / ".tmp" / "stress_50k.sqlite")
    parser.add_argument("--count", type=int, default=50000)
    parser.add_argument("--seed", type=int, default=20261206)
    args = parser.parse_args()
    print(json.dumps(generate_stress_db(args.base, args.out, args.count, args.seed), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
