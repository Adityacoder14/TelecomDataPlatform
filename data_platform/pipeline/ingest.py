"""
INGEST: landing CDR files -> bronze Parquet (+ quarantine)
==========================================================

For every CDR file in data/landing/cdr that has not been loaded yet:

1. Read it with a FIXED schema (all columns as text first, so nothing is silently
   lost or guessed).
2. Validate every row. Rows that break a rule go to
       data/quarantine/cdr/load_date=YYYY-MM-DD/<file>.parquet
   with the reason (e.g. invalid_timestamp, unknown_event_type). Nothing is dropped
   silently - every rejected row can be inspected and replayed.
3. Write the valid rows, properly typed, to
       data/bronze/cdr/load_date=YYYY-MM-DD/<file>.parquet
   with lineage columns (_source_file, _source_line, _ingested_at, _run_id).
4. Record the file name + SHA-256 in the manifest. Re-running the pipeline skips
   files already loaded (idempotent); a file whose content changed is reloaded.

If more than MAX_QUARANTINE_RATE of a file is invalid, the whole file is held back
(nothing goes to bronze) and the step fails - a broken feed must not reach the warehouse.

Duplicates and unknown SIM numbers are structurally valid, so they pass here and
are handled in dbt (silver layer).
"""

import hashlib
from datetime import date, datetime

import duckdb

from pipeline import config, metadata


class DataQualityError(Exception):
    pass


CSV_COLUMNS = ["event_id", "sim_number", "event_type", "event_start", "duration_sec", "data_mb", "cell_id", "call_result"]

REJECT_REASON = """
    CASE
        WHEN event_id IS NULL OR trim(event_id) = ''                         THEN 'missing_event_id'
        WHEN sim_number IS NULL OR trim(sim_number) = ''                     THEN 'missing_sim_number'
        WHEN upper(trim(event_type)) NOT IN ('DATA', 'VOICE', 'SMS')         THEN 'unknown_event_type'
        WHEN try_strptime(event_start, '%Y-%m-%d %H:%M:%S') IS NULL          THEN 'invalid_timestamp'
        WHEN try_cast(duration_sec AS INTEGER) IS NULL                       THEN 'invalid_duration'
        WHEN try_cast(duration_sec AS INTEGER) NOT BETWEEN 0 AND 86400       THEN 'duration_out_of_range'
        WHEN try_cast(data_mb AS DOUBLE) IS NULL                             THEN 'invalid_data_mb'
        WHEN try_cast(data_mb AS DOUBLE) < 0                                 THEN 'negative_data_mb'
        WHEN upper(trim(call_result)) NOT IN ('COMPLETED', 'DROPPED', 'FAILED') THEN 'unknown_call_result'
    END
"""


def _sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_date(path) -> date:
    return datetime.strptime(path.name.split("_")[1][:8], "%Y%m%d").date()


def ingest_file(path, run_id: str) -> dict:

    load_date = _load_date(path)
    stem = path.name.replace(".csv.gz", "")
    bronze = config.BRONZE_DIR / "cdr" / f"load_date={load_date}" / f"{stem}.parquet"
    quarantine = config.QUARANTINE_DIR / "cdr" / f"load_date={load_date}" / f"{stem}.parquet"
    columns = "{" + ", ".join(f"'{c}': 'VARCHAR'" for c in CSV_COLUMNS) + "}"

    quarantine.unlink(missing_ok=True)        # a reloaded file replaces its old rejects

    con = duckdb.connect()
    try:
        con.execute(f"""
            CREATE TEMP TABLE raw AS
            SELECT *, row_number() OVER () + 1 AS _source_line      -- +1: line 1 is the header
            FROM read_csv('{path.as_posix()}', header = true, columns = {columns},
                          compression = 'gzip', quote = '"', escape = '"', strict_mode = true)
        """)
        con.execute(f"CREATE TEMP TABLE checked AS SELECT *, {REJECT_REASON} AS _reject_reason FROM raw")

        total, rejected = con.execute(
            "SELECT count(*), count(_reject_reason) FROM checked").fetchone()

        rate = rejected / total if total else 0.0
        lineage = f"'{path.name}' AS _source_file, now()::TIMESTAMP AS _ingested_at, '{run_id}' AS _run_id"

        if rejected:
            quarantine.parent.mkdir(parents=True, exist_ok=True)
            con.execute(f"""
                COPY (SELECT * EXCLUDE (_reject_reason), _reject_reason, {lineage}
                      FROM checked WHERE _reject_reason IS NOT NULL)
                TO '{quarantine.as_posix()}' (FORMAT parquet)
            """)

        if rate > config.MAX_QUARANTINE_RATE:
            raise DataQualityError(
                f"{path.name}: {rejected} of {total} rows ({rate:.1%}) are invalid - more than the "
                f"{config.MAX_QUARANTINE_RATE:.0%} limit. File held back; see {quarantine}"
            )

        bronze.parent.mkdir(parents=True, exist_ok=True)
        tmp = bronze.with_suffix(".tmp")
        con.execute(f"""
            COPY (
                SELECT
                    trim(event_id)                                       AS event_id,
                    trim(sim_number)                                     AS sim_number,
                    trim(event_type)                                     AS event_type,   -- normalised in dbt
                    strptime(event_start, '%Y-%m-%d %H:%M:%S')           AS event_start,
                    cast(duration_sec AS INTEGER)                        AS duration_sec,
                    cast(data_mb AS DOUBLE)                              AS data_mb,
                    nullif(trim(cell_id), '')                            AS cell_id,
                    upper(trim(call_result))                             AS call_result,
                    _source_line,
                    {lineage}
                FROM checked
                WHERE _reject_reason IS NULL
            ) TO '{tmp.as_posix()}' (FORMAT parquet, COMPRESSION zstd)
        """)
        tmp.replace(bronze)

    finally:
        con.close()

    return {"file": path.name, "rows": total, "valid": total - rejected, "rejected": rejected}


def ingest_pending(run_id: str) -> list[dict]:
    """Loads every landing file that is new or has changed since it was loaded."""

    results = []
    for path in sorted((config.LANDING_DIR / "cdr").glob("cdr_*.csv.gz")):

        digest = _sha256(path)
        previous = metadata.ingested_hash(path.name)

        if previous == digest:
            continue                     # already loaded - idempotent

        result = ingest_file(path, run_id)
        result["reloaded"] = previous is not None
        metadata.record_file(path.name, digest, result["rows"], result["valid"], result["rejected"], run_id)
        results.append(result)

    return results
