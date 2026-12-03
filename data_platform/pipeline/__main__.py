"""
Command line for the data platform. Run from the data_platform folder:

    python -m pipeline demo --customers 2000 --days 30    create demo data and load 30 days
    python -m pipeline run [--date 2026-10-20]            the full daily pipeline for one day
    python -m pipeline step extract --date 2026-10-20 --run-id X    one step (used by Airflow)
    python -m pipeline finish --run-id X                  close a run (used by Airflow)
    python -m pipeline status                             recent runs, checks, watermarks, tables
    python -m pipeline docs                               regenerate the data dictionary
    python -m pipeline reset --yes                        delete the local data folder

Set TDP_SOURCE=sqlserver to extract from the real TelecomManagementSystem database
instead of the demo copy (read-only; see README).
"""

import argparse
import shutil
import sys
from datetime import date

from pipeline import config, metadata, run


def _date(value: str) -> date:
    return date.fromisoformat(value)


def cmd_status(_args) -> None:
    import duckdb

    if not config.METADATA_DB.exists():
        print("No runs yet. Start with: python -m pipeline demo")
        return

    con = duckdb.connect(str(config.METADATA_DB), read_only=True)
    print(f"Data folder: {config.DATA_DIR}   Source: {config.source_mode()}\n")
    print("Recent runs:")
    for r in con.execute("""
        SELECT run_id, logical_date, trigger, status,
               round(epoch(finished_at - started_at), 1) AS seconds
        FROM runs ORDER BY started_at DESC LIMIT 8""").fetchall():
        print(f"  {r[0]:<24} {r[1]}  {r[2]:<9} {r[3]:<8} {r[4] if r[4] is not None else '-'} s")

    last = con.execute("SELECT run_id FROM runs ORDER BY started_at DESC LIMIT 1").fetchone()
    if last:
        print(f"\nSteps of {last[0]}:")
        for s in con.execute("""
            SELECT step, status, seconds, rows_out, rows_rejected, message FROM steps
            WHERE run_id = ? ORDER BY started_at""", [last[0]]).fetchall():
            print(f"  {s[0]:<16} {s[1]:<8} {s[2]:>6.1f} s  out={s[3] if s[3] is not None else '-'}"
                  f"  rejected={s[4] if s[4] is not None else '-'}  {s[5] or ''}"[:160])
        checks = con.execute("SELECT check_name, status, detail FROM quality_checks WHERE run_id = ?", [last[0]]).fetchall()
        if checks:
            print("\nQuality checks:")
            for c in checks:
                print(f"  [{c[1].upper():4}] {c[0]}: {c[2]}")

    print("\nWatermarks:")
    for w in con.execute("SELECT table_name, column_name, value, updated_at FROM watermarks ORDER BY 1").fetchall():
        print(f"  {w[0]:<12} {w[1]} > {w[2]:,}  (updated {w[3]:%Y-%m-%d %H:%M})")

    files = con.execute("SELECT count(*), sum(rows_valid), sum(rows_rejected) FROM ingested_files").fetchone()
    print(f"\nCDR files ingested: {files[0]}  valid rows: {files[1] or 0:,}  quarantined: {files[2] or 0:,}")
    con.close()

    if config.WAREHOUSE_DB.exists():
        wh = duckdb.connect(str(config.WAREHOUSE_DB), read_only=True)
        print("\nWarehouse tables:")
        for schema, table in wh.execute("""
            SELECT table_schema, table_name FROM information_schema.tables
            WHERE table_schema IN ('core', 'analytics') ORDER BY 1, 2""").fetchall():
            n = wh.execute(f"SELECT count(*) FROM {schema}.{table}").fetchone()[0]
            print(f"  {schema}.{table:<28} {n:>12,}")
        wh.close()


def main(argv=None) -> int:

    parser = argparse.ArgumentParser(prog="python -m pipeline", description="Telecom data platform")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("demo", help="create the demo source (if missing) and load N days")
    p.add_argument("--customers", type=int, default=2000)
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--history-days", type=int, default=180)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--end", type=_date, default=None, help="last day to load (default: today)")

    p = sub.add_parser("run", help="run the whole pipeline for one day")
    p.add_argument("--date", type=_date, default=date.today())

    p = sub.add_parser("step", help="run one step (used by Airflow)")
    p.add_argument("name", choices=list(run.STEPS))
    p.add_argument("--date", type=_date, required=True)
    p.add_argument("--run-id", required=True)

    p = sub.add_parser("finish", help="mark a run as finished (used by Airflow)")
    p.add_argument("--run-id", required=True)

    sub.add_parser("status", help="show runs, checks, watermarks and table sizes")

    sub.add_parser("docs", help="regenerate docs/DATA_DICTIONARY.md from the dbt project")

    p = sub.add_parser("reset", help="delete the local data folder (never touches SQL Server)")
    p.add_argument("--yes", action="store_true")

    args = parser.parse_args(argv)

    if args.command == "demo":
        if config.source_mode() != "demo":
            print("The demo command only works with TDP_SOURCE=demo.", file=sys.stderr)
            return 2
        run.run_demo(args.customers, args.days, args.history_days, args.seed, args.end)

    elif args.command == "run":
        status = run.run_day(args.date)
        print(f"Run finished: {status}")

    elif args.command == "step":
        metadata.start_run(args.date, "airflow", args.run_id)
        run.STEPS[args.name](args.date, args.run_id)

    elif args.command == "finish":
        status = metadata.finish_run(args.run_id)
        print(f"Run {args.run_id}: {status}")
        return 0 if status == "success" else 1        # so Airflow marks the DAG run failed too

    elif args.command == "status":
        cmd_status(args)

    elif args.command == "docs":
        from pipeline import docs
        print(f"Wrote {docs.generate()}")

    elif args.command == "reset":
        if not args.yes:
            print(f"This deletes {config.DATA_DIR}. Add --yes to confirm.")
            return 1
        shutil.rmtree(config.DATA_DIR, ignore_errors=True)
        print(f"Deleted {config.DATA_DIR}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
