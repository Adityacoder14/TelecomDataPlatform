{{ config(materialized='view') }}

-- Events whose SIM number does not exist (or did not exist on that date).
-- Kept visible for investigation; the share is tested (see _intermediate.yml).
select e.*
from {{ ref('stg_cdr__events') }} e
where not exists (
    select 1 from {{ ref('int_sim_cards__scd2') }} s
    where s.sim_number = e.sim_number
      and e.event_date between s.valid_from and s.valid_to
)
