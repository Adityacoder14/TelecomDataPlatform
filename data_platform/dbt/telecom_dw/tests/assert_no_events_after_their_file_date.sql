-- An event cannot happen after the day its file was produced.
select event_id, event_start, load_date, source_file
from {{ ref('stg_cdr__events') }}
where event_date > load_date
