"""
DATA DICTIONARY: generated from dbt's own metadata (descriptions in the .yml files +
real column types from the warehouse), so it can never drift from the actual tables.

    python -m pipeline docs      ->  data_platform/docs/DATA_DICTIONARY.md
"""

import json

from pipeline import config, transform

# Descriptions for columns that mean the same thing in every model
COMMON = {
    "customer_id": "Customer ID from the app.",
    "sim_id": "SIM card ID from the app.",
    "sim_key": "Surrogate key of the SIM version valid at the time (joins dim_sim).",
    "sim_number": "SIM / mobile number.",
    "plan_id": "Plan ID from the app (the plan valid at the time, for facts).",
    "plan_name": "Plan name.",
    "plan_type": "Prepaid or Postpaid.",
    "date_key": "Day as yyyymmdd (joins dim_date).",
    "usage_date": "Day the usage happened.",
    "cell_id": "Cell tower ID (joins dim_cell).",
    "city": "City.",
    "status": "Status in the app at the time of the latest snapshot / version.",
    "monthly_price": "Plan price per month (INR, excl. GST).",
    "data_allowance_gb": "Data included in the plan per month (GB).",
    "calls": "Voice calls.",
    "dropped_calls": "Calls that disconnected unexpectedly.",
    "failed_calls": "Calls that could not be connected.",
    "data_sessions": "Mobile data sessions.",
    "sms_count": "SMS sent.",
    "loaded_at": "When the row was last (re)built by dbt.",
    "as_of_date": "Snapshot date the row comes from.",
    "amount": "Amount in INR.",
    "payment_mode": "UPI, Card, Cash or NetBanking.",
    "customer_name": "Customer's full name.",
    "area": "Area / neighbourhood of the cell tower.",
    "technology": "4G or 5G.",
    "year_month": "Month as YYYY-MM.",
    "month_start": "First day of the month.",
    # dates and calendar
    "date": "Calendar day.", "year": "Year.", "quarter": "Quarter (1-4).", "month": "Month number (1-12).",
    "month_name": "Month name.", "week_of_year": "ISO week number.", "day_of_week": "ISO day of week (1 = Monday).",
    "day_name": "Day name.", "is_weekend": "Saturday or Sunday.",
    "registration_date": "Day the customer registered.", "activation_date": "Day the SIM was activated.",
    "recharge_date": "Day of the recharge.", "payment_date": "Day of the payment.", "ticket_date": "Day the ticket was raised.",
    "bill_date": "Day the bill was issued.", "due_date": "Day the bill must be paid by.",
    "commissioned_date": "Day the cell tower went live.", "churn_date": "Day the customer's last SIM became inactive.",
    "last_usage_date": "Last day any of the customer's SIMs used the network.",
    # IDs
    "bill_id": "Bill ID from the app.", "payment_id": "Payment ID from the app.", "recharge_id": "Recharge ID from the app.",
    "ticket_id": "Support ticket ID from the app.",
    # customer / SIM
    "phone_masked": "Phone number with only the last 4 digits kept.",
    "email_domain": "Domain of the email address (the address itself is not stored).",
    "email_hash": "SHA-256 of the lower-case email (match records without storing the address).",
    "sims_total": "SIM cards the customer has (any status).", "sims_active": "SIM cards that are Active.",
    "sims_suspended": "SIM cards that are Suspended.", "customer_status": "Active, Suspended, Churned or No SIM.",
    "tenure_days": "Days since registration.", "current_plans": "Plans on the customer's non-inactive SIMs.",
    "version_number": "1 for the first version of the SIM, then +1 per change.",
    "valid_from": "First day this version applies.", "valid_to": "Last day this version applies (9999-12-31 = still current).",
    "is_current": "True for the version valid now.", "is_deleted_in_source": "The SIM no longer exists in the app.",
    "latitude": "Latitude of the tower.", "longitude": "Longitude of the tower.",
    "voice_minutes": "Call minutes (in plans: minutes included per month).",
    # money
    "base_amount": "Bill amount before GST (INR).", "gst_amount": "18% GST, computed by SQL Server (INR).",
    "total_amount": "Bill amount incl. GST (INR).", "paid_amount": "Paid so far on the bill (INR).",
    "payments": "Number of payments made on the bill.", "days_to_pay": "Days from bill date to full payment (paid bills).",
    "paid_after_due_date": "The payment was made after the bill's due date.",
    "recharge_revenue": "Prepaid recharges (INR).", "billed_revenue": "Postpaid bills before GST (INR).",
    "total_revenue": "Recharges + bills before GST (INR).", "billed_total_incl_gst": "Postpaid bills incl. GST (INR).",
    "collected": "Payments received on bills (INR).", "recharges": "Number of recharges.", "bills": "Number of bills.",
    "active_sims": "Active SIM cards.", "revenue_growth_pct": "Revenue change vs the previous month in % (complete months only).",
    "avg_monthly_spend_90d": "Average monthly spend over the last 90 days (recharges + bills before GST).",
    "overdue_amount": "Unpaid balance on overdue bills (INR).", "overdue_bills": "Number of overdue bills.",
    "monthly_revenue_at_list_price": "Active SIMs x plan price.",
    # tickets
    "subject": "Ticket subject.", "category": "Keyword-based category (Network, Billing, Recharge, SIM & Activation, Plan Change, Other).",
    "priority": "Low, Medium or High.", "is_open": "Status is Open or In Progress.",
    "open_tickets": "Tickets still Open or In Progress.", "tickets_90d": "Tickets raised in the last 90 days.",
    "network_tickets_90d": "Network tickets raised in the last 90 days.",
    # usage and network
    "cells_used": "Different cell towers used that day.", "dropped_data_sessions": "Data sessions that dropped.",
    "data_gb": "Mobile data (GB).", "unique_sims": "Different SIMs that used the cell that day.",
    "failure_rate": "Failed calls / calls.", "data_drop_rate": "Dropped data sessions / data sessions.",
    "avg_daily_sims": "Average SIMs per day on the cell.", "rank_in_city": "1 = worst drop rate in its city.",
    "avg_data_gb": "Average data per SIM in the last 30 days (GB).",
    "avg_data_utilisation": "Average share of the data allowance used (1 = 100%).",
    "avg_voice_utilisation": "Average share of the call minutes used (1 = 100%).",
    "data_gb_30d": "Data used in the last 30 days (GB).", "data_gb_prev_30d": "Data used in the 30 days before that (GB).",
    "calls_30d": "Calls in the last 30 days.",
    "active_at_start": "SIMs active on the first day of the month.", "sims_churned": "SIMs that became inactive in the month.",
    "starts_before_first_snapshot": "The month began before the pipeline's first snapshot (partial month).",
}

LAYERS = [
    ("core", "Gold - star schema (dimensions and facts)"),
    ("analytics", "Gold - analytics marts"),
    ("intermediate", "Silver - intermediate models"),
    ("staging", "Silver - staging models (cleaned source data)"),
]


def generate() -> str:
    transform.dbt("docs", "generate")

    target = config.DBT_PROJECT_DIR / "target"
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    catalog = json.loads((target / "catalog.json").read_text(encoding="utf-8"))

    models = [n for n in manifest["nodes"].values() if n["resource_type"] == "model"]
    tests_by_model: dict[str, list[str]] = {}
    for n in manifest["nodes"].values():
        if n["resource_type"] == "test":
            for dep in n["depends_on"]["nodes"]:
                tests_by_model.setdefault(dep, []).append(n["name"])

    lines = [
        "# Data dictionary",
        "",
        "Generated from the dbt project by `python -m pipeline docs` - do not edit by hand.",
        "Column types are read from the warehouse; descriptions come from the `.yml` files.",
        "",
    ]

    for schema, title in LAYERS:
        layer = sorted((m for m in models if m["schema"] == schema), key=lambda m: m["name"])
        if not layer:
            continue
        lines += [f"## {title}", ""]

        for m in layer:
            columns = catalog["nodes"].get(m["unique_id"], {}).get("columns", {})
            stats = catalog["nodes"].get(m["unique_id"], {}).get("stats", {})
            materialized = m["config"]["materialized"]
            n_tests = len(tests_by_model.get(m["unique_id"], []))

            lines += [f"### `{schema}.{m['name']}`", ""]
            if m.get("description"):
                lines += [" ".join(m["description"].split()), ""]
            lines += [f"*Materialized as {materialized} - {n_tests} data test(s)*", ""]

            if columns:
                lines += ["| Column | Type | Description |", "|---|---|---|"]
                documented = {k.lower(): v for k, v in m.get("columns", {}).items()}
                for col in sorted(columns.values(), key=lambda c: c["index"]):
                    desc = documented.get(col["name"].lower(), {}).get("description", "") \
                        or COMMON.get(col["name"].lower(), "")
                    lines.append(f"| `{col['name']}` | {col['type']} | {' '.join(desc.split())} |")
                lines.append("")

    path = config.PLATFORM_DIR / "docs" / "DATA_DICTIONARY.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return str(path)
