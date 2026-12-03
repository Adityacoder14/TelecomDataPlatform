"""
Pipeline metadata (a small DuckDB database next to the warehouse):

    runs            one row per pipeline run (status, logical date, source)
    steps           one row per step: rows in / out / rejected, duration, message
    watermarks      highest ID already extracted, per incremental source table
    ingested_files  every landing file loaded, with its SHA-256 (makes ingestion idempotent)

This is what makes the pipeline observable ("what ran, what did it load, what failed?")
and safe to re-run.
"""

import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

import duckdb

from pipeline import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id        VARCHAR PRIMARY KEY,
    logical_date  DATE,
    source        VARCHAR,
    trigger       VARCHAR,
    started_at    TIMESTAMP,
    finished_at   TIMESTAMP,
    status        VARCHAR
);
CREATE TABLE IF NOT EXISTS steps (
    run_id         VARCHAR,
    step           VARCHAR,
    started_at     TIMESTAMP,
    finished_at    TIMESTAMP,
    seconds        DOUBLE,
    status         VARCHAR,
    rows_in        BIGINT,
    rows_out       BIGINT,
    rows_rejected  BIGINT,
    message        VARCHAR
);
CREATE TABLE IF NOT EXISTS watermarks (
    table_name   VARCHAR PRIMARY KEY,
    column_name  VARCHAR,
    value        BIGINT,
    updated_at   TIMESTAMP
);
CREATE TABLE IF NOT EXISTS quality_checks (
    run_id        VARCHAR,
    logical_date  DATE,
    check_name    VARCHAR,
    status        VARCHAR,      -- pass / warn / fail
    detail        VARCHAR,
    checked_at    TIMESTAMP
);
CREATE TABLE IF NOT EXISTS ingested_files (
    file_name      VARCHAR PRIMARY KEY,
    sha256         VARCHAR,
    rows_total     BIGINT,
    rows_valid     BIGINT,
    rows_rejected  BIGINT,
    ingested_at    TIMESTAMP,
    run_id         VARCHAR
);
"""


def now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@contextmanager
def connect():
    config.ensure_dirs()
    con = duckdb.connect(str(config.METADATA_DB))
    try:
        con.execute(SCHEMA)
        yield con
    finally:
        con.close()


def start_run(logical_date, trigger: str = "manual", run_id: str | None = None) -> str:
    """Registers a run (re-using it if Airflow already started it under the same ID)."""
    run_id = run_id or f"{logical_date}_{uuid.uuid4().hex[:8]}"
    with connect() as con:
        # Never mix demo data and real data in one lake/warehouse
        used = {r[0] for r in con.execute("SELECT DISTINCT source FROM runs").fetchall()}
        if used and used != {config.source_mode()}:
            raise RuntimeError(
                f"The data folder {config.DATA_DIR} already holds '{', '.join(sorted(used))}' data, but "
                f"TDP_SOURCE is '{config.source_mode()}'. Use a separate folder for each source, "
                f"e.g. set TDP_DATA_DIR to data_{config.source_mode()}."
            )
        exists = con.execute("SELECT 1 FROM runs WHERE run_id = ?", [run_id]).fetchone()
        if not exists:
            con.execute(
                "INSERT INTO runs VALUES (?, ?, ?, ?, ?, NULL, 'running')",
                [run_id, str(logical_date), config.source_mode(), trigger, now()],
            )
    return run_id


def finish_run(run_id: str, status: str | None = None) -> str:
    """Closes a run. Without a status: 'success' if no step failed, else 'failed'."""
    with connect() as con:
        if status is None:
            failed = con.execute("SELECT count(*) FROM steps WHERE run_id = ? AND status = 'failed'", [run_id]).fetchone()[0]
            status = "failed" if failed else "success"
        con.execute("UPDATE runs SET finished_at = ?, status = ? WHERE run_id = ?", [now(), status, run_id])
    return status


def record_checks(run_id: str, logical_date, checks: list[dict]) -> None:
    with connect() as con:
        con.execute("DELETE FROM quality_checks WHERE run_id = ?", [run_id])
        for c in checks:
            con.execute("INSERT INTO quality_checks VALUES (?, ?, ?, ?, ?, ?)",
                        [run_id, str(logical_date), c["check"], c["status"], c["detail"], now()])


class StepResult:
    """Filled in by a step; recorded when the step ends."""

    def __init__(self):
        self.rows_in = None
        self.rows_out = None
        self.rows_rejected = None
        self.message = ""


@contextmanager
def step(run_id: str, name: str):
    """Times a step and records it, including failures."""

    result = StepResult()
    started, t0 = now(), time.perf_counter()
    status = "success"

    try:
        yield result
    except Exception as exc:
        status = "failed"
        result.message = f"{type(exc).__name__}: {exc}"[:1000]
        raise
    finally:
        with connect() as con:
            con.execute(
                "INSERT INTO steps VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [run_id, name, started, now(), round(time.perf_counter() - t0, 3), status,
                 result.rows_in, result.rows_out, result.rows_rejected, result.message],
            )


def get_watermark(table: str) -> int:
    with connect() as con:
        row = con.execute("SELECT value FROM watermarks WHERE table_name = ?", [table]).fetchone()
    return int(row[0]) if row else 0


def set_watermark(table: str, column: str, value: int) -> None:
    with connect() as con:
        con.execute("DELETE FROM watermarks WHERE table_name = ?", [table])
        con.execute("INSERT INTO watermarks VALUES (?, ?, ?, ?)", [table, column, int(value), now()])


def ingested_hash(file_name: str):
    with connect() as con:
        row = con.execute("SELECT sha256 FROM ingested_files WHERE file_name = ?", [file_name]).fetchone()
    return row[0] if row else None


def record_file(file_name, sha256, total, valid, rejected, run_id) -> None:
    with connect() as con:
        con.execute("DELETE FROM ingested_files WHERE file_name = ?", [file_name])
        con.execute("INSERT INTO ingested_files VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [file_name, sha256, total, valid, rejected, now(), run_id])
