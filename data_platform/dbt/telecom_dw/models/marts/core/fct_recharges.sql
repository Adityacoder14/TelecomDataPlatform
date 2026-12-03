-- Grain: one row per prepaid recharge. Linked to the SIM version (plan) valid on that day.
select
    r.recharge_id,
    r.sim_id,
    s.sim_key,
    s.customer_id,
    s.plan_id,
    r.recharge_date,
    cast(strftime(r.recharge_date, '%Y%m%d') as integer)    as date_key,
    r.amount,
    r.payment_mode
from {{ ref('stg_oltp__recharges') }} r
left join {{ ref('int_sim_cards__scd2') }} s
    on s.sim_id = r.sim_id
   and r.recharge_date between s.valid_from and s.valid_to
