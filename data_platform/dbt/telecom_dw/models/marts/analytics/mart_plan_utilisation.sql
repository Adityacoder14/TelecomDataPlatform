-- How much of their plan do active SIMs actually use (last 30 days)?
-- Many SIMs far below their allowance = down-sell / churn risk; many above 90% = up-sell.
with usage_30d as (
    select sim_id, sum(data_mb) / 1024 as data_gb, sum(voice_minutes) as voice_minutes
    from {{ ref('fct_usage_daily') }}
    where usage_date > {{ as_of_date() }} - 30
    group by sim_id
),

sims as (
    select s.sim_id, s.plan_id, coalesce(u.data_gb, 0) as data_gb, coalesce(u.voice_minutes, 0) as voice_minutes
    from {{ ref('dim_sim') }} s
    left join usage_30d u using (sim_id)
    where s.is_current and s.status = 'Active'
)

select
    p.plan_id,
    p.plan_name,
    p.plan_type,
    p.monthly_price,
    p.data_allowance_gb,
    count(*)                                                              as active_sims,
    round(avg(s.data_gb), 2)                                              as avg_data_gb,
    round(avg(s.data_gb / nullif(p.data_allowance_gb, 0)), 3)             as avg_data_utilisation,
    round(avg(case when s.data_gb < 0.2 * p.data_allowance_gb then 1 else 0 end), 3) as share_under_20pct,
    round(avg(case when s.data_gb > 0.9 * p.data_allowance_gb then 1 else 0 end), 3) as share_over_90pct,
    round(avg(s.voice_minutes / nullif(p.voice_minutes, 0)), 3)           as avg_voice_utilisation,
    count(*) * p.monthly_price                                            as monthly_revenue_at_list_price
from sims s
join {{ ref('dim_plan') }} p using (plan_id)
group by p.plan_id, p.plan_name, p.plan_type, p.monthly_price, p.data_allowance_gb, p.voice_minutes
order by p.plan_type, p.monthly_price
