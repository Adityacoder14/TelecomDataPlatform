-- Reconciliation: the incremental daily fact must add up to exactly the events it
-- was built from, for every day (catches double-counting or missed late events).
with events as (
    select event_date as usage_date,
           round(sum(data_mb) filter (where event_type = 'DATA'), 1) as data_mb,
           count(*) filter (where event_type = 'VOICE') as calls,
           count(*) filter (where event_type = 'SMS') as sms
    from {{ ref('int_cdr__events_with_sim') }}
    group by 1
),

facts as (
    select usage_date, round(sum(data_mb), 1) as data_mb, sum(calls) as calls, sum(sms_count) as sms
    from {{ ref('fct_usage_daily') }}
    group by 1
)

select coalesce(e.usage_date, f.usage_date) as usage_date,
       e.data_mb as events_data_mb, f.data_mb as fact_data_mb,
       e.calls as events_calls, f.calls as fact_calls,
       e.sms as events_sms, f.sms as fact_sms
from events e
full outer join facts f using (usage_date)
where abs(coalesce(e.data_mb, 0) - coalesce(f.data_mb, 0)) > 1
   or coalesce(e.calls, 0) <> coalesce(f.calls, 0)
   or coalesce(e.sms, 0) <> coalesce(f.sms, 0)
