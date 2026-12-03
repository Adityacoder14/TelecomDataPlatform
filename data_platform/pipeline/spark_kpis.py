"""
PYSPARK JOB: hourly network KPIs per cell tower.

The network feed (CDR) is the biggest dataset in the platform: one row per call,
SMS or data session. This job processes it with Apache Spark and produces the
classic radio-network KPIs per cell tower per hour:

    calls, dropped and failed calls, drop rate, data sessions, data volume (MB),
    SMS, unique SIMs, and each cell's BUSY HOUR (the hour with the most traffic)

Input   bronze/cdr/load_date=*/...parquet   raw events (duplicates and late events included)
        gold/dim_sim.parquet                SCD2 SIM history exported by dbt
Output  gold/spark/cell_hourly_kpis/event_date=YYYY-MM-DD/part-*.parquet

How it works (the same rules as the dbt models, so the results can be reconciled):
    1. Partition pruning: only bronze folders loaded on or after the first date to
       recompute are read (an event can only appear in files loaded on/after its date).
    2. De-duplication: the feed re-sends some events; a window function keeps the
       first copy of each event_id (same order as dbt's stg_cdr__events).
    3. Point-in-time join: each event is matched to the SIM version valid on the
       event date. dim_sim is small, so it is BROADCAST to every executor (no shuffle).
       Events from unknown SIMs are counted and left out, exactly like dbt.
    4. Aggregation per cell / date / hour, then a window function ranks the hours
       of each cell-day to flag the busy hour.
    5. Idempotent write: dynamic partition overwrite replaces only the dates that
       were recomputed, so re-running a day never duplicates rows.

Incremental: each run recomputes the last `late_arrival_days` days (late events),
or the whole history on the first run (no output yet) or with --full.

The quality step reconciles this output with dbt's core.fct_cell_daily: two
independent engines must produce the same daily totals.

Run by hand:  python -m pipeline.spark_kpis --date 2026-10-21 [--full]
"""

import argparse
import os
import platform
import shutil
import sys
import time
import warnings
from datetime import date, timedelta
from importlib.util import find_spec

from pipeline import config

LATE_ARRIVAL_DAYS = 3                   # same as the dbt variable late_arrival_days


def output_dir():
    return config.GOLD_DIR / "spark" / "cell_hourly_kpis"


def available() -> tuple[bool, str]:
    """
    Should the Spark step run here?  TDP_SPARK = auto (default) | on | off

    auto: runs when PySpark and Java are installed and the OS is not Windows.
    (Spark on Windows also needs Hadoop's winutils.exe to write files, so on a
    Windows laptop the Spark step runs inside Docker/Airflow instead.)
    """

    mode = os.getenv("TDP_SPARK", "auto").strip().lower()

    if mode == "off":
        return False, "TDP_SPARK=off"

    missing = []
    if find_spec("pyspark") is None:
        missing.append("PySpark (pip install -r requirements-spark.txt)")
    if not (os.getenv("JAVA_HOME") or shutil.which("java")):
        missing.append("Java 17+")

    if mode == "on":
        if missing:
            raise RuntimeError("TDP_SPARK=on but missing: " + ", ".join(missing))
        return True, "TDP_SPARK=on"

    if missing:
        return False, "not installed: " + ", ".join(missing)
    if platform.system() == "Windows":
        return False, "Windows laptop - runs in Docker/Airflow (set TDP_SPARK=on to force)"
    return True, "PySpark and Java found"


def spark_session():
    # PySpark warns about pandas 3; this job never converts to pandas, so it does not apply
    warnings.filterwarnings("ignore", message="PySpark does not yet fully support pandas")
    from pyspark.sql import SparkSession

    return (
        SparkSession.builder
        .master(os.getenv("TDP_SPARK_MASTER", "local[*]"))
        .appName("telecom-network-kpis")
        .config("spark.sql.session.timeZone", "UTC")                   # timestamps are not shifted
        .config("spark.sql.shuffle.partitions", os.getenv("TDP_SPARK_SHUFFLE_PARTITIONS", "8"))
        .config("spark.sql.sources.partitionOverwriteMode", "dynamic")  # overwrite only rewritten dates
        .config("spark.sql.adaptive.enabled", "true")
        .config("spark.driver.memory", os.getenv("TDP_SPARK_DRIVER_MEMORY", "1g"))
        .config("spark.ui.enabled", "false")
        .config("spark.ui.showConsoleProgress", "false")
        .getOrCreate()
    )


def run(day: date, full: bool = False) -> dict:
    """Builds the hourly cell KPIs up to `day`. Returns statistics for the run log."""

    from pyspark.sql import Window
    from pyspark.sql import functions as F

    started = time.time()
    out = output_dir()
    bootstrap = full or not out.exists()
    first_day = None if bootstrap else day - timedelta(days=LATE_ARRIVAL_DAYS)

    dim_sim_path = config.GOLD_DIR / "dim_sim.parquet"
    if not dim_sim_path.exists():
        raise RuntimeError(f"{dim_sim_path} not found - run the export step first")

    spark = spark_session()
    spark.sparkContext.setLogLevel("ERROR")

    try:
        # 1. Raw events, with partition pruning on load_date
        events = spark.read.parquet((config.BRONZE_DIR / "cdr").as_posix())
        if first_day:
            events = events.where(F.col("load_date") >= F.lit(first_day))

        events = (
            events
            .withColumn("event_type", F.upper("event_type"))
            .withColumn("event_date", F.to_date("event_start"))
            .withColumn("event_hour", F.hour("event_start"))
        )

        # 2. One row per event_id (first copy received wins)
        first_copy = Window.partitionBy("event_id").orderBy("_ingested_at", "_source_file", "_source_line")
        events = (
            events
            .withColumn("_copy", F.row_number().over(first_copy))
            .where(F.col("_copy") == 1)
            .drop("_copy")
            .where(F.col("event_date") <= F.lit(day))
        )
        if first_day:
            events = events.where(F.col("event_date") >= F.lit(first_day))

        events = events.where(F.col("cell_id").isNotNull()).cache()

        # 3. Point-in-time join to the SIM version valid on the event date (broadcast)
        sims = spark.read.parquet(dim_sim_path.as_posix()).select("sim_number", "sim_id", "valid_from", "valid_to")
        known = events.join(
            F.broadcast(sims),
            (events.sim_number == sims.sim_number)
            & events.event_date.between(sims.valid_from, sims.valid_to),
            "inner",
        ).drop(sims.sim_number)

        total_events = events.count()
        known_events = known.count()

        # 4. KPIs per cell / date / hour
        voice = F.col("event_type") == "VOICE"
        data = F.col("event_type") == "DATA"
        dropped = F.col("call_result") == "DROPPED"
        failed = F.col("call_result") == "FAILED"

        hourly = (
            known.groupBy("cell_id", "event_date", "event_hour")
            .agg(
                F.count(F.when(voice, 1)).alias("calls"),
                F.count(F.when(voice & dropped, 1)).alias("dropped_calls"),
                F.count(F.when(voice & failed, 1)).alias("failed_calls"),
                F.count(F.when(data, 1)).alias("data_sessions"),
                F.round(F.coalesce(F.sum(F.when(data, F.col("data_mb"))), F.lit(0.0)), 3).alias("data_mb"),
                F.count(F.when(F.col("event_type") == "SMS", 1)).alias("sms_count"),
                F.countDistinct("sim_id").alias("unique_sims"),
            )
            .withColumn("drop_rate",
                        F.when(F.col("calls") > 0, F.round(F.col("dropped_calls") / F.col("calls"), 4)))
            .withColumn("traffic", F.col("calls") + F.col("data_sessions") + F.col("sms_count"))
        )

        # Busy hour = the hour with the most traffic in each cell-day (ties -> earliest hour)
        busiest = Window.partitionBy("cell_id", "event_date").orderBy(F.desc("traffic"), F.asc("event_hour"))
        hourly = (
            hourly
            .withColumn("traffic_rank", F.row_number().over(busiest))
            .withColumn("is_busy_hour", F.col("traffic_rank") == 1)
            .withColumn("computed_at", F.current_timestamp())
        )

        # 5. Idempotent write: only the recomputed dates are replaced
        (
            hourly.repartition("event_date")
            .write.mode("overwrite")
            .partitionBy("event_date")
            .parquet(out.as_posix())
        )

        dates = hourly.select(F.min("event_date"), F.max("event_date"), F.count("*")).first()
        events.unpersist()

        return {
            "mode": "full" if bootstrap else f"last {LATE_ARRIVAL_DAYS + 1} days",
            "events_in": total_events,
            "events_unknown_sim": total_events - known_events,
            "rows_out": dates[2],
            "first_date": str(dates[0]),
            "last_date": str(dates[1]),
            "seconds": round(time.time() - started, 1),
        }

    finally:
        spark.stop()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--date", type=date.fromisoformat, default=date.today() - timedelta(days=1))
    parser.add_argument("--full", action="store_true", help="recompute the whole history")
    args = parser.parse_args(argv)

    ok, why = available()
    if not ok:
        print(f"Spark is not available here: {why}")
        return 1

    print(run(args.date, args.full))
    return 0


if __name__ == "__main__":
    sys.exit(main())
