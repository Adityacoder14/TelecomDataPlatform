"""The whole pipeline on a small demo: backfill, then an incremental daily run."""

from datetime import date

import duckdb

from pipeline import config, run

END = date(2026, 10, 5)


def test_backfill_then_daily_run(data_dir):
    run.run_demo(customers=60, days=4, history_days=30, seed=3, end=END)

    status = run.run_day(date(2026, 10, 6))            # incremental dbt run + all checks
    assert status == "success"

    meta = duckdb.connect(str(config.METADATA_DB), read_only=True)
    runs = meta.execute("SELECT status, count(*) FROM runs GROUP BY 1").fetchall()
    checks = meta.execute("SELECT DISTINCT status FROM quality_checks").fetchall()
    meta.close()
    assert runs == [("success", 5)]
    assert {c[0] for c in checks} <= {"pass", "warn"}

    wh = duckdb.connect(str(config.WAREHOUSE_DB))     # dbt still holds a connection in this process
    days = wh.execute("SELECT count(DISTINCT usage_date), max(usage_date) FROM core.fct_usage_daily").fetchone()
    wh.close()
    assert days[1] == date(2026, 10, 6)
    assert days[0] >= 4

    for table in ("dim_customer", "dim_sim", "fct_usage_daily", "mart_customer_360", "mart_revenue_monthly"):
        assert (config.GOLD_DIR / f"{table}.parquet").exists(), table
