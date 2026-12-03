# Telecom Data Platform: technical guide

A batch ELT platform that turns the Telecom Management System's operational database and a network
event feed into a tested, documented star-schema warehouse and Power BI-ready gold tables.

```mermaid
flowchart LR
    subgraph SRC[Sources]
        OLTP[("SQL Server<br/>TelecomManagementSystem<br/>(or demo SQLite copy)")]
        FEED["CDR feed<br/>cdr_YYYYMMDD.csv.gz<br/>(synthetic)"]
    end

    subgraph LAKE[Data lake - Parquet]
        B1["bronze/oltp<br/>daily snapshots +<br/>incremental batches"]
        B2["bronze/cdr<br/>validated events"]
        QU["quarantine<br/>rejected rows + reason"]
    end

    subgraph DW[Warehouse - DuckDB, built by dbt]
        STG["staging<br/>types, dedupe, PII masking"]
        INT["intermediate<br/>SCD2 history,<br/>point-in-time joins"]
        CORE["core<br/>star schema"]
        MART["analytics<br/>marts"]
    end

    OLTP -- "extract (read-only,<br/>watermarks)" --> B1
    FEED -- "ingest + validate" --> B2
    FEED -. invalid rows .-> QU
    B1 --> STG
    B2 --> STG
    STG --> INT --> CORE --> MART
    CORE --> GOLD["gold/*.parquet"]
    MART --> GOLD
    B2 --> SPK["PySpark<br/>hourly cell KPIs"]
    GOLD -. "dim_sim (broadcast join)" .-> SPK
    SPK --> GSPK["gold/spark/<br/>cell_hourly_kpis"]
    SPK -. "reconciled with<br/>core.fct_cell_daily" .-> CORE
    GOLD --> PBI["Power BI"]

    AF{{"Airflow 3 DAG<br/>daily 02:00"}} -. orchestrates .-> OLTP
    META[("pipeline_meta<br/>runs, steps, checks,<br/>watermarks, file manifest")]
```

## Contents

1. [Run it](#run-it)
2. [How each layer works](#how-each-layer-works)
3. [Data quality](#data-quality)
4. [Data model](#data-model)
5. [Orchestration with Airflow](#orchestration-with-airflow)
6. [Design decisions](#design-decisions)
7. [Limitations and next steps](#limitations-and-next-steps)

---

## Run it

Python 3.11–3.13. Everything runs on a laptop; nothing is paid.

```powershell
cd data_platform
python -m venv .venv
.\.venv\Scripts\Activate.ps1            # macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements.txt

python -m pipeline demo --customers 2000 --days 30    # build the demo source, load 30 days
python -m pipeline status                              # runs, steps, checks, watermarks, table sizes
python -m pipeline run --date 2026-10-21               # one more day (incremental)
python -m pytest -q tests                              # pipeline tests
```

**Optional: the PySpark step.** It needs Java 17+ and `python -m pip install -r requirements-spark.txt`.
It runs automatically where both are installed (Linux, macOS, Docker/Airflow, CI). On Windows it is skipped
by default and runs inside Docker instead (Spark on Windows also needs Hadoop's `winutils.exe`).
`TDP_SPARK=on` makes it required, `TDP_SPARK=off` turns it off.

| Command | What it does |
|---|---|
| `python -m pipeline demo` | Creates the demo source (if missing), then loads N days and builds the warehouse |
| `python -m pipeline run [--date D]` | The full daily pipeline for one day |
| `python -m pipeline step <name> --date D --run-id X` | One step (what Airflow calls) |
| `python -m pipeline status` | Run log, quality checks, watermarks, table sizes |
| `python -m pipeline docs` | Regenerates [docs/DATA_DICTIONARY.md](docs/DATA_DICTIONARY.md) from dbt |
| `python -m pipeline reset --yes` | Deletes the local `data/` folder (never touches SQL Server) |
| `python -m pipeline.spark_kpis --date D [--full]` | Only the PySpark job |

dbt can also be used directly: `cd dbt/telecom_dw` then `dbt build --profiles-dir .`,
or `dbt docs generate --profiles-dir .` followed by `dbt docs serve --profiles-dir .` to browse lineage.

### Using the real SQL Server database

```powershell
$env:TDP_SOURCE = "sqlserver"          # read-only extraction from TelecomManagementSystem
$env:TDP_DATA_DIR = "data_sqlserver"   # keep real data apart from demo data
python -m pipeline run
```

It connects with Windows Authentication to `localhost`, like the app. Set `TDP_SOURCE_URL` (or
`DATABASE_URL`) to use another server or login. The pipeline only ever runs `SELECT` against the
source, and it refuses to mix demo and real data in one data folder.

---

## How each layer works

### 1. Extract: source database → `bronze/oltp` (`pipeline/extract.py`)

| Table | Pattern | Why |
|---|---|---|
| Customers, Plans, SIMCards, Bills, SupportTickets | **Daily snapshot** → `snapshot_date=YYYY-MM-DD/data.parquet` | Rows change (a SIM's plan or status, a bill becoming Paid). Keeping every day's copy lets dbt rebuild full history. |
| Recharges, Payments | **Incremental by ID watermark** → `extract_date=…/batch_<from>_<to>.parquet` | Append-only. Only new rows are read. The watermark is saved *after* the file is written, so a crash means re-reading (at-least-once), never losing rows. |

- Columns are listed explicitly, with fixed Parquet types, so the schema is the same whichever database it comes from.
- Files are written to a temporary name and then renamed, so a crash never leaves half a file.
- The app's `Users` table (password hashes) is never extracted.

### 2. Ingest: CDR files → `bronze/cdr` + `quarantine` (`pipeline/ingest.py`)

- Every file is read with a fixed schema, all text first, so nothing is silently guessed.
- Each row is validated: missing IDs, unknown event type, bad timestamp, duration out of range,
  non-numeric volume. Failing rows go to `quarantine/` with the reason. Nothing is dropped silently.
- Valid rows are typed and get lineage columns: `_source_file`, `_source_line`, `_ingested_at`, `_run_id`.
- **Idempotent:** a manifest stores each file's SHA-256. Re-runs skip loaded files, and a corrected
  file (same name, new content) replaces its earlier load.
- **Circuit breaker:** if more than 2% of a file is invalid, the whole file is held back and the
  run fails, so a broken feed never reaches the warehouse.

### 3. Transform: dbt (`dbt/telecom_dw`)

| Layer | Schema | Models |
|---|---|---|
| Silver: staging | `staging` | Typed and renamed source data. CDR de-duplicated by `event_id`. **PII masked**: phone → last 4 digits; email → domain + SHA-256 hash. |
| Silver: intermediate | `intermediate` | **SCD Type 2** SIM history rebuilt from the daily snapshots (gaps-and-islands); **point-in-time join** of every event to the SIM version valid that day; orphan events. |
| Gold: core | `core` | Star schema: `dim_date`, `dim_customer`, `dim_plan`, `dim_sim` (SCD2), `dim_cell`, `fct_usage_daily` and `fct_cell_daily` (**incremental**), `fct_recharges`, `fct_bills`, `fct_payments`, `fct_tickets` |
| Gold: analytics | `analytics` | `mart_revenue_monthly` (revenue, ARPU), `mart_churn_monthly`, `mart_cell_quality_30d`, `mart_plan_utilisation`, `mart_customer_360` |

**Late-arriving data.** About 1.5% of events arrive in the next day's file. The incremental facts
recompute the last `late_arrival_days` (3) days on every run with `delete+insert`, so late events
land on the right day and re-runs never double-count. A reconciliation test proves the fact table
adds up to exactly the events it was built from.

### 4. Export → `gold/*.parquet` (`pipeline/transform.py`)

Every `core` and `analytics` table is written to one Parquet file for Power BI
(see [powerbi/README.md](powerbi/README.md)).

### 5. PySpark: hourly network KPIs (`pipeline/spark_kpis.py`)

The network feed is the largest dataset, so it gets a Spark job: per **cell tower per hour**, calls,
dropped and failed calls, **drop rate**, data sessions and volume, SMS, unique SIMs, and each cell's
**busy hour** (the hour with the most traffic). Output: `gold/spark/cell_hourly_kpis/event_date=…/`.

| Technique | Why |
|---|---|
| **Partition pruning** on `load_date` | An event can only be in files loaded on or after its date, so only recent folders are read. |
| **Window function** de-duplication (`row_number` over `event_id`) | Same rule as dbt's staging model: the first copy received wins. |
| **Broadcast join** to the SCD2 `dim_sim`, point-in-time | Each event goes to the SIM version valid that day; the small dimension is sent to every executor, so there is no shuffle. Unknown SIMs are counted and left out, like in dbt. |
| **Window function** ranking per cell-day | Flags the busy hour. |
| **Dynamic partition overwrite** | Only the recomputed dates are replaced, so re-runs never duplicate rows. |
| Incremental + bootstrap | Recomputes the last 3 days (late events); the whole history on the first run or with `--full`. |

**Two engines, one answer.** The quality step sums Spark's hourly rows per cell-day and compares them
with dbt's `core.fct_cell_daily`. Every count must match exactly and data volume within 0.001 GB
(dbt rounds daily totals), or the run fails. On the 30-day demo, every cell-day is identical.

### 6. Observability (`pipeline/metadata.py`)

`warehouse/pipeline_meta.duckdb` records every run, step (rows in/out/rejected, seconds, error),
quality check, watermark and loaded file. `python -m pipeline status` prints it.

---

## Data quality

Data quality is checked at three levels:

| Level | Where | Examples |
|---|---|---|
| Row validation | ingest | 9 rules per CDR row; quarantine with reason; 2% circuit breaker |
| dbt data tests (75) and unit tests (2) | every `dbt build` | `unique`, `not_null`, `relationships`, `accepted_values`; custom generic tests (`unique_combination`, `expression_is_true`); SCD2 versions never overlap and each SIM has exactly one current version; payments never exceed the bill; daily fact reconciles with raw events; unknown-SIM events under 0.5%; no event dated after its file. Unit tests check the SCD2 logic on hand-made input. |
| Run checks | `quality` step | Day's file loaded, reject rate, volume vs the 7-day average, snapshot row counts reconcile with the source, warehouse is fresh, every gold table exported, **Spark and dbt produce identical daily cell totals** |

Failing tests store the failing rows in the `test_failures` schema for inspection.

---

## Data model

```mermaid
erDiagram
    dim_date ||--o{ fct_usage_daily : date_key
    dim_sim ||--o{ fct_usage_daily : sim_key
    dim_customer ||--o{ fct_usage_daily : customer_id
    dim_plan ||--o{ fct_usage_daily : plan_id
    dim_cell ||--o{ fct_cell_daily : cell_id
    dim_date ||--o{ fct_cell_daily : date_key
    dim_sim ||--o{ fct_recharges : sim_key
    dim_customer ||--o{ fct_bills : customer_id
    fct_bills ||--o{ fct_payments : bill_id
    dim_customer ||--o{ fct_tickets : customer_id
```

Full column-level documentation: [docs/DATA_DICTIONARY.md](docs/DATA_DICTIONARY.md) (generated from dbt).

---

## Orchestration with Airflow

`orchestration/dags/telecom_daily_pipeline.py` is an Airflow 3 DAG that runs every night at 02:00
and processes the previous day:

`simulate_source → extract → generate_cdr → ingest → transform → export → spark_kpis → quality → finish`

- Each task calls the same `python -m pipeline step …` command you can run by hand. Airflow adds
  scheduling, retries, dependencies and monitoring without duplicating logic.
- The 02:00 run processes **yesterday in India time**. Airflow's `{{ ds }}` is the UTC date (the 02:00 IST run
  starts at 20:30 UTC the evening before), so the DAG converts the logical date to Asia/Kolkata first.
- `max_active_runs=1`, because DuckDB allows one writer. No retries on `transform` and `quality`:
  a failed data test needs a person, not a retry. `finish` always runs (`all_done`) and records
  the outcome.
- The pipeline and dbt run in their own virtual environment inside the image, the usual way to
  keep dbt's dependencies from clashing with Airflow's.

```powershell
cd data_platform/orchestration
docker compose up --build        # about 3 GB of memory while a run is active (Spark ~1 GB)
# open http://localhost:8081 and trigger "telecom_daily_pipeline"
```

To extract from your real SQL Server from inside Docker: add `TDP_SOURCE=sqlserver` to the project's
`.env` (it already has `DATABASE_URL` for the `tms_app` login) and start with
`docker compose --env-file ../../.env up --build`.

The DAG is tested in CI: it imports cleanly, the tasks are in order, and the safety settings are set.

---

## Design decisions

| Decision | Why |
|---|---|
| **DuckDB + Parquet**, not a cloud warehouse | Free, runs on a laptop, fast columnar SQL. The same dbt models would run on Snowflake/BigQuery/Databricks with an adapter change. |
| **SCD2 rebuilt from daily snapshots**, not `dbt snapshot` | Snapshots only see changes going forward. Rebuilding from the bronze history makes the dimension reproducible and backfill-able, and it is unit-tested. |
| **Daily snapshots for mutable tables** | The source has no `updated_at` columns or change-data-capture, so a full daily copy is the reliable option at this size (thousands of rows). |
| **At-least-once extraction + de-duplication** | Simpler and safer than distributed exactly-once. Every layer is idempotent, so re-running a day is always safe. |
| **Validation at ingestion, business rules in dbt** | Structural problems stop at the door (quarantine); relational rules such as unknown SIMs or reconciliation are tested where the joins happen. |
| **Marts "as of" the latest data day** | Results are reproducible and don't change with the wall clock. |
| **Separate venv for dbt in Airflow** | Avoids the well-known dependency conflicts between dbt and Airflow. |
| **Spark for one job, not everything** | At this size DuckDB is faster than Spark, so dbt + DuckDB stays the main engine. The Spark job shows the same logic written for a cluster: switching `TDP_SPARK_MASTER` from `local[*]` to a cluster URL is the only change. Reconciling the two engines catches logic bugs in either one. |

## Limitations and next steps

- **The network feed and the demo source are synthetic.** The app has no real call records, so
  `pipeline/cdr.py` simulates them, including problems like duplicates, late events and malformed
  rows. Patterns in the demo (problem cells, churn drivers) are planted by the simulator, so they
  demonstrate the pipeline and are not real-world findings.
- **Churn is not predicted.** `mart_customer_360` is a feature table. A churn model needs real
  "customer left" history to be trained and evaluated honestly.
- **Scale:** tested with about 30k events a day and about 1M events in total on a laptop.
  At real operator scale the same design would move to object storage (S3/ADLS), a cloud warehouse,
  CDR streaming through Kafka, and change-data-capture (e.g. Debezium) instead of daily snapshots.
- History before the pipeline's first run is approximate: a SIM's first observed state is assumed
  back to its activation date. Monthly churn and ARPU are only reported from the first snapshot onwards.
