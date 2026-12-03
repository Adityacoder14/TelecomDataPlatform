-- SCD Type 2 SIM dimension: one row per version (plan / status / owner change).
-- Facts join on sim_key, which identifies the version valid at the time of the fact.
select
    sim_key,
    sim_id,
    sim_number,
    customer_id,
    plan_id,
    status,
    activation_date,
    version_number,
    valid_from,
    valid_to,
    is_current,
    is_deleted_in_source
from {{ ref('int_sim_cards__scd2') }}
