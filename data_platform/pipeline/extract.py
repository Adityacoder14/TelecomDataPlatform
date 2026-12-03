"""
EXTRACT: source database -> bronze Parquet
==========================================

Reads the app's operational tables (SQL Server, or the demo SQLite copy) READ-ONLY
and writes them to the data lake as Parquet files.

Two load patterns, chosen per table:

  snapshot      Tables whose rows CHANGE (a SIM's plan or status, a bill becoming Paid,
                a ticket being resolved). The whole table is copied once per logical date:
                    bronze/oltp/<table>/snapshot_date=YYYY-MM-DD/data.parquet
                Keeping every daily snapshot lets dbt rebuild full change history
                (SCD Type 2) at any time.

  incremental   Append-only tables (recharges, payments). Only rows with an ID above the
                last watermark are read:
                    bronze/oltp/<table>/extract_date=YYYY-MM-DD/batch_<from>_<to>.parquet
                The watermark is saved only after the file is written, so a failed run
                simply re-reads the same rows next time (at-least-once; dbt de-duplicates).

Columns are listed explicitly (never SELECT *), and the Users table (password hashes)
is deliberately never extracted.
"""

from dataclasses import dataclass
from datetime import date, datetime, timezone

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from sqlalchemy import create_engine, text

from pipeline import config, metadata


@dataclass(frozen=True)
class SourceTable:
    name: str                 # name in the lake / warehouse
    source: str               # table name in the app's database
    columns: dict             # column -> "int" | "float" | "str" | "date"
    mode: str                 # "snapshot" or "incremental"
    key: str | None = None    # watermark column for incremental tables


TABLES = [
    SourceTable("customers", "Customers", {
        "CustomerID": "int", "FirstName": "str", "LastName": "str", "Phone": "str",
        "Email": "str", "City": "str", "RegistrationDate": "date"}, "snapshot"),
    SourceTable("plans", "Plans", {
        "PlanID": "int", "PlanName": "str", "PlanType": "str", "MonthlyPrice": "float",
        "DataAllowanceGB": "float", "VoiceMinutes": "int", "SMSCount": "int"}, "snapshot"),
    SourceTable("sim_cards", "SIMCards", {
        "SIMID": "int", "SIMNumber": "str", "CustomerID": "int", "PlanID": "int",
        "ActivationDate": "date", "Status": "str"}, "snapshot"),
    SourceTable("bills", "Bills", {
        "BillID": "int", "CustomerID": "int", "SIMID": "int", "BillDate": "date", "DueDate": "date",
        "BaseAmount": "float", "GSTAmount": "float", "TotalAmount": "float", "Status": "str"}, "snapshot"),
    SourceTable("support_tickets", "SupportTickets", {
        "TicketID": "int", "CustomerID": "int", "Subject": "str", "Description": "str",
        "TicketDate": "date", "Status": "str", "Priority": "str"}, "snapshot"),
    SourceTable("recharges", "Recharges", {
        "RechargeID": "int", "SIMID": "int", "RechargeDate": "date", "Amount": "float",
        "PaymentMode": "str"}, "incremental", key="RechargeID"),
    SourceTable("payments", "Payments", {
        "PaymentID": "int", "BillID": "int", "PaymentDate": "date", "Amount": "float",
        "PaymentMode": "str"}, "incremental", key="PaymentID"),
]

ARROW_TYPES = {"int": pa.int64(), "float": pa.float64(), "str": pa.string(), "date": pa.date32()}


def _to_arrow(df: pd.DataFrame, table: SourceTable, run_id: str, extracted_at: datetime) -> pa.Table:
    """Fixed, explicit types - the same Parquet schema whatever the source database returns."""

    arrays, fields = [], []

    for col, kind in table.columns.items():
        values = df[col] if col in df else pd.Series([None] * len(df))

        if kind == "date":
            values = pd.to_datetime(values, errors="coerce").dt.date
        elif kind == "int":
            values = pd.to_numeric(values, errors="coerce").astype("Int64")
        elif kind == "float":
            values = pd.to_numeric(values, errors="coerce").astype("float64")
        else:
            values = values.astype("object").where(values.notna(), None)

        arrays.append(pa.array(values.tolist(), type=ARROW_TYPES[kind]))
        fields.append(pa.field(col, ARROW_TYPES[kind]))

    n = len(df)
    arrays += [pa.array([extracted_at] * n, pa.timestamp("us")), pa.array([run_id] * n, pa.string()),
               pa.array([config.source_mode()] * n, pa.string())]
    fields += [pa.field("_extracted_at", pa.timestamp("us")), pa.field("_run_id", pa.string()),
               pa.field("_source", pa.string())]

    return pa.Table.from_arrays(arrays, schema=pa.schema(fields))


def _write(table: pa.Table, path) -> None:
    """Write to a temporary file, then rename: a crash never leaves half a file behind."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    pq.write_table(table, tmp, compression="zstd")
    tmp.replace(path)


def extract_all(logical_date: date, run_id: str) -> dict:
    """Extracts every source table. Returns {table: rows written}."""

    engine = create_engine(config.source_url())
    extracted_at = datetime.now(timezone.utc).replace(tzinfo=None)
    written = {}

    try:
        with engine.connect() as con:

            for t in TABLES:
                cols = ", ".join(t.columns)

                if t.mode == "snapshot":
                    df = pd.read_sql(text(f"SELECT {cols} FROM {t.source}"), con)
                    path = config.BRONZE_DIR / "oltp" / t.name / f"snapshot_date={logical_date}" / "data.parquet"
                    _write(_to_arrow(df, t, run_id, extracted_at), path)

                else:
                    since = metadata.get_watermark(t.name)
                    df = pd.read_sql(
                        text(f"SELECT {cols} FROM {t.source} WHERE {t.key} > :since ORDER BY {t.key}"),
                        con, params={"since": since},
                    )
                    if len(df):
                        top = int(df[t.key].max())
                        path = (config.BRONZE_DIR / "oltp" / t.name / f"extract_date={logical_date}"
                                / f"batch_{since + 1}_{top}.parquet")
                        _write(_to_arrow(df, t, run_id, extracted_at), path)
                        metadata.set_watermark(t.name, t.key, top)

                written[t.name] = len(df)
    finally:
        engine.dispose()

    return written


def source_counts() -> dict:
    """Row counts in the source right now (for reconciliation checks)."""
    engine = create_engine(config.source_url())
    try:
        with engine.connect() as con:
            return {t.name: int(con.execute(text(f"SELECT COUNT(*) FROM {t.source}")).scalar_one()) for t in TABLES}
    finally:
        engine.dispose()
