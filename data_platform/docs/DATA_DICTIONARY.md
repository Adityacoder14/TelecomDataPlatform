# Data dictionary

Generated from the dbt project by `python -m pipeline docs` - do not edit by hand.
Column types are read from the warehouse; descriptions come from the `.yml` files.

## Gold - star schema (dimensions and facts)

### `core.dim_cell`

Cell towers (reference data, dbt seed).

*Materialized as table - 3 data test(s)*

| Column | Type | Description |
|---|---|---|
| `cell_id` | VARCHAR | Cell tower ID (joins dim_cell). |
| `city` | VARCHAR | City. |
| `area` | VARCHAR | Area / neighbourhood of the cell tower. |
| `technology` | VARCHAR | 4G or 5G. |
| `latitude` | DOUBLE | Latitude of the tower. |
| `longitude` | DOUBLE | Longitude of the tower. |
| `commissioned_date` | DATE | Day the cell tower went live. |

### `core.dim_customer`

Customers (current attributes, personal data masked) with status derived from their SIM history.

*Materialized as table - 5 data test(s)*

| Column | Type | Description |
|---|---|---|
| `customer_id` | BIGINT | Customer ID from the app. |
| `customer_name` | VARCHAR | Customer's full name. |
| `phone_masked` | VARCHAR | Phone number with only the last 4 digits kept. |
| `email_domain` | VARCHAR | Domain of the email address (the address itself is not stored). |
| `email_hash` | VARCHAR | SHA-256 of the lower-case email (match records without storing the address). |
| `city` | VARCHAR | City. |
| `registration_date` | DATE | Day the customer registered. |
| `tenure_days` | BIGINT | Days since registration. |
| `customer_status` | VARCHAR | Active (has an active SIM), Suspended, Churned (all SIMs inactive) or No SIM. |
| `churn_date` | DATE | Day the customer's last SIM became inactive (churned customers only). |
| `sims_total` | BIGINT | SIM cards the customer has (any status). |
| `sims_active` | BIGINT | SIM cards that are Active. |
| `sims_suspended` | BIGINT | SIM cards that are Suspended. |

### `core.dim_date`

Calendar 2024-2027. One row per day.

*Materialized as table - 3 data test(s)*

| Column | Type | Description |
|---|---|---|
| `date_key` | INTEGER | Day as an integer yyyymmdd - the key facts use. |
| `date` | DATE | Calendar day. |
| `year` | BIGINT | Year. |
| `quarter` | BIGINT | Quarter (1-4). |
| `month` | BIGINT | Month number (1-12). |
| `month_name` | VARCHAR | Month name. |
| `year_month` | VARCHAR | Month as YYYY-MM. |
| `month_start` | DATE | First day of the month. |
| `week_of_year` | BIGINT | ISO week number. |
| `day_of_week` | BIGINT | ISO day of week (1 = Monday). |
| `day_name` | VARCHAR | Day name. |
| `is_weekend` | BOOLEAN | Saturday or Sunday. |

### `core.dim_plan`

Plans with price and allowances.

*Materialized as table - 3 data test(s)*

| Column | Type | Description |
|---|---|---|
| `plan_id` | BIGINT | Plan ID from the app (the plan valid at the time, for facts). |
| `plan_name` | VARCHAR | Plan name. |
| `plan_type` | VARCHAR | Prepaid or Postpaid. |
| `monthly_price` | DECIMAL(10,2) | Plan price per month (INR, excl. GST). |
| `data_allowance_gb` | DOUBLE | Data included in the plan per month (GB). |
| `voice_minutes` | BIGINT | Call minutes (in plans: minutes included per month). |
| `sms_count` | BIGINT | SMS sent. |
| `price_per_gb` | DOUBLE | Monthly price divided by the data allowance. |

### `core.dim_sim`

SIM cards, SCD Type 2 - one row per version (plan, status or owner change).

*Materialized as table - 7 data test(s)*

| Column | Type | Description |
|---|---|---|
| `sim_key` | VARCHAR | Surrogate key of the version. Facts join on this. |
| `sim_id` | BIGINT | SIM card ID from the app. |
| `sim_number` | VARCHAR | SIM / mobile number. |
| `customer_id` | BIGINT | Customer ID from the app. |
| `plan_id` | BIGINT | Plan ID from the app (the plan valid at the time, for facts). |
| `status` | VARCHAR | Status in the app at the time of the latest snapshot / version. |
| `activation_date` | DATE | Day the SIM was activated. |
| `version_number` | BIGINT | 1 for the first version of the SIM, then +1 per change. |
| `valid_from` | DATE | First day this version applies. |
| `valid_to` | DATE | Last day this version applies (9999-12-31 = still current). |
| `is_current` | BOOLEAN | True for the version valid now. |
| `is_deleted_in_source` | BOOLEAN | The SIM no longer exists in the app. |

### `core.fct_bills`

Postpaid bills with paid amount, balance and days to pay.

*Materialized as table - 5 data test(s)*

| Column | Type | Description |
|---|---|---|
| `bill_id` | BIGINT | Bill ID from the app. |
| `customer_id` | BIGINT | Customer ID from the app. |
| `sim_id` | BIGINT | SIM card ID from the app. |
| `sim_key` | VARCHAR | Surrogate key of the SIM version valid at the time (joins dim_sim). |
| `plan_id` | BIGINT | Plan ID from the app (the plan valid at the time, for facts). |
| `bill_date` | DATE | Day the bill was issued. |
| `date_key` | INTEGER | Day as yyyymmdd (joins dim_date). |
| `due_date` | DATE | Day the bill must be paid by. |
| `base_amount` | DECIMAL(12,2) | Bill amount before GST (INR). |
| `gst_amount` | DECIMAL(12,2) | 18% GST, computed by SQL Server (INR). |
| `total_amount` | DECIMAL(12,2) | Bill amount incl. GST (INR). |
| `paid_amount` | DECIMAL(38,2) | Paid so far on the bill (INR). |
| `balance` | DECIMAL(38,2) | Amount still owed (incl. GST). |
| `status` | VARCHAR | Status in the app at the time of the latest snapshot / version. |
| `payments` | BIGINT | Number of payments made on the bill. |
| `days_to_pay` | BIGINT | Days from bill date to full payment (paid bills). |
| `paid_on_time` | BOOLEAN | Fully paid on or before the due date. |

### `core.fct_cell_daily`

Calls, drops and data per cell tower per day (network quality).

*Materialized as incremental - 2 data test(s)*

| Column | Type | Description |
|---|---|---|
| `cell_id` | VARCHAR | Cell tower ID (joins dim_cell). |
| `usage_date` | DATE | Day the usage happened. |
| `date_key` | INTEGER | Day as yyyymmdd (joins dim_date). |
| `calls` | BIGINT | Voice calls. |
| `dropped_calls` | BIGINT | Calls that disconnected unexpectedly. |
| `failed_calls` | BIGINT | Calls that could not be connected. |
| `data_sessions` | BIGINT | Mobile data sessions. |
| `dropped_data_sessions` | BIGINT | Data sessions that dropped. |
| `data_gb` | DOUBLE | Mobile data (GB). |
| `unique_sims` | BIGINT | Different SIMs that used the cell that day. |
| `loaded_at` | TIMESTAMP WITH TIME ZONE | When the row was last (re)built by dbt. |

### `core.fct_payments`

Payments against bills.

*Materialized as table - 3 data test(s)*

| Column | Type | Description |
|---|---|---|
| `payment_id` | BIGINT | Payment ID from the app. |
| `bill_id` | BIGINT | Bill ID from the app. |
| `customer_id` | BIGINT | Customer ID from the app. |
| `sim_id` | BIGINT | SIM card ID from the app. |
| `payment_date` | DATE | Day of the payment. |
| `date_key` | INTEGER | Day as yyyymmdd (joins dim_date). |
| `amount` | DECIMAL(12,2) | Amount in INR. |
| `payment_mode` | VARCHAR | UPI, Card, Cash or NetBanking. |
| `paid_after_due_date` | BOOLEAN | The payment was made after the bill's due date. |

### `core.fct_recharges`

Prepaid recharges, linked to the SIM version (plan) valid that day.

*Materialized as table - 4 data test(s)*

| Column | Type | Description |
|---|---|---|
| `recharge_id` | BIGINT | Recharge ID from the app. |
| `sim_id` | BIGINT | SIM card ID from the app. |
| `sim_key` | VARCHAR | Surrogate key of the SIM version valid at the time (joins dim_sim). |
| `customer_id` | BIGINT | Customer ID from the app. |
| `plan_id` | BIGINT | Plan ID from the app (the plan valid at the time, for facts). |
| `recharge_date` | DATE | Day of the recharge. |
| `date_key` | INTEGER | Day as yyyymmdd (joins dim_date). |
| `amount` | DECIMAL(12,2) | Amount in INR. |
| `payment_mode` | VARCHAR | UPI, Card, Cash or NetBanking. |

### `core.fct_tickets`

Support tickets (latest status) with a keyword category.

*Materialized as table - 3 data test(s)*

| Column | Type | Description |
|---|---|---|
| `ticket_id` | BIGINT | Support ticket ID from the app. |
| `customer_id` | BIGINT | Customer ID from the app. |
| `ticket_date` | DATE | Day the ticket was raised. |
| `date_key` | INTEGER | Day as yyyymmdd (joins dim_date). |
| `subject` | VARCHAR | Ticket subject. |
| `category` | VARCHAR | Keyword-based category (Network, Billing, Recharge, SIM & Activation, Plan Change, Other). |
| `status` | VARCHAR | Status in the app at the time of the latest snapshot / version. |
| `priority` | VARCHAR | Low, Medium or High. |
| `is_open` | BOOLEAN | Status is Open or In Progress. |

### `core.fct_usage_daily`

Network usage per SIM per day, built incrementally from CDR events. Each run recomputes the last few days (var late_arrival_days) so late events land on the right day.

*Materialized as incremental - 5 data test(s)*

| Column | Type | Description |
|---|---|---|
| `sim_id` | BIGINT | SIM card ID from the app. |
| `usage_date` | DATE | Day the usage happened. |
| `date_key` | INTEGER | Day as yyyymmdd (joins dim_date). |
| `sim_key` | VARCHAR | SIM version valid on that day (so usage is linked to the plan at the time). |
| `customer_id` | BIGINT | Customer ID from the app. |
| `plan_id` | BIGINT | Plan ID from the app (the plan valid at the time, for facts). |
| `data_mb` | DOUBLE | Mobile data used, in MB. |
| `data_sessions` | BIGINT | Mobile data sessions. |
| `voice_minutes` | DOUBLE | Call minutes. |
| `calls` | BIGINT | Voice calls. |
| `dropped_calls` | BIGINT | Calls that disconnected unexpectedly. |
| `failed_calls` | BIGINT | Calls that could not be connected. |
| `sms_count` | BIGINT | SMS sent. |
| `cells_used` | BIGINT | Different cell towers used that day. |
| `loaded_at` | TIMESTAMP WITH TIME ZONE | When the row was last (re)built by dbt. |

## Gold - analytics marts

### `analytics.mart_cell_quality_30d`

Call-drop and failure rates per cell tower over the last 30 days, ranked within each city.

*Materialized as table - 2 data test(s)*

| Column | Type | Description |
|---|---|---|
| `cell_id` | VARCHAR | Cell tower ID (joins dim_cell). |
| `city` | VARCHAR | City. |
| `area` | VARCHAR | Area / neighbourhood of the cell tower. |
| `technology` | VARCHAR | 4G or 5G. |
| `calls` | HUGEINT | Voice calls. |
| `dropped_calls` | HUGEINT | Calls that disconnected unexpectedly. |
| `drop_rate` | DOUBLE | Dropped calls / calls. |
| `failure_rate` | DOUBLE | Failed calls / calls. |
| `data_drop_rate` | DOUBLE | Dropped data sessions / data sessions. |
| `data_gb` | DOUBLE | Mobile data (GB). |
| `avg_daily_sims` | DOUBLE | Average SIMs per day on the cell. |
| `is_problem_cell` | BOOLEAN | At least 200 calls and a drop rate above var problem_cell_drop_rate (3%). |
| `rank_in_city` | BIGINT | 1 = worst drop rate in its city. |

### `analytics.mart_churn_monthly`

Monthly SIM churn rate (SIMs deactivated / SIMs active at month start).

*Materialized as table - 2 data test(s)*

| Column | Type | Description |
|---|---|---|
| `month_start` | DATE | First day of the month. |
| `year_month` | VARCHAR | Month as YYYY-MM. |
| `active_at_start` | BIGINT | SIMs active on the first day of the month. |
| `sims_churned` | BIGINT | SIMs that became inactive in the month. |
| `churn_rate` | DOUBLE | Share of SIMs active at the start of the month that became inactive during it. |
| `starts_before_first_snapshot` | BOOLEAN | The month began before the pipeline's first snapshot (partial month). |

### `analytics.mart_customer_360`

One row per customer with status, spend, usage trend, network experience, overdue bills and complaints - a feature table for retention work or a future churn model.

*Materialized as table - 2 data test(s)*

| Column | Type | Description |
|---|---|---|
| `customer_id` | BIGINT | Customer ID from the app. |
| `customer_name` | VARCHAR | Customer's full name. |
| `city` | VARCHAR | City. |
| `customer_status` | VARCHAR | Active, Suspended, Churned or No SIM. |
| `churn_date` | DATE | Day the customer's last SIM became inactive. |
| `tenure_days` | BIGINT | Days since registration. |
| `sims_total` | BIGINT | SIM cards the customer has (any status). |
| `sims_active` | BIGINT | SIM cards that are Active. |
| `current_plans` | VARCHAR | Plans on the customer's non-inactive SIMs. |
| `avg_monthly_spend_90d` | DOUBLE | Average monthly spend over the last 90 days (recharges + bills before GST). |
| `data_gb_30d` | DOUBLE | Data used in the last 30 days (GB). |
| `data_gb_prev_30d` | DOUBLE | Data used in the 30 days before that (GB). |
| `data_change_pct` | DOUBLE | Data used in the last 30 days vs the 30 days before, in %. Empty until the warehouse holds 60 days of network data (a partial window would mislead). |
| `calls_30d` | HUGEINT | Calls in the last 30 days. |
| `drop_rate_30d` | DOUBLE | Share of this customer's calls that dropped in the last 30 days. |
| `last_usage_date` | DATE | Last day any of the customer's SIMs used the network. |
| `days_since_last_usage` | BIGINT | Days since any SIM of the customer last used the network. |
| `overdue_amount` | DECIMAL(38,2) | Unpaid balance on overdue bills (INR). |
| `overdue_bills` | BIGINT | Number of overdue bills. |
| `open_tickets` | BIGINT | Tickets still Open or In Progress. |
| `tickets_90d` | BIGINT | Tickets raised in the last 90 days. |
| `network_tickets_90d` | BIGINT | Network tickets raised in the last 90 days. |

### `analytics.mart_plan_utilisation`

How much of their plan active SIMs used in the last 30 days (up-sell / down-sell signals).

*Materialized as table - 2 data test(s)*

| Column | Type | Description |
|---|---|---|
| `plan_id` | BIGINT | Plan ID from the app (the plan valid at the time, for facts). |
| `plan_name` | VARCHAR | Plan name. |
| `plan_type` | VARCHAR | Prepaid or Postpaid. |
| `monthly_price` | DECIMAL(10,2) | Plan price per month (INR, excl. GST). |
| `data_allowance_gb` | DOUBLE | Data included in the plan per month (GB). |
| `active_sims` | BIGINT | Active SIM cards. |
| `avg_data_gb` | DOUBLE | Average data per SIM in the last 30 days (GB). |
| `avg_data_utilisation` | DOUBLE | Average share of the data allowance used (1 = 100%). |
| `share_under_20pct` | DOUBLE | Share of SIMs that used less than 20% of their data allowance. |
| `share_over_90pct` | DOUBLE | Share of SIMs that used more than 90% of their data allowance. |
| `avg_voice_utilisation` | DOUBLE | Average share of the call minutes used (1 = 100%). |
| `monthly_revenue_at_list_price` | DECIMAL(29,2) | Active SIMs x plan price. |

### `analytics.mart_revenue_monthly`

Revenue by month: prepaid recharges + postpaid bills (excl. GST), collections, and ARPU (revenue per active SIM). ARPU is only shown for months covered by SIM snapshots.

*Materialized as table - 2 data test(s)*

| Column | Type | Description |
|---|---|---|
| `month_start` | DATE | First day of the month. |
| `year_month` | VARCHAR | Month as YYYY-MM. |
| `recharge_revenue` | DECIMAL(38,2) | Prepaid recharges (INR). |
| `billed_revenue` | DECIMAL(38,2) | Postpaid bills before GST (INR). |
| `total_revenue` | DECIMAL(38,2) | Recharges + bills before GST (INR). |
| `billed_total_incl_gst` | DECIMAL(38,2) | Postpaid bills incl. GST (INR). |
| `collected` | DECIMAL(38,2) | Payments received on bills (INR). |
| `recharges` | BIGINT | Number of recharges. |
| `bills` | BIGINT | Number of bills. |
| `active_sims` | BIGINT | Active SIM cards. |
| `is_partial_month` | BOOLEAN | True when the data does not cover the whole month (the first and the current month). |
| `arpu` | DOUBLE | Average revenue per active SIM at month end. |
| `revenue_growth_pct` | DOUBLE | Revenue change vs the previous month in % (complete months only). |

## Silver - intermediate models

### `intermediate.int_cdr__events_with_sim`

Events joined point-in-time to the SIM version valid on the event date.

*Materialized as view - 1 data test(s)*

| Column | Type | Description |
|---|---|---|
| `event_id` | VARCHAR |  |
| `sim_number` | VARCHAR | SIM / mobile number. |
| `event_type` | VARCHAR |  |
| `event_start` | TIMESTAMP |  |
| `event_date` | DATE |  |
| `event_hour` | BIGINT |  |
| `duration_sec` | INTEGER |  |
| `data_mb` | DOUBLE |  |
| `cell_id` | VARCHAR | Cell tower ID (joins dim_cell). |
| `call_result` | VARCHAR |  |
| `is_dropped` | BOOLEAN |  |
| `is_failed` | BOOLEAN |  |
| `load_date` | DATE |  |
| `source_file` | VARCHAR |  |
| `ingested_at` | TIMESTAMP |  |
| `sim_key` | VARCHAR | Surrogate key of the SIM version valid at the time (joins dim_sim). |
| `sim_id` | BIGINT | SIM card ID from the app. |
| `customer_id` | BIGINT | Customer ID from the app. |
| `plan_id` | BIGINT | Plan ID from the app (the plan valid at the time, for facts). |

### `intermediate.int_cdr__orphan_events`

Events whose SIM number is unknown. Their share is limited by a test.

*Materialized as view - 1 data test(s)*

| Column | Type | Description |
|---|---|---|
| `event_id` | VARCHAR |  |
| `sim_number` | VARCHAR | SIM / mobile number. |
| `event_type` | VARCHAR |  |
| `event_start` | TIMESTAMP |  |
| `event_date` | DATE |  |
| `event_hour` | BIGINT |  |
| `duration_sec` | INTEGER |  |
| `data_mb` | DOUBLE |  |
| `cell_id` | VARCHAR | Cell tower ID (joins dim_cell). |
| `call_result` | VARCHAR |  |
| `is_dropped` | BOOLEAN |  |
| `is_failed` | BOOLEAN |  |
| `load_date` | DATE |  |
| `source_file` | VARCHAR |  |
| `ingested_at` | TIMESTAMP |  |

### `intermediate.int_sim_cards__scd2`

SCD Type 2 history of SIM cards rebuilt from daily snapshots (gaps and islands). One row per version; a version changes when the customer, plan or status changes.

*Materialized as table - 4 data test(s)*

| Column | Type | Description |
|---|---|---|
| `sim_key` | VARCHAR | Surrogate key of the version (hash of sim_id and the day the version started). |
| `sim_id` | BIGINT | SIM card ID from the app. |
| `sim_number` | VARCHAR | SIM / mobile number. |
| `customer_id` | BIGINT | Customer ID from the app. |
| `plan_id` | BIGINT | Plan ID from the app (the plan valid at the time, for facts). |
| `status` | VARCHAR | Status in the app at the time of the latest snapshot / version. |
| `activation_date` | DATE | Day the SIM was activated. |
| `version_number` | BIGINT | 1 for the first version of the SIM, then +1 per change. |
| `valid_from` | DATE | First day this version applies. |
| `valid_to` | DATE | Last day this version applies (9999-12-31 for the current version). |
| `is_current` | BOOLEAN | True for the version valid today. |
| `is_deleted_in_source` | BOOLEAN | The SIM no longer exists in the app. |

## Silver - staging models (cleaned source data)

### `staging.stg_cdr__events`

Network events, one row per event_id (re-sent duplicates removed), event types normalised.

*Materialized as view - 6 data test(s)*

| Column | Type | Description |
|---|---|---|
| `event_id` | VARCHAR | Unique ID of the event in the feed. |
| `sim_number` | VARCHAR | SIM / mobile number. |
| `event_type` | VARCHAR |  |
| `event_start` | TIMESTAMP |  |
| `event_date` | DATE | Day the event happened (can be the day before load_date for late events). |
| `event_hour` | BIGINT |  |
| `duration_sec` | INTEGER |  |
| `data_mb` | DOUBLE |  |
| `cell_id` | VARCHAR | Cell tower ID (joins dim_cell). |
| `call_result` | VARCHAR |  |
| `is_dropped` | BOOLEAN |  |
| `is_failed` | BOOLEAN |  |
| `load_date` | DATE | Day of the feed file the event arrived in. |
| `source_file` | VARCHAR |  |
| `ingested_at` | TIMESTAMP |  |

### `staging.stg_oltp__bills`

Latest state of each bill.

*Materialized as view - 4 data test(s)*

| Column | Type | Description |
|---|---|---|
| `bill_id` | BIGINT | Bill ID from the app. |
| `customer_id` | BIGINT | Customer ID from the app. |
| `sim_id` | BIGINT | SIM card ID from the app. |
| `bill_date` | DATE | Day the bill was issued. |
| `due_date` | DATE | Day the bill must be paid by. |
| `base_amount` | DECIMAL(12,2) | Bill amount before GST (INR). |
| `gst_amount` | DECIMAL(12,2) | 18% GST, computed by SQL Server (INR). |
| `total_amount` | DECIMAL(12,2) | Bill amount incl. GST (INR). |
| `status` | VARCHAR | Status in the app at the time of the latest snapshot / version. |
| `as_of_date` | DATE | Snapshot date the row comes from. |

### `staging.stg_oltp__customers`

Latest snapshot of each customer, with personal data masked (silver layer).

*Materialized as view - 3 data test(s)*

| Column | Type | Description |
|---|---|---|
| `customer_id` | BIGINT | Customer ID from the app. |
| `customer_name` | VARCHAR | Customer's full name. |
| `phone_masked` | VARCHAR | Phone number with only the last 4 digits kept. |
| `email_domain` | VARCHAR | Domain part of the email (e.g. gmail.com) - the full address is not stored. |
| `email_hash` | VARCHAR | SHA-256 of the lower-case email, so records can still be matched without storing the address. |
| `city` | VARCHAR | City. |
| `registration_date` | DATE | Day the customer registered. |
| `as_of_date` | DATE | Snapshot date the row comes from. |

### `staging.stg_oltp__payments`

Bill payments, de-duplicated across incremental extracts.

*Materialized as view - 3 data test(s)*

| Column | Type | Description |
|---|---|---|
| `payment_id` | BIGINT | Payment ID from the app. |
| `bill_id` | BIGINT | Bill ID from the app. |
| `payment_date` | DATE | Day of the payment. |
| `amount` | DECIMAL(12,2) | Amount in INR. |
| `payment_mode` | VARCHAR | UPI, Card, Cash or NetBanking. |
| `extracted_at` | TIMESTAMP |  |

### `staging.stg_oltp__plans`

Latest snapshot of plans.

*Materialized as view - 3 data test(s)*

| Column | Type | Description |
|---|---|---|
| `plan_id` | BIGINT | Plan ID from the app (the plan valid at the time, for facts). |
| `plan_name` | VARCHAR | Plan name. |
| `plan_type` | VARCHAR | Prepaid or Postpaid. |
| `monthly_price` | DECIMAL(10,2) | Plan price per month (INR, excl. GST). |
| `data_allowance_gb` | DOUBLE | Data included in the plan per month (GB). |
| `voice_minutes` | BIGINT | Call minutes (in plans: minutes included per month). |
| `sms_count` | BIGINT | SMS sent. |
| `as_of_date` | DATE | Snapshot date the row comes from. |

### `staging.stg_oltp__recharges`

Prepaid recharges, de-duplicated across incremental extracts.

*Materialized as view - 3 data test(s)*

| Column | Type | Description |
|---|---|---|
| `recharge_id` | BIGINT | Recharge ID from the app. |
| `sim_id` | BIGINT | SIM card ID from the app. |
| `recharge_date` | DATE | Day of the recharge. |
| `amount` | DECIMAL(12,2) | Amount in INR. |
| `payment_mode` | VARCHAR | UPI, Card, Cash or NetBanking. |
| `extracted_at` | TIMESTAMP |  |

### `staging.stg_oltp__sim_card_snapshots`

Every daily snapshot of every SIM card (input for SCD Type 2).

*Materialized as view - 2 data test(s)*

| Column | Type | Description |
|---|---|---|
| `sim_id` | BIGINT | SIM card ID from the app. |
| `sim_number` | VARCHAR | SIM / mobile number. |
| `customer_id` | BIGINT | Customer ID from the app. |
| `plan_id` | BIGINT | Plan ID from the app (the plan valid at the time, for facts). |
| `status` | VARCHAR | Status in the app at the time of the latest snapshot / version. |
| `activation_date` | DATE | Day the SIM was activated. |
| `snapshot_date` | DATE |  |

### `staging.stg_oltp__support_tickets`

Latest state of each support ticket, with a keyword-based category.

*Materialized as view - 2 data test(s)*

| Column | Type | Description |
|---|---|---|
| `ticket_id` | BIGINT | Support ticket ID from the app. |
| `customer_id` | BIGINT | Customer ID from the app. |
| `subject` | VARCHAR | Ticket subject. |
| `description` | VARCHAR |  |
| `ticket_date` | DATE | Day the ticket was raised. |
| `status` | VARCHAR | Status in the app at the time of the latest snapshot / version. |
| `priority` | VARCHAR | Low, Medium or High. |
| `category` | VARCHAR | Keyword-based category (Network, Billing, Recharge, SIM & Activation, Plan Change, Other). |
| `as_of_date` | DATE | Snapshot date the row comes from. |
