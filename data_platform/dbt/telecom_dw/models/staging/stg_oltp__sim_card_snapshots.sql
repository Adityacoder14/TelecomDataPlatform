-- Every daily snapshot of every SIM card (input for the SCD Type 2 history).
select
    SIMID            as sim_id,
    trim(SIMNumber)  as sim_number,
    CustomerID       as customer_id,
    PlanID           as plan_id,
    Status           as status,
    ActivationDate   as activation_date,
    snapshot_date
from {{ source('bronze_oltp', 'sim_cards') }}
