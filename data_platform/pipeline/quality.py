"""
QUALITY CHECKS for one logical date (on top of the dbt tests, which run in `transform`).

    cdr_file_loaded        the day's CDR file was ingested                         fail
    cdr_reject_rate        share of the day's rows sent to quarantine              warn > 0.5%
    cdr_volume             day's events vs the average of the previous 7 days      warn outside 50%-150%
    snapshot_reconciled    bronze snapshot rows == rows counted in the source      warn (source may change during extract)
    warehouse_fresh        the warehouse has usage for the logical date            fail
    gold_exported          every gold table was exported to Parquet                fail
    spark_dbt_reconciled   Spark's hourly cell KPIs add up to dbt's daily cell     fail
                           table for the recomputed days (only when Spark runs)

Results are stored in pipeline_meta.quality_checks. Any "fail" fails the run.
"""

from datetime import date, timedelta

import duckdb

from pipeline import cdr, config, extract, spark_kpis


def _parquet_count(pattern: str) -> int:
    con = duckdb.connect()
    try:
        return con.execute(f"SELECT count(*) FROM read_parquet('{pattern}')").fetchone()[0]
    except duckdb.IOException:
        return 0
    finally:
        con.close()


def run_checks(day: date) -> list[dict]:

    checks = []
    add = lambda name, status, detail: checks.append({"check": name, "status": status, "detail": detail})

    meta = duckdb.connect(str(config.METADATA_DB), read_only=True)
    try:
        # 1-2. The day's CDR file
        row = meta.execute("SELECT rows_total, rows_rejected FROM ingested_files WHERE file_name = ?",
                           [cdr.file_for(day).name]).fetchone()
        if row is None:
            add("cdr_file_loaded", "fail", f"{cdr.file_for(day).name} has not been ingested")
        else:
            add("cdr_file_loaded", "pass", f"{row[0]:,} rows")
            rate = row[1] / row[0] if row[0] else 0
            add("cdr_reject_rate", "warn" if rate > 0.005 else "pass", f"{row[1]} rejected ({rate:.2%})")

            # 3. Volume compared with the previous 7 days
            history = meta.execute("""
                SELECT avg(rows_total) FROM ingested_files
                WHERE file_name IN (SELECT unnest(?::VARCHAR[]))
            """, [[cdr.file_for(day - timedelta(days=i)).name for i in range(1, 8)]]).fetchone()[0]
            if history:
                ratio = row[0] / history
                add("cdr_volume", "pass" if 0.5 <= ratio <= 1.5 else "warn",
                    f"{ratio:.0%} of the 7-day average ({history:,.0f})")
    finally:
        meta.close()

    # 4. Snapshot reconciliation with the source
    try:
        source = extract.source_counts()
        mismatches = []
        for t in extract.TABLES:
            if t.mode != "snapshot":
                continue
            path = config.BRONZE_DIR / "oltp" / t.name / f"snapshot_date={day}" / "data.parquet"
            lake = _parquet_count(path.as_posix())
            if lake != source[t.name]:
                mismatches.append(f"{t.name}: lake {lake} vs source {source[t.name]}")
        add("snapshot_reconciled", "warn" if mismatches else "pass",
            "; ".join(mismatches) or "all snapshot tables match the source")
    except Exception as exc:                     # source unreachable: report, don't hide
        add("snapshot_reconciled", "warn", f"could not reach the source: {exc}"[:300])

    # 5-6. Warehouse and gold layer
    wh = duckdb.connect(str(config.WAREHOUSE_DB))   # same settings as dbt's open connection
    try:
        latest = wh.execute("SELECT max(usage_date) FROM core.fct_usage_daily").fetchone()[0]
        add("warehouse_fresh", "pass" if latest and latest >= day else "fail", f"latest usage date {latest}")

        tables = [r[0] for r in wh.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema IN ('core', 'analytics') AND table_type = 'BASE TABLE'").fetchall()]
    finally:
        wh.close()

    missing = [t for t in tables if not (config.GOLD_DIR / f"{t}.parquet").exists()]
    add("gold_exported", "fail" if missing else "pass",
        f"missing: {', '.join(missing)}" if missing else f"{len(tables)} tables")

    # 7. Two engines, one answer: Spark (from raw events) vs dbt (fct_cell_daily)
    if spark_kpis.available()[0]:
        status, detail = reconcile_spark_with_dbt(day)
        add("spark_dbt_reconciled", status, detail)

    return checks


def reconcile_spark_with_dbt(day: date) -> tuple[str, str]:
    """
    Compares Spark's hourly KPIs (summed per cell-day) with dbt's core.fct_cell_daily
    for the days the Spark job recomputes. Counts must match exactly; data volume
    within 0.001 GB (dbt rounds the daily total to 3 decimals).
    """

    first = day - timedelta(days=spark_kpis.LATE_ARRIVAL_DAYS)
    pattern = (spark_kpis.output_dir() / "*" / "*.parquet").as_posix()

    con = duckdb.connect(str(config.WAREHOUSE_DB))   # same settings as dbt's open connection
    try:
        try:
            row = con.execute(f"""
                WITH spark AS (
                    SELECT cell_id, event_date AS usage_date,
                           sum(calls) AS calls, sum(dropped_calls) AS dropped_calls,
                           sum(failed_calls) AS failed_calls, sum(data_sessions) AS data_sessions,
                           sum(data_mb) / 1024 AS data_gb
                    FROM read_parquet('{pattern}', hive_partitioning = true)
                    WHERE event_date BETWEEN ? AND ?
                    GROUP BY ALL
                ),
                dbt AS (
                    SELECT cell_id, usage_date, calls, dropped_calls, failed_calls, data_sessions, data_gb
                    FROM core.fct_cell_daily
                    WHERE usage_date BETWEEN ? AND ?
                )
                SELECT
                    count(*),
                    count(*) FILTER (WHERE spark.cell_id IS NULL),
                    count(*) FILTER (WHERE dbt.cell_id IS NULL),
                    count(*) FILTER (WHERE spark.calls <> dbt.calls OR spark.dropped_calls <> dbt.dropped_calls
                                        OR spark.failed_calls <> dbt.failed_calls
                                        OR spark.data_sessions <> dbt.data_sessions
                                        OR abs(spark.data_gb - dbt.data_gb) > 0.001)
                FROM spark FULL OUTER JOIN dbt USING (cell_id, usage_date)
            """, [first, day, first, day]).fetchone()
        except duckdb.IOException:
            return "fail", "no Spark output found - did the spark_kpis step run?"
    finally:
        con.close()

    total, only_dbt, only_spark, different = row
    if total == 0:
        return "fail", f"no cell data for {first}..{day}"
    if only_dbt or only_spark or different:
        return "fail", (f"{different} cell-days differ, {only_dbt} only in dbt, {only_spark} only in Spark "
                        f"({first}..{day})")
    return "pass", f"{total:,} cell-days identical ({first}..{day})"
