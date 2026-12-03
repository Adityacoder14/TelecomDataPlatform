# Power BI dashboard on the gold layer

The pipeline exports every gold table to `data_platform/data/gold/*.parquet`. Power BI Desktop
(free, Windows) reads these files directly. No database connection or gateway is needed.

This folder has everything to build the report in about 30 minutes:

| File | What it is |
|---|---|
| `gold_queries.pq` | Power Query code that loads the Parquet files (one parameter: the folder) |
| `measures.dax` | All DAX measures (revenue, ARPU, churn, call-drop rate, …) |
| `telecom_theme.json` | Colour theme (View → Themes → Browse for themes) |

> The `.pbix` file itself is not in the repo. Power BI files are binary and can't be generated
> or reviewed as code. Build it once with the steps below, save it as `powerbi/telecom_dashboard.pbix`,
> and add screenshots to the main README. Recruiters look at those first.

## 1. Load the tables

1. Run the pipeline at least once (`python -m pipeline demo`), so the gold files exist.
2. Open Power BI Desktop → **Transform data** → **Manage Parameters** → **New**:
   `GoldFolder` (Text) = full path of `data_platform\data\gold`.
3. Add one query per file as shown in `gold_queries.pq`. You need all `dim_*`, `fct_*` and `mart_*` files.
4. **Close & Apply**.

## 2. Model (star schema)

Model view → drag to create these relationships (all **many-to-one, single direction**, fact → dimension):

| From (many) | To (one) |
|---|---|
| `fct_usage_daily[date_key]` | `dim_date[date_key]` |
| `fct_usage_daily[sim_key]` | `dim_sim[sim_key]` |
| `fct_usage_daily[customer_id]` | `dim_customer[customer_id]` |
| `fct_usage_daily[plan_id]` | `dim_plan[plan_id]` |
| `fct_cell_daily[date_key]` | `dim_date[date_key]` |
| `fct_cell_daily[cell_id]` | `dim_cell[cell_id]` |
| `fct_recharges[date_key]` | `dim_date[date_key]` |
| `fct_recharges[customer_id]` | `dim_customer[customer_id]` |
| `fct_recharges[plan_id]` | `dim_plan[plan_id]` |
| `fct_bills[date_key]` | `dim_date[date_key]` |
| `fct_bills[customer_id]` | `dim_customer[customer_id]` |
| `fct_bills[plan_id]` | `dim_plan[plan_id]` |
| `fct_payments[date_key]` | `dim_date[date_key]` |
| `fct_payments[customer_id]` | `dim_customer[customer_id]` |
| `fct_tickets[date_key]` | `dim_date[date_key]` |
| `fct_tickets[customer_id]` | `dim_customer[customer_id]` |
| `mart_customer_360[customer_id]` | `dim_customer[customer_id]` (one-to-one) |
| `mart_cell_quality_30d[cell_id]` | `dim_cell[cell_id]` (one-to-one) |

Then:
- Select `dim_date` → **Mark as date table** → column `date`.
- Don't link `dim_sim` to `dim_customer` or `dim_plan`. Each fact already links to them directly,
  and the extra path would make filters ambiguous.
- Sort `dim_date[month_name]` by `dim_date[month]`.

## 3. Measures

Create a table `_Measures` (Home → Enter data → Load) and add each measure from `measures.dax`.
Format: revenue measures as Currency (₹), rates as Percentage (1 decimal).

## 4. Report pages (suggested layout)

**1. Executive overview**
- Cards: Total Revenue, Active SIMs, ARPU (latest month), Monthly Churn Rate (latest), Call Drop Rate, Outstanding
- Line chart: `mart_revenue_monthly` month_start × recharge_revenue and billed_revenue
- Clustered bar: Total Revenue by `dim_plan[plan_type]` and `dim_plan[plan_name]`
- Slicer: `dim_date[year_month]`

**2. Network quality**
- Map (or Azure Map): `dim_cell` latitude/longitude, bubble size = Calls, colour = Cell Drop Rate
- Table: `mart_cell_quality_30d`, sorted by drop_rate, with conditional formatting on drop_rate
- Line chart: Call Drop Rate by `dim_date[date]`
- Card: Problem Cells

**3. Customers and churn**
- Column chart: `mart_churn_monthly` year_month × churn_rate
- Donut: customers by `dim_customer[customer_status]`
- Table "at-risk customers" from `mart_customer_360`: customer_name, city, drop_rate_30d, overdue_amount,
  open_tickets, data_change_pct. Filter customer_status = Active, sort by drop_rate_30d.
- Bar: tickets by `fct_tickets[category]`

**4. Plans**
- Clustered bar: `mart_plan_utilisation` plan_name × share_under_20pct and share_over_90pct
  (customers paying for far more than they use, or about to outgrow their plan)
- Table: plan_name, active_sims, avg_data_utilisation, monthly_revenue_at_list_price

## 5. Refresh

After each pipeline run (by hand or by Airflow), click **Refresh** in Power BI.
The demo data is synthetic, so say so on the report (for example a text box: *"Demo data, synthetic"*).
