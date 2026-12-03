-- Monthly churn: SIMs that became Inactive in the month / SIMs active at the start of it.
-- Only months fully covered by pipeline snapshots are reported.
with first_snapshot as (
    select min(snapshot_date) as d from {{ ref('stg_oltp__sim_card_snapshots') }}
),

deactivations as (
    select
        date_trunc('month', cur.valid_from)::date as month_start,
        cur.sim_id
    from {{ ref('dim_sim') }} cur
    join {{ ref('dim_sim') }} prev
      on prev.sim_id = cur.sim_id and prev.version_number = cur.version_number - 1
    where cur.status = 'Inactive' and prev.status <> 'Inactive'
),

months as (
    select distinct month_start from {{ ref('dim_date') }}, first_snapshot
    where date between first_snapshot.d and {{ as_of_date() }}
),

base as (
    select m.month_start, count(distinct s.sim_id) as active_at_start
    from months m
    join {{ ref('dim_sim') }} s
      on s.status = 'Active' and greatest(m.month_start, (select d from first_snapshot)) between s.valid_from and s.valid_to
    group by 1
)

select
    b.month_start,
    strftime(b.month_start, '%Y-%m')                         as year_month,
    b.active_at_start,
    count(d.sim_id)                                          as sims_churned,
    round(count(d.sim_id) / nullif(b.active_at_start, 0), 4) as churn_rate,
    b.month_start < (select d from first_snapshot)           as starts_before_first_snapshot
from base b
left join deactivations d using (month_start)
group by b.month_start, b.active_at_start
order by b.month_start
