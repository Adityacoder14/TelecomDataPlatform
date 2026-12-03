/*
  SCD Type 2 history of SIM cards, rebuilt from the daily bronze snapshots
  ("gaps and islands"): a new version starts on the first snapshot where the
  customer, plan or status differs from the day before.

  - valid_from of the first version is the activation date (the state first seen
    is assumed to apply back to activation, since no earlier history exists).
  - A change is dated to the snapshot where it was first seen (daily precision).
  - A SIM missing from the latest snapshot was deleted in the source: its last
    version is closed on the last day it was seen.
  Because it is rebuilt from all snapshots every run, history can be backfilled
  or corrected at any time (unlike a dbt snapshot, which only sees changes going forward).
*/
with snapshots as (
    select * from {{ ref('stg_oltp__sim_card_snapshots') }}
),

flagged as (
    select
        *,
        md5(concat_ws('|', customer_id, plan_id, status)) as attributes_hash,
        lag(md5(concat_ws('|', customer_id, plan_id, status)))
            over (partition by sim_id order by snapshot_date) as previous_hash
    from snapshots
),

changes as (
    select * from flagged
    where previous_hash is null or previous_hash <> attributes_hash
),

versions as (
    select
        *,
        row_number() over (partition by sim_id order by snapshot_date) as version_number,
        lead(snapshot_date) over (partition by sim_id order by snapshot_date) as next_change_date
    from changes
),

last_seen as (
    select sim_id, max(snapshot_date) as last_seen_date
    from snapshots
    group by sim_id
),

latest as (
    select max(snapshot_date) as latest_snapshot_date from snapshots
)

select
    md5(v.sim_id || '|' || v.snapshot_date)                         as sim_key,
    v.sim_id,
    v.sim_number,
    v.customer_id,
    v.plan_id,
    v.status,
    v.activation_date,
    v.version_number,
    case when v.version_number = 1 then least(v.activation_date, v.snapshot_date)
         else v.snapshot_date end                                   as valid_from,
    case when v.next_change_date is not null then v.next_change_date - 1
         when l.last_seen_date < latest.latest_snapshot_date then l.last_seen_date
         else date '9999-12-31' end                                 as valid_to,
    v.next_change_date is null
        and l.last_seen_date = latest.latest_snapshot_date          as is_current,
    l.last_seen_date < latest.latest_snapshot_date                  as is_deleted_in_source
from versions v
join last_seen l using (sim_id)
cross join latest
