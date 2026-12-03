# Telecom Data Platform

**End-to-end data engineering project:** a working telecom web app (the source system), a batch ELT
pipeline that extracts its database and a daily network-event feed into a Parquet data lake, a
**dbt + DuckDB** star-schema warehouse with **SCD Type 2** history and **incremental** facts,
a **PySpark** job for network KPIs that is reconciled against dbt, automated **data-quality** checks at
every layer, **Apache Airflow** orchestration, **GitHub Actions** CI, and a **Power BI** model on the
gold layer. It all runs free on a laptop.

<!-- After pushing to GitHub, replace YOUR-USER/YOUR-REPO to show the live CI status: -->
<!-- ![CI](https://github.com/YOUR-USER/YOUR-REPO/actions/workflows/ci.yml/badge.svg) -->

```mermaid
flowchart LR
    APP["Web app<br/>FastAPI + SQL Server"] --> OLTP[("SQL Server<br/>OLTP")]
    OLTP -- "extract: snapshots +<br/>incremental watermarks" --> BRZ["Bronze<br/>Parquet lake"]
    FEED["Network CDR feed<br/>(daily CSV)"] -- "ingest, validate,<br/>quarantine" --> BRZ
    BRZ --> SLV["Silver<br/>dbt staging +<br/>SCD2 history"]
    SLV --> GLD["Gold<br/>star schema +<br/>marts (dbt)"]
    BRZ --> SPK["PySpark<br/>hourly cell KPIs"]
    GLD -. "dim_sim (broadcast)" .-> SPK
    SPK -. "reconciled with dbt" .-> GLD
    GLD --> PBI["Power BI"]
    AF{{"Airflow 3<br/>daily DAG"}} -.-> BRZ
    CI{{"GitHub Actions<br/>tests on every push"}} -.-> GLD
```

## What this project demonstrates

| Data engineering skill | Where it is in the code |
|---|---|
| Batch ELT, medallion architecture (bronze / silver / gold) | [`data_platform/pipeline`](data_platform/pipeline), [`dbt/telecom_dw/models`](data_platform/dbt/telecom_dw/models) |
| Incremental extraction with watermarks; daily snapshots for mutable tables | [`extract.py`](data_platform/pipeline/extract.py) |
| Idempotent file ingestion (SHA-256 manifest), schema enforcement, quarantine, circuit breaker | [`ingest.py`](data_platform/pipeline/ingest.py) |
| Dimensional modelling: star schema, surrogate keys, **SCD Type 2**, point-in-time joins | [`int_sim_cards__scd2.sql`](data_platform/dbt/telecom_dw/models/intermediate/int_sim_cards__scd2.sql), [`marts/core`](data_platform/dbt/telecom_dw/models/marts/core) |
| **Incremental** dbt models that handle late-arriving data | [`fct_usage_daily.sql`](data_platform/dbt/telecom_dw/models/marts/core/fct_usage_daily.sql) |
| Data quality: 75 dbt data tests, 2 dbt unit tests, reconciliation, run-level checks | [`tests`](data_platform/dbt/telecom_dw/tests), [`quality.py`](data_platform/pipeline/quality.py) |
| PII handling (masked phone, hashed email; password table never extracted) | [`stg_oltp__customers.sql`](data_platform/dbt/telecom_dw/models/staging/stg_oltp__customers.sql) |
| **PySpark**: window functions, broadcast join, partition pruning, idempotent partitioned writes; output reconciled with dbt | [`spark_kpis.py`](data_platform/pipeline/spark_kpis.py) |
| Orchestration: Airflow 3 DAG with retries, dependencies and run tracking | [`orchestration`](data_platform/orchestration) |
| Observability: run log, step metrics, watermarks, file manifest | [`metadata.py`](data_platform/pipeline/metadata.py) |
| CI/CD: unit tests, full pipeline run and DAG integrity on every push | [`.github/workflows/ci.yml`](.github/workflows/ci.yml) |
| Docker, SQL (SQL Server, DuckDB), Python (pandas, PyArrow) | throughout |
| BI: star-schema model and DAX measures for Power BI | [`powerbi`](data_platform/powerbi) |
| Auto-generated data dictionary | [`DATA_DICTIONARY.md`](data_platform/docs/DATA_DICTIONARY.md) |

## Results (demo run on a laptop)

Measured on a demo run: 2,000 customers, 30 days of activity, one laptop.

| | |
|---|---|
| Raw network events processed | **852,011** in 31 daily files |
| Malformed rows caught and quarantined (with the reason) | 1,234 (0.14%) |
| Duplicate events removed | 837 |
| Late events placed on the correct day | about 1.5% of each day's events |
| SIMs with history captured by SCD Type 2 (plan, status or owner changes) | 220 of 2,867 |
| Warehouse | 28 dbt models, 2,250 customers, 77,211 SIM-day usage rows, 4,599 bills |
| dbt tests | 75 data tests + 2 unit tests, all passing |
| 30-day backfill | about 1 minute |
| Daily incremental run (all 8 steps, in Airflow) | about 55 seconds, of which Spark about 20 s |
| PySpark job, full history | 823,467 unique events → 44,328 cell-hour KPI rows in 28 s (local mode) |
| Spark vs dbt reconciliation | every cell-day identical (0 differences) |
| Run-level quality checks | 7 of 7 passing |

## Quick start

```powershell
cd data_platform
python -m venv .venv
.\.venv\Scripts\Activate.ps1                  # macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pipeline demo --customers 2000 --days 30
python -m pipeline status
```

Then open the gold tables in Power BI ([guide](data_platform/powerbi/README.md)), or run the same pipeline on a
schedule in Airflow: `cd data_platform/orchestration` then `docker compose up --build`, and open
http://localhost:8081.

The full technical write-up (layers, data quality, data model, design decisions, limitations) is in
**[data_platform/README.md](data_platform/README.md)**.

## Screenshots

**Airflow:** the scheduled 02:00 run, all nine tasks green (Gantt view: dbt `transform` and the Spark job are the longest steps).

![Airflow DAG run](docs/images/airflow_run.png)

**dbt lineage:** from the raw bronze sources, through staging and SCD2 history, to the star schema and the customer-360 mart.

![dbt lineage graph](docs/images/dbt_lineage.png)

<!-- Power BI: add screenshots here after building the report, e.g.
![Executive overview](docs/images/powerbi_overview.png) -->

## The source system: Telecom Management System

The platform's source is a full-stack app built first. It has a **SQL Server** database (7 tables,
constraints, computed GST columns), a **FastAPI** REST API (57 operations, role-based login with PBKDF2 and
signed tokens), an HTML/JS dashboard with an AI ticket classifier, and a **Docker Compose** setup.
It has 47 API tests. Setup and usage: **[docs/APP_GUIDE.md](docs/APP_GUIDE.md)**.

## Honest notes

- **The network events and the demo database are synthetic.** The app has no real call records,
  so a simulator generates them, deliberately including duplicates, late arrivals and malformed rows
  for the pipeline to handle. Patterns found in the demo (problem cells, churn drivers) are planted
  by the simulator; they show the pipeline works, not real-world findings.
- Pointing the pipeline at the real SQL Server database (`TDP_SOURCE=sqlserver`) is read-only.
- Built for laptop scale. At operator scale it would move to object storage, a cloud warehouse,
  streaming ingestion (Kafka) and change-data-capture. See the [limitations](data_platform/README.md#limitations-and-next-steps).

## Repository layout

```
├── backend/            FastAPI app (source system) + tests
├── frontend/           HTML/CSS/JS dashboard
├── sql/                SQL Server scripts
├── data_platform/
│   ├── pipeline/       extract, CDR feed, ingest, PySpark KPIs, quality, CLI
│   ├── dbt/telecom_dw/ staging -> intermediate -> core -> analytics, tests, seeds
│   ├── orchestration/  Airflow 3 DAG, Dockerfile, docker-compose
│   ├── powerbi/        Power Query, DAX measures, theme, build guide
│   ├── docs/           generated data dictionary
│   └── tests/          pipeline tests
├── docs/               app guide, Docker/AWS deployment guide
└── .github/workflows/  CI
```
