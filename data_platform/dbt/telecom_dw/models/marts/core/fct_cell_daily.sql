{{
    config(
        materialized = 'incremental',
        unique_key = ['cell_id', 'usage_date'],
        incremental_strategy = 'delete+insert',
        on_schema_change = 'fail'
    )
}}

-- Grain: one row per cell tower per day - network quality over time.
with events as (
    select * from {{ ref('int_cdr__events_with_sim') }}
    where cell_id is not null
    {% if is_incremental() %}
      and event_date >= (select max(usage_date) from {{ this }}) - {{ var('late_arrival_days') }}
    {% endif %}
)

select
    cell_id,
    event_date                                                      as usage_date,
    cast(strftime(event_date, '%Y%m%d') as integer)                 as date_key,
    count(*) filter (where event_type = 'VOICE')                    as calls,
    count(*) filter (where event_type = 'VOICE' and is_dropped)     as dropped_calls,
    count(*) filter (where event_type = 'VOICE' and is_failed)      as failed_calls,
    count(*) filter (where event_type = 'DATA')                     as data_sessions,
    count(*) filter (where event_type = 'DATA' and is_dropped)      as dropped_data_sessions,
    round(coalesce(sum(data_mb) filter (where event_type = 'DATA'), 0) / 1024, 3) as data_gb,
    count(distinct sim_id)                                          as unique_sims,
    current_timestamp                                               as loaded_at
from events
group by cell_id, event_date
