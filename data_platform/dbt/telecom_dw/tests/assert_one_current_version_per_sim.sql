-- Every SIM still in the source has exactly one current version.
select sim_id, count(*) filter (where is_current) as current_versions
from {{ ref('int_sim_cards__scd2') }}
group by sim_id
having bool_or(not is_deleted_in_source) and count(*) filter (where is_current) <> 1
