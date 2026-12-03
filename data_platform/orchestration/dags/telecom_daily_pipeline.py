"""
Telecom data platform - daily batch pipeline (Apache Airflow 3).

Each task calls the same command-line steps you can run by hand
(python -m pipeline step <name> ...), so the DAG adds scheduling, retries,
dependencies and monitoring without duplicating any pipeline logic.

The pipeline code and dbt run in their own virtual environment (TDP_PYTHON),
separate from Airflow's packages - the usual way to avoid dependency clashes.

Data date: a run processes the PREVIOUS complete day in India time. Airflow's {{ ds }}
is the UTC date, and the 02:00 IST run starts at 20:30 UTC the evening before, so the
logical date is converted to Asia/Kolkata first (otherwise it would process the day
before yesterday).

    simulate_source >> extract >> generate_cdr >> ingest >> transform >> export >> spark_kpis >> quality >> finish
"""

import os
from datetime import timedelta

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

TDP_HOME = os.getenv("TDP_HOME", "/opt/tdp")
TDP_PYTHON = os.getenv("TDP_PYTHON", "/opt/airflow/tdp_venv/bin/python")

TIMEZONE = "Asia/Kolkata"
DATA_DATE = "{{ macros.ds_add(logical_date.in_timezone('%s').strftime('%%Y-%%m-%%d'), -1) }}" % TIMEZONE
RUN_ID = "airflow_{{ run_id | replace(':', '') | replace('+', '') }}"


def pipeline_step(name: str, **kwargs) -> BashOperator:
    return BashOperator(
        task_id=name,
        bash_command=f'cd "{TDP_HOME}" && "{TDP_PYTHON}" -m pipeline step {name} '
                     f'--date {DATA_DATE} --run-id "{RUN_ID}"',
        **kwargs,
    )


with DAG(
    dag_id="telecom_daily_pipeline",
    description="Source DB + CDR feed -> bronze Parquet -> dbt warehouse -> gold Parquet for Power BI",
    schedule="0 2 * * *",                       # every night at 02:00
    start_date=pendulum.datetime(2026, 10, 1, tz=TIMEZONE),
    catchup=False,
    max_active_runs=1,                          # DuckDB allows one writer at a time
    default_args={
        "retries": 2,
        "retry_delay": timedelta(minutes=2),
        "execution_timeout": timedelta(minutes=30),
    },
    tags=["telecom", "dbt", "duckdb", "spark"],
    doc_md=__doc__,
) as dag:

    simulate_source = pipeline_step("simulate_source", doc_md="Demo only: moves the synthetic business forward one day.")
    extract = pipeline_step("extract", doc_md="Source tables -> bronze Parquet (daily snapshots + incremental by watermark).")
    generate_cdr = pipeline_step("generate_cdr", doc_md="Synthetic network feed for the day -> landing CSV.")
    ingest = pipeline_step("ingest", doc_md="Landing CSV -> validated bronze Parquet; bad rows to quarantine.")
    transform = pipeline_step("transform", retries=0, doc_md="dbt build: models + all data tests (no retry: a failed test needs a human).")
    export = pipeline_step("export", doc_md="Gold tables -> Parquet files for Power BI.")
    spark_kpis = pipeline_step(
        "spark_kpis",
        execution_timeout=timedelta(minutes=45),
        doc_md="PySpark: hourly network KPIs per cell tower (busy hour, drop rate) from the raw CDR events, "
               "recomputing the last 3 days. Reconciled with dbt in the quality step.",
    )
    quality = pipeline_step("quality", retries=0,
                            doc_md="Run-level checks: file loaded, volume, reconciliation with the source, "
                                   "freshness, and Spark vs dbt totals.")

    finish = BashOperator(
        task_id="finish",
        bash_command=f'cd "{TDP_HOME}" && "{TDP_PYTHON}" -m pipeline finish --run-id "{RUN_ID}"',
        trigger_rule="all_done",                # always record the outcome in the run log
        retries=0,
    )

    simulate_source >> extract >> generate_cdr >> ingest >> transform >> export >> spark_kpis >> quality >> finish
