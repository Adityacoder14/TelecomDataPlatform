"""PySpark job: de-duplication, point-in-time SIM join, busy hour, idempotent and incremental writes."""

from datetime import date, datetime

import duckdb
import pandas as pd
import pytest

pytest.importorskip("pyspark")

from pipeline import config, spark_kpis   # noqa: E402

if not spark_kpis.available()[0]:
    pytest.skip(f"Spark not available: {spark_kpis.available()[1]}", allow_module_level=True)

DAY = date(2026, 10, 20)


def event(event_id, sim, kind, start, cell="PUN-001", mb=0.0, result="COMPLETED", line=1, ingested="2026-10-20 23:00"):
    return {
        "event_id": event_id, "sim_number": sim, "event_type": kind, "event_start": pd.Timestamp(start),
        "duration_sec": 60, "data_mb": mb, "cell_id": cell, "call_result": result,
        "_source_line": line, "_source_file": "cdr_x.csv.gz", "_ingested_at": pd.Timestamp(ingested), "_run_id": "t",
    }


def write_bronze(load_date: str, events: list) -> None:
    folder = config.BRONZE_DIR / "cdr" / f"load_date={load_date}"
    folder.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(events).to_parquet(folder / f"cdr_{load_date}.parquet", index=False)


def write_dim_sim() -> None:
    config.GOLD_DIR.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([
        # SIM 9800000001 is valid all the time; 9800000002 only from 2026-10-20
        {"sim_number": "9800000001", "sim_id": 1, "valid_from": date(2026, 1, 1), "valid_to": date(9999, 12, 31)},
        {"sim_number": "9800000002", "sim_id": 2, "valid_from": DAY, "valid_to": date(9999, 12, 31)},
    ]).to_parquet(config.GOLD_DIR / "dim_sim.parquet", index=False)


def kpis(where: str = "true") -> pd.DataFrame:
    pattern = (spark_kpis.output_dir() / "*" / "*.parquet").as_posix()
    return duckdb.sql(f"""
        SELECT * FROM read_parquet('{pattern}', hive_partitioning = true)
        WHERE {where} ORDER BY cell_id, event_date, event_hour
    """).df()


def test_hourly_kpis(data_dir):
    write_dim_sim()
    write_bronze("2026-10-20", [
        event("e1", "9800000001", "voice", "2026-10-20 09:10", result="DROPPED", line=1),
        event("e1", "9800000001", "VOICE", "2026-10-20 09:10", result="DROPPED", line=9,
              ingested="2026-10-21 23:00"),                                       # re-sent copy -> ignored
        event("e2", "9800000002", "VOICE", "2026-10-20 09:40", line=2),
        event("e3", "9800000001", "DATA", "2026-10-20 18:05", mb=100.5, line=3),
        event("e4", "9800000001", "DATA", "2026-10-20 18:30", mb=50.25, line=4),
        event("e5", "9800000001", "SMS", "2026-10-20 18:45", line=5),
        event("e6", "9800000002", "VOICE", "2026-10-19 12:00", line=6),           # SIM not valid yet -> left out
        event("e7", "9899999999", "VOICE", "2026-10-20 12:00", line=7),           # unknown SIM -> left out
        event("e8", "9800000001", "DATA", "2026-10-20 20:00", cell=None, line=8), # no cell -> left out
    ])

    stats = spark_kpis.run(DAY)
    assert stats["mode"] == "full"                     # first run: whole history
    assert stats["events_unknown_sim"] == 2            # e6 and e7

    rows = kpis()
    by_hour = {r.event_hour: r for r in rows.itertuples()}
    assert set(by_hour) == {9, 18}

    morning = by_hour[9]
    assert (morning.calls, morning.dropped_calls, morning.unique_sims) == (2, 1, 2)   # e1 counted once
    assert morning.drop_rate == 0.5

    evening = by_hour[18]
    assert (evening.data_sessions, evening.sms_count) == (2, 1)
    assert evening.data_mb == pytest.approx(150.75)
    assert evening.is_busy_hour and not morning.is_busy_hour                       # 3 events vs 2

    # Re-running the same day replaces the rows instead of adding to them
    spark_kpis.run(DAY)
    assert len(kpis()) == len(rows)


def test_incremental_run_only_rewrites_recent_days(data_dir):
    write_dim_sim()
    write_bronze("2026-10-10", [event("old", "9800000001", "VOICE", "2026-10-10 08:00")])
    write_bronze("2026-10-20", [event("new", "9800000001", "VOICE", "2026-10-20 08:00")])
    spark_kpis.run(DAY)

    old_partition = spark_kpis.output_dir() / "event_date=2026-10-10"
    before = sorted(p.stat().st_mtime_ns for p in old_partition.glob("*.parquet"))

    # A late event for 2026-10-19 arrives in the next day's file
    write_bronze("2026-10-21", [event("late", "9800000001", "VOICE", "2026-10-19 22:00", ingested="2026-10-21 23:00")])
    stats = spark_kpis.run(date(2026, 10, 21))

    assert stats["mode"] == "last 4 days"
    assert sorted(p.stat().st_mtime_ns for p in old_partition.glob("*.parquet")) == before   # untouched
    assert kpis("event_date = DATE '2026-10-19'").calls.sum() == 1                          # late event landed
    assert kpis().calls.sum() == 3
