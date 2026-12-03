{{ config(materialized='view') }}

-- Each event matched to the SIM version that was valid on the event date
-- (point-in-time join), so usage is credited to the plan and customer at that time.
select
    e.*,
    s.sim_key,
    s.sim_id,
    s.customer_id,
    s.plan_id
from {{ ref('stg_cdr__events') }} e
join {{ ref('int_sim_cards__scd2') }} s
    on s.sim_number = e.sim_number
   and e.event_date between s.valid_from and s.valid_to
