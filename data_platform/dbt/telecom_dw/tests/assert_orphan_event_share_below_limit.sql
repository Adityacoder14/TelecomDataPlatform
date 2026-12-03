-- A few events from unknown SIM numbers are normal; more than 0.5% (and more than
-- 10 events, so tiny datasets don't trip it) means a broken feed or a missing SIM
-- snapshot, and the build should stop.
with counts as (
    select (select count(*) from {{ ref('int_cdr__orphan_events') }}) as orphans,
           (select count(*) from {{ ref('stg_cdr__events') }})        as total
)
select orphans, total, round(orphans / nullif(total, 0), 5) as share
from counts
where orphans > 0.005 * total and orphans > 10
