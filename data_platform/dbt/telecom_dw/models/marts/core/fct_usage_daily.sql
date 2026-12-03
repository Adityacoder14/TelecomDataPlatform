{{
    config(
        materialized = 'incremental',
        unique_key = ['sim_id', 'usage_date'],
        incremental_strategy = 'delete+insert',
        on_schema_change = 'fail'
    )
}}

/*
  Grain: one row per SIM per day.
  Incremental: each run recomputes only the last `late_arrival_days` days (plus any
  new days). Late events (sent in the next day's file) are therefore added to the
  right day, and re-running a day replaces its rows instead of duplicating them.
*/
with events as (
    select * from {{ ref('int_cdr__events_with_sim') }}
    {% if is_incremental() %}
    where event_date >= (select max(usage_date) from {{ this }}) - {{ var('late_arrival_days') }}
    {% endif %}
)

select
    sim_id,
    event_date                                                          as usage_date,
    cast(strftime(event_date, '%Y%m%d') as integer)                     as date_key,
    sim_key,
    customer_id,
    plan_id,
    round(coalesce(sum(data_mb) filter (where event_type = 'DATA'), 0), 3) as data_mb,
    count(*) filter (where event_type = 'DATA')                         as data_sessions,
    round(coalesce(sum(duration_sec) filter (where event_type = 'VOICE'), 0) / 60.0, 2) as voice_minutes,
    count(*) filter (where event_type = 'VOICE')                        as calls,
    count(*) filter (where event_type = 'VOICE' and is_dropped)         as dropped_calls,
    count(*) filter (where event_type = 'VOICE' and is_failed)          as failed_calls,
    count(*) filter (where event_type = 'SMS')                          as sms_count,
    count(distinct cell_id)                                             as cells_used,
    current_timestamp                                                   as loaded_at
from events
group by sim_id, event_date, sim_key, customer_id, plan_id
