-- Monthly revenue and ARPU. Amounts exclude GST except billed_total.
-- active_sims (and so ARPU) is only shown from the first month the pipeline has
-- SIM snapshots for; earlier months would not have a reliable SIM history.
with months as (
    select distinct month_start
    from {{ ref('dim_date') }}
    where date between (select min(recharge_date) from {{ ref('fct_recharges') }}) and {{ as_of_date() }}
),

recharges as (
    select date_trunc('month', recharge_date)::date as month_start,
           sum(amount) as recharge_revenue, count(*) as recharges
    from {{ ref('fct_recharges') }} group by 1
),

bills as (
    select date_trunc('month', bill_date)::date as month_start,
           sum(base_amount) as billed_revenue, sum(total_amount) as billed_total, count(*) as bills
    from {{ ref('fct_bills') }} group by 1
),

collections as (
    select date_trunc('month', payment_date)::date as month_start, sum(amount) as collected
    from {{ ref('fct_payments') }} group by 1
),

history_start as (
    select
        (select min(snapshot_date) from {{ ref('stg_oltp__sim_card_snapshots') }}) as first_snapshot,
        (select min(recharge_date) from {{ ref('fct_recharges') }})                as first_transaction
),

active as (
    select m.month_start, count(distinct s.sim_id) as active_sims
    from months m
    join {{ ref('dim_sim') }} s
      on s.status = 'Active'
     and least(last_day(m.month_start), {{ as_of_date() }}) between s.valid_from and s.valid_to
    group by 1
),

monthly as (
    select
        m.month_start,
        strftime(m.month_start, '%Y-%m')                                      as year_month,
        coalesce(r.recharge_revenue, 0)                                       as recharge_revenue,
        coalesce(b.billed_revenue, 0)                                         as billed_revenue,
        coalesce(r.recharge_revenue, 0) + coalesce(b.billed_revenue, 0)       as total_revenue,
        coalesce(b.billed_total, 0)                                           as billed_total_incl_gst,
        coalesce(c.collected, 0)                                              as collected,
        coalesce(r.recharges, 0)                                              as recharges,
        coalesce(b.bills, 0)                                                  as bills,
        case when last_day(m.month_start) >= h.first_snapshot then a.active_sims end as active_sims,
        m.month_start + interval 1 month > {{ as_of_date() }} + 1
            or m.month_start < h.first_transaction                           as is_partial_month
    from months m
    cross join history_start h
    left join recharges r using (month_start)
    left join bills b using (month_start)
    left join collections c using (month_start)
    left join active a using (month_start)
)

select
    *,
    round(total_revenue / nullif(active_sims, 0), 2)                                      as arpu,
    -- growth is only meaningful between two complete months
    case when not is_partial_month and not lag(is_partial_month) over (order by month_start)
         then round(100.0 * (total_revenue / nullif(lag(total_revenue) over (order by month_start), 0) - 1), 1)
    end                                                                                   as revenue_growth_pct
from monthly
order by month_start
