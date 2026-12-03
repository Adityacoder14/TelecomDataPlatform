-- Cleaned network events: one row per event_id (the feed re-sends some events),
-- upper-case event types, and handy flags.
select
    event_id,
    sim_number,
    upper(event_type)                       as event_type,
    event_start,
    cast(event_start as date)               as event_date,
    hour(event_start)                       as event_hour,
    duration_sec,
    data_mb,
    cell_id,
    call_result,
    call_result = 'DROPPED'                 as is_dropped,
    call_result = 'FAILED'                  as is_failed,
    load_date,
    _source_file                            as source_file,
    _ingested_at                            as ingested_at
from {{ source('bronze_cdr', 'cdr_events') }}
qualify row_number() over (partition by event_id order by _ingested_at, _source_file, _source_line) = 1
