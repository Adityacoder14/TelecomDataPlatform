"""
TRANSFORM: dbt build (silver + gold) and EXPORT: gold tables -> Parquet for Power BI.
"""

import os

import duckdb

from pipeline import config

GOLD_SCHEMAS = ("core", "analytics")


def dbt(*args: str) -> dict:
    """
    Runs a dbt command in-process (no PATH or shell issues on Windows).
    Returns counts by status; raises if anything errored or a test failed.
    """
    from dbt.cli.main import dbtRunner      # imported here: dbt is slow to import

    os.environ.update(config.dbt_env())
    config.ensure_dirs()

    project = str(config.DBT_PROJECT_DIR)
    result = dbtRunner().invoke([*args, "--project-dir", project, "--profiles-dir", project])

    counts: dict[str, int] = {}
    for r in getattr(result.result, "results", None) or []:
        status = str(getattr(r, "status", "unknown")).lower()
        counts[status] = counts.get(status, 0) + 1

    if not result.success:
        detail = result.exception or ", ".join(f"{k}={v}" for k, v in counts.items())
        raise RuntimeError(f"dbt {' '.join(args)} failed: {detail}")

    return counts


def build() -> dict:
    """Seeds, models, snapshots-from-history and all data tests, in dependency order."""
    return dbt("build")


def _bi_friendly_select(con, schema: str, table: str) -> str:
    """
    SUM() of a decimal gives DECIMAL(38, x) in DuckDB, wider than Power BI's decimal
    type (about 28 digits). The values themselves are small, so wide decimals are
    exported as DECIMAL(18, x).
    """
    columns = []
    for name, dtype in con.execute(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = ? AND table_name = ? ORDER BY ordinal_position", [schema, table]).fetchall():
        if dtype.startswith("DECIMAL("):
            width, scale = (int(x) for x in dtype[8:-1].split(","))
            if width > 18:
                columns.append(f'CAST("{name}" AS DECIMAL(18, {scale})) AS "{name}"')
                continue
        columns.append(f'"{name}"')
    return f"SELECT {', '.join(columns)} FROM {schema}.{table}"


def export_gold() -> dict:
    """Copies every core/analytics table to data/gold/<table>.parquet (read by Power BI)."""

    config.GOLD_DIR.mkdir(parents=True, exist_ok=True)
    exported = {}

    # Same settings as dbt's connection (dbt keeps it open in this process)
    con = duckdb.connect(str(config.WAREHOUSE_DB))
    try:
        tables = con.execute(f"""
            SELECT table_schema, table_name FROM information_schema.tables
            WHERE table_schema IN {GOLD_SCHEMAS} AND table_type = 'BASE TABLE'
            ORDER BY 1, 2
        """).fetchall()

        for schema, table in tables:
            path = config.GOLD_DIR / f"{table}.parquet"
            tmp = path.with_suffix(".tmp")
            con.execute(f"COPY ({_bi_friendly_select(con, schema, table)}) TO '{tmp.as_posix()}' "
                        "(FORMAT parquet, COMPRESSION zstd)")
            tmp.replace(path)
            exported[table] = con.execute(f"SELECT count(*) FROM {schema}.{table}").fetchone()[0]
    finally:
        con.close()

    return exported
