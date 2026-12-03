/*
  One row per customer with the facts a retention team (or a churn model) needs.
  Every metric is calculated as of the latest day of network data.
  This is a feature table: it does not predict anything by itself.
*/
with as_of as (
    select
        {{ as_of_date() }} as d,
        -- the 30-day comparison needs 60 days of network data
        (select min(usage_date) from {{ ref('fct_usage_daily') }}) <= {{ as_of_date() }} - 59 as has_two_periods
),

usage as (
    select
        u.customer_id,
        round(sum(u.data_mb) filter (where u.usage_date >  a.d - 30) / 1024, 2)                     as data_gb_30d,
        round(sum(u.data_mb) filter (where u.usage_date <= a.d - 30 and u.usage_date > a.d - 60) / 1024, 2) as data_gb_prev_30d,
        sum(u.calls) filter (where u.usage_date > a.d - 30)                                          as calls_30d,
        sum(u.dropped_calls) filter (where u.usage_date > a.d - 30)                                  as dropped_calls_30d,
        max(u.usage_date)                                                                            as last_usage_date
    from {{ ref('fct_usage_daily') }} u, as_of a
    group by u.customer_id
),

spend as (
    select customer_id, sum(amount) as amount
    from (
        select r.customer_id, r.amount from {{ ref('fct_recharges') }} r, as_of a where r.recharge_date > a.d - 90
        union all
        select b.customer_id, b.base_amount from {{ ref('fct_bills') }} b, as_of a where b.bill_date > a.d - 90
    )
    group by customer_id
),

bills as (
    select customer_id,
           sum(balance) filter (where status = 'Overdue') as overdue_amount,
           count(*) filter (where status = 'Overdue')     as overdue_bills
    from {{ ref('fct_bills') }}
    group by customer_id
),

tickets as (
    select t.customer_id,
           count(*) filter (where t.is_open)                                   as open_tickets,
           count(*) filter (where t.ticket_date > a.d - 90)                    as tickets_90d,
           count(*) filter (where t.ticket_date > a.d - 90 and t.category = 'Network') as network_tickets_90d
    from {{ ref('fct_tickets') }} t, as_of a
    group by t.customer_id
),

plans as (
    select s.customer_id, string_agg(distinct p.plan_name, ', ' order by p.plan_name) as current_plans
    from {{ ref('dim_sim') }} s
    join {{ ref('dim_plan') }} p using (plan_id)
    where s.is_current and s.status <> 'Inactive'
    group by s.customer_id
)

select
    c.customer_id,
    c.customer_name,
    c.city,
    c.customer_status,
    c.churn_date,
    c.tenure_days,
    c.sims_total,
    c.sims_active,
    pl.current_plans,
    round(coalesce(sp.amount, 0) / 3, 2)                                         as avg_monthly_spend_90d,
    coalesce(u.data_gb_30d, 0)                                                   as data_gb_30d,
    case when a.has_two_periods then coalesce(u.data_gb_prev_30d, 0) end         as data_gb_prev_30d,
    case when a.has_two_periods
         then round(100.0 * (coalesce(u.data_gb_30d, 0) / nullif(u.data_gb_prev_30d, 0) - 1), 1) end
                                                                                 as data_change_pct,
    coalesce(u.calls_30d, 0)                                                     as calls_30d,
    round(u.dropped_calls_30d / nullif(u.calls_30d, 0), 4)                       as drop_rate_30d,
    u.last_usage_date,
    date_diff('day', u.last_usage_date, a.d)                                     as days_since_last_usage,
    coalesce(b.overdue_amount, 0)                                                as overdue_amount,
    coalesce(b.overdue_bills, 0)                                                 as overdue_bills,
    coalesce(t.open_tickets, 0)                                                  as open_tickets,
    coalesce(t.tickets_90d, 0)                                                   as tickets_90d,
    coalesce(t.network_tickets_90d, 0)                                           as network_tickets_90d
from {{ ref('dim_customer') }} c
cross join as_of a
left join usage u using (customer_id)
left join spend sp using (customer_id)
left join bills b using (customer_id)
left join tickets t using (customer_id)
left join plans pl using (customer_id)
