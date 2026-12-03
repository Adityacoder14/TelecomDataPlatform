"""
ORCHESTRATION: the pipeline steps, recorded in the run log.

The same step functions are used by the command line (python -m pipeline ...)
and by the Airflow DAG, so the pipeline behaves identically everywhere.

Daily run for a logical date D:
    simulate_source   demo only: the demo business moves forward to day D
    extract           source tables -> bronze Parquet (snapshots + incremental)
    generate_cdr      synthetic network feed for D -> landing CSV
    ingest            landing CSV -> bronze Parquet (+ quarantine)
    transform         dbt build: staging -> SCD2 -> star schema -> marts, all tests
    export            gold tables -> Parquet for Power BI
    spark_kpis        PySpark: hourly network KPIs per cell tower from the raw CDR events
    quality           run-level checks (file loaded, volume, reconciliation, freshness,
                      Spark vs dbt totals)
"""

from datetime import date, timedelta

from pipeline import cdr, config, demo_source, extract, ingest, metadata, quality, spark_kpis, transform


def _say(message: str) -> None:
    print(message, flush=True)


# ---------------------------------------------------------------- steps

def step_simulate_source(day: date, run_id: str) -> None:
    if config.source_mode() != "demo":
        _say("  simulate_source: skipped (real source - nothing is ever written to it)")
        return
    if not demo_source.exists():
        raise RuntimeError("Demo source not found. Create it first: python -m pipeline demo")
    with metadata.step(run_id, "simulate_source") as s:
        stats = demo_source.simulate_day(day)
        s.message = ", ".join(f"{k}={v}" for k, v in stats.items() if k != "day")
    _say(f"  simulate_source: {s.message or 'already simulated'}")


def step_extract(day: date, run_id: str) -> dict:
    with metadata.step(run_id, "extract") as s:
        written = extract.extract_all(day, run_id)
        s.rows_out = sum(written.values())
        s.message = ", ".join(f"{k}={v}" for k, v in written.items())
    _say(f"  extract: {s.message}")
    return written


def step_generate_cdr(day: date, run_id: str) -> None:
    with metadata.step(run_id, "generate_cdr") as s:
        result = cdr.generate_day(day)
        s.rows_out = result["rows"]
        s.message = f"{result['file']}" + (" (already exists)" if result["skipped"] else "")
    _say(f"  generate_cdr: {s.message}" + (f", {result['rows']:,} rows" if result["rows"] else ""))


def step_ingest(day: date, run_id: str) -> list:
    with metadata.step(run_id, "ingest") as s:
        results = ingest.ingest_pending(run_id)
        s.rows_in = sum(r["rows"] for r in results)
        s.rows_out = sum(r["valid"] for r in results)
        s.rows_rejected = sum(r["rejected"] for r in results)
        s.message = f"{len(results)} file(s)"
    _say(f"  ingest: {s.message}, {s.rows_out or 0:,} valid, {s.rows_rejected or 0} quarantined")
    return results


def step_transform(day: date, run_id: str) -> dict:
    with metadata.step(run_id, "transform") as s:
        counts = transform.build()
        s.message = "dbt build: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    _say(f"  transform: {s.message}")
    return counts


def step_export(day: date, run_id: str) -> dict:
    with metadata.step(run_id, "export") as s:
        exported = transform.export_gold()
        s.rows_out = sum(exported.values())
        s.message = f"{len(exported)} tables -> {config.GOLD_DIR}"
    _say(f"  export: {s.message}")
    return exported


def step_spark_kpis(day: date, run_id: str) -> dict | None:
    ok, why = spark_kpis.available()
    if not ok:
        _say(f"  spark_kpis: skipped ({why})")
        return None
    with metadata.step(run_id, "spark_kpis") as s:
        stats = spark_kpis.run(day)
        s.rows_in = stats["events_in"]
        s.rows_out = stats["rows_out"]
        s.message = (f"{stats['mode']}: {stats['first_date']}..{stats['last_date']}, "
                     f"{stats['events_unknown_sim']} events from unknown SIMs left out")
    _say(f"  spark_kpis: {stats['events_in']:,} events -> {stats['rows_out']:,} cell-hour rows ({s.message})")
    return stats


def step_quality(day: date, run_id: str) -> list:
    with metadata.step(run_id, "quality") as s:
        checks = quality.run_checks(day)
        metadata.record_checks(run_id, day, checks)
        failed = [c for c in checks if c["status"] == "fail"]
        warned = [c for c in checks if c["status"] == "warn"]
        s.message = f"{len(checks) - len(failed) - len(warned)} pass, {len(warned)} warn, {len(failed)} fail"
        for c in checks:
            _say(f"    [{c['status'].upper():4}] {c['check']}: {c['detail']}")
        if failed:
            raise RuntimeError("Quality checks failed: " + "; ".join(f"{c['check']} ({c['detail']})" for c in failed))
    _say(f"  quality: {s.message}")
    return checks


STEPS = {
    "simulate_source": step_simulate_source,
    "extract": step_extract,
    "generate_cdr": step_generate_cdr,
    "ingest": step_ingest,
    "transform": step_transform,
    "export": step_export,
    "spark_kpis": step_spark_kpis,
    "quality": step_quality,
}


# ---------------------------------------------------------------- runs

def run_day(day: date, trigger: str = "manual", run_id: str | None = None,
            steps: tuple = tuple(STEPS)) -> str:
    """Runs the given steps for one logical date. Returns the run status."""

    run_id = metadata.start_run(day, trigger, run_id)
    _say(f"Run {run_id} ({config.source_mode()} source, logical date {day})")

    try:
        for name in steps:
            STEPS[name](day, run_id)
    except Exception:
        metadata.finish_run(run_id, "failed")
        raise

    return metadata.finish_run(run_id)


def run_demo(customers: int, days: int, history_days: int = 180, seed: int = 42, end: date | None = None) -> None:
    """
    Creates the demo source and loads `days` days ending on `end` (default today):
    each day is simulated, extracted, generated and ingested; then dbt builds the
    warehouse once and the last day is checked.
    """

    end = end or date.today()
    start = end - timedelta(days=days - 1)

    if not demo_source.exists():
        _say(f"Creating demo source: {customers} customers, {history_days} days of history before {start} ...")
        counts = demo_source.create(customers=customers, first_day=start, history_days=history_days, seed=seed)
        _say("  " + ", ".join(f"{k}={v:,}" for k, v in counts.items()))

    day = start
    while day < end:
        run_day(day, trigger="backfill", steps=("simulate_source", "extract", "generate_cdr", "ingest"))
        day += timedelta(days=1)

    run_day(end, trigger="backfill")
