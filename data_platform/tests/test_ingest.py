"""Ingestion: validation, quarantine, idempotency and the bad-file circuit breaker."""

import gzip

import duckdb
import pytest

from pipeline import config, ingest

HEADER = "event_id,sim_number,event_type,event_start,duration_sec,data_mb,cell_id,call_result\n"
GOOD = [
    "20261020-0000001,9800000001,DATA,2026-10-20 10:00:00,600,150.5,PUN-001,COMPLETED",
    "20261020-0000002,9800000001,voice,2026-10-20 11:00:00,120,0,PUN-001,DROPPED",
    "20261020-0000003,9800000002,SMS,2026-10-19 23:59:00,0,0,MUM-002,COMPLETED",
]
BAD = {
    "missing_sim_number": "20261020-0000004,,DATA,2026-10-20 10:00:00,60,1,PUN-001,COMPLETED",
    "unknown_event_type": "20261020-0000005,9800000001,MMS,2026-10-20 10:00:00,60,1,PUN-001,COMPLETED",
    "invalid_timestamp": "20261020-0000006,9800000001,DATA,2026-13-45 99:00:00,60,1,PUN-001,COMPLETED",
    "duration_out_of_range": "20261020-0000007,9800000001,VOICE,2026-10-20 10:00:00,-5,0,PUN-001,COMPLETED",
    "invalid_data_mb": "20261020-0000008,9800000001,DATA,2026-10-20 10:00:00,60,n/a,PUN-001,COMPLETED",
}


def write_feed(name, lines):
    path = config.LANDING_DIR / "cdr" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt") as f:
        f.write(HEADER + "\n".join(lines) + "\n")
    return path


def rows(pattern):
    return duckdb.sql(f"SELECT * FROM read_parquet('{pattern}')").df()


def test_valid_rows_go_to_bronze_and_bad_rows_to_quarantine(data_dir, monkeypatch):
    monkeypatch.setattr(config, "MAX_QUARANTINE_RATE", 0.9)
    write_feed("cdr_20261020.csv.gz", GOOD + list(BAD.values()))

    [result] = ingest.ingest_pending("run-1")

    assert (result["rows"], result["valid"], result["rejected"]) == (8, 3, 5)

    bronze = rows((config.BRONZE_DIR / "cdr" / "load_date=2026-10-20" / "*.parquet").as_posix())
    assert sorted(bronze["event_id"]) == ["20261020-0000001", "20261020-0000002", "20261020-0000003"]
    assert set(bronze["_source_file"]) == {"cdr_20261020.csv.gz"}

    quarantined = rows((config.QUARANTINE_DIR / "cdr" / "load_date=2026-10-20" / "*.parquet").as_posix())
    assert dict(zip(quarantined["event_id"].str[-1], quarantined["_reject_reason"])) == {
        "4": "missing_sim_number", "5": "unknown_event_type", "6": "invalid_timestamp",
        "7": "duration_out_of_range", "8": "invalid_data_mb"}


def test_ingestion_is_idempotent_and_reloads_changed_files(data_dir):
    path = write_feed("cdr_20261020.csv.gz", GOOD)

    assert len(ingest.ingest_pending("run-1")) == 1
    assert ingest.ingest_pending("run-2") == []          # same file again: skipped

    write_feed(path.name, GOOD[:2])                       # the provider re-sends a corrected file
    [result] = ingest.ingest_pending("run-3")
    assert result["reloaded"] and result["valid"] == 2

    bronze = rows((config.BRONZE_DIR / "cdr" / "*" / "*.parquet").as_posix())
    assert len(bronze) == 2                               # replaced, not appended


def test_a_mostly_broken_file_is_held_back(data_dir):
    write_feed("cdr_20261021.csv.gz", GOOD[:1] + list(BAD.values()))

    with pytest.raises(ingest.DataQualityError, match="held back"):
        ingest.ingest_pending("run-1")

    assert not (config.BRONZE_DIR / "cdr" / "load_date=2026-10-21").exists()
    assert ingest.metadata.ingested_hash("cdr_20261021.csv.gz") is None   # will be retried
