"""
Settings for the data platform. Everything can be changed with environment
variables, so the same code runs on a laptop, in Docker/Airflow and in CI.

    TDP_DATA_DIR     where the data lake and warehouse live      (default: data_platform/data)
    TDP_SOURCE       "demo" = generated SQLite copy of the app's database (default)
                     "sqlserver" = the real TelecomManagementSystem database (read-only)
    TDP_SOURCE_URL   SQLAlchemy URL of the source database
                     (for "sqlserver", DATABASE_URL from the app's .env is used if this is not set)
"""

import os
from pathlib import Path

PLATFORM_DIR = Path(__file__).resolve().parents[1]          # .../data_platform
DBT_PROJECT_DIR = PLATFORM_DIR / "dbt" / "telecom_dw"
CELL_TOWERS_CSV = DBT_PROJECT_DIR / "seeds" / "cell_towers.csv"


def set_data_dir(path) -> None:
    """Points every location at a data folder (used at start-up and by the tests)."""

    global DATA_DIR, LANDING_DIR, BRONZE_DIR, QUARANTINE_DIR, GOLD_DIR
    global WAREHOUSE_DIR, WAREHOUSE_DB, METADATA_DB, DEMO_SOURCE_DB

    DATA_DIR = Path(path).resolve()
    LANDING_DIR = DATA_DIR / "landing"          # files as they arrive (CDR feed)
    BRONZE_DIR = DATA_DIR / "bronze"            # raw, structurally valid, Parquet
    QUARANTINE_DIR = DATA_DIR / "quarantine"    # rows that failed validation, with the reason
    GOLD_DIR = DATA_DIR / "gold"                # star schema + marts exported for Power BI
    WAREHOUSE_DIR = DATA_DIR / "warehouse"
    WAREHOUSE_DB = WAREHOUSE_DIR / "telecom_dw.duckdb"     # built by dbt
    METADATA_DB = WAREHOUSE_DIR / "pipeline_meta.duckdb"   # run log, watermarks, file manifest
    DEMO_SOURCE_DB = DATA_DIR / "source" / "demo_oltp.sqlite"


set_data_dir(os.getenv("TDP_DATA_DIR", PLATFORM_DIR / "data"))

# Data-quality thresholds
MAX_QUARANTINE_RATE = 0.02      # fail the run if more than 2% of a CDR file is rejected


def source_mode() -> str:
    mode = os.getenv("TDP_SOURCE", "demo").strip().lower()
    if mode not in ("demo", "sqlserver"):
        raise ValueError(f"TDP_SOURCE must be 'demo' or 'sqlserver', not {mode!r}")
    return mode


def source_url() -> str:
    if os.getenv("TDP_SOURCE_URL"):
        return os.environ["TDP_SOURCE_URL"]

    if source_mode() == "sqlserver":
        if os.getenv("DATABASE_URL"):
            return os.environ["DATABASE_URL"]
        # Same default as the app (Windows Authentication, local SQL Server)
        return ("mssql+pyodbc://localhost/TelecomManagementSystem"
                "?driver=ODBC+Driver+18+for+SQL+Server&trusted_connection=yes&TrustServerCertificate=yes")

    return f"sqlite:///{DEMO_SOURCE_DB.as_posix()}"


def dbt_env() -> dict:
    """Paths dbt needs (read in profiles.yml and sources.yml with env_var())."""
    return {
        "TDP_WAREHOUSE": WAREHOUSE_DB.as_posix(),
        "TDP_BRONZE": BRONZE_DIR.as_posix(),
    }


def ensure_dirs() -> None:
    for d in (LANDING_DIR, BRONZE_DIR, QUARANTINE_DIR, GOLD_DIR, WAREHOUSE_DIR, DEMO_SOURCE_DB.parent):
        d.mkdir(parents=True, exist_ok=True)
