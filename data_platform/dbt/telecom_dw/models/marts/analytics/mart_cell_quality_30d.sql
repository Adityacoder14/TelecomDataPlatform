-- Network quality per cell tower over the last 30 days: where do calls drop?
with recent as (
    select * from {{ ref('fct_cell_daily') }}
    where usage_date > {{ as_of_date() }} - 30
),

per_cell as (
    select
        cell_id,
        sum(calls)                      as calls,
        sum(dropped_calls)              as dropped_calls,
        sum(failed_calls)               as failed_calls,
        sum(data_sessions)              as data_sessions,
        sum(dropped_data_sessions)      as dropped_data_sessions,
        round(sum(data_gb), 1)          as data_gb,
        round(avg(unique_sims), 0)      as avg_daily_sims
    from recent
    group by cell_id
)

select
    c.cell_id,
    c.city,
    c.area,
    c.technology,
    p.calls,
    p.dropped_calls,
    round(p.dropped_calls / nullif(p.calls, 0), 4)              as drop_rate,
    round(p.failed_calls / nullif(p.calls, 0), 4)               as failure_rate,
    round(p.dropped_data_sessions / nullif(p.data_sessions, 0), 4) as data_drop_rate,
    p.data_gb,
    p.avg_daily_sims,
    p.calls >= 200
        and p.dropped_calls / nullif(p.calls, 0) > {{ var('problem_cell_drop_rate') }} as is_problem_cell,
    rank() over (partition by c.city order by p.dropped_calls / nullif(p.calls, 0) desc) as rank_in_city
from {{ ref('dim_cell') }} c
join per_cell p using (cell_id)
