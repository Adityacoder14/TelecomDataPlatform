"""Demo source, extraction (snapshot + incremental watermarks) and the CDR feed."""

import hashlib
from datetime import date, timedelta

import duckdb

from pipeline import cdr, config, demo_source, extract, metadata

DAY = date(2026, 10, 1)


def small_source():
    return demo_source.create(customers=40, first_day=DAY, history_days=40, seed=7)


def count(pattern):
    return duckdb.sql(f"SELECT count(*) FROM read_parquet('{pattern}')").fetchone()[0]


def test_demo_source_has_the_apps_tables_and_history(data_dir):
    counts = small_source()
    assert counts["Customers"] >= 40 and counts["Plans"] == 8
    assert counts["Recharges"] > 0 and counts["Bills"] > 0 and counts["Payments"] > 0


def test_snapshot_and_incremental_extraction(data_dir):
    small_source()

    first = extract.extract_all(DAY, "run-1")
    assert first["recharges"] > 0
    watermark = metadata.get_watermark("recharges")

    # Same day again: snapshots are replaced, incremental tables bring nothing new
    again = extract.extract_all(DAY, "run-2")
    assert again["recharges"] == 0 and again["payments"] == 0
    assert count((config.BRONZE_DIR / "oltp" / "customers" / "*" / "*.parquet").as_posix()) == first["customers"]

    # A new business day: only the new recharges are read
    demo_source.simulate_day(DAY)
    nxt = extract.extract_all(DAY + timedelta(days=1), "run-3")
    assert metadata.get_watermark("recharges") == watermark + nxt["recharges"]

    # The app's login table (password hashes) is never extracted
    assert not (config.BRONZE_DIR / "oltp" / "users").exists()
    assert {t.source for t in extract.TABLES}.isdisjoint({"Users"})


def test_cdr_feed_is_deterministic_and_only_for_active_sims(data_dir):
    small_source()
    extract.extract_all(DAY, "run-1")

    first = cdr.generate_day(DAY)
    digest = hashlib.sha256(cdr.file_for(DAY).read_bytes()).hexdigest()
    cdr.generate_day(DAY, overwrite=True)
    assert hashlib.sha256(cdr.file_for(DAY).read_bytes()).hexdigest() == digest

    events = duckdb.sql(f"SELECT * FROM read_csv('{cdr.file_for(DAY).as_posix()}', all_varchar = true)").df()
    assert len(events) == first["rows"] > 0

    snapshot = (config.BRONZE_DIR / "oltp" / "sim_cards" / f"snapshot_date={DAY}" / "data.parquet").as_posix()
    inactive = set(duckdb.sql(f"SELECT SIMNumber FROM read_parquet('{snapshot}') WHERE Status <> 'Active'").df()["SIMNumber"])
    assert inactive.isdisjoint(set(events["sim_number"]))


def test_demo_and_real_data_never_share_a_data_folder(data_dir, monkeypatch):
    import pytest
    metadata.start_run(DAY, "manual")                      # a demo run exists in this folder
    monkeypatch.setenv("TDP_SOURCE", "sqlserver")
    with pytest.raises(RuntimeError, match="separate folder"):
        metadata.start_run(DAY, "manual")
