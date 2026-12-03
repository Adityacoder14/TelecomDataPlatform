-- Each SIM's versions must cover separate, ordered date ranges (no overlaps, valid_from <= valid_to).
select a.sim_id, a.version_number, a.valid_from, a.valid_to, b.version_number as overlapping_version
from {{ ref('int_sim_cards__scd2') }} a
join {{ ref('int_sim_cards__scd2') }} b
  on a.sim_id = b.sim_id
 and a.version_number < b.version_number
 and a.valid_to >= b.valid_from
union all
select sim_id, version_number, valid_from, valid_to, null
from {{ ref('int_sim_cards__scd2') }}
where valid_from > valid_to
